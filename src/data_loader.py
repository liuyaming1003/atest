"""Fetch A-share daily bars via akshare with incremental CSV cache."""

from __future__ import annotations

import time
from pathlib import Path

import akshare as ak
import pandas as pd

from src import config

OHLCV = ["datetime", "open", "high", "low", "close", "volume"]


def is_main_board_a(code: str) -> bool:
    """沪A 60xxxx + 深A主板 00xxxx，不含中小板 002、创业板 300 等。"""
    code = str(code).strip().zfill(6)
    if not code.isdigit() or len(code) != 6:
        return False
    if code.startswith("60"):
        return True
    if code.startswith("002"):
        return False
    return code.startswith("00")


def assert_main_board_a(code: str) -> str:
    """
    Only 沪A / 深A main-board codes (permission-limited accounts).

    Allowed: 60xxxx (SSE), 000/001/003… (SZSE main, excluding 002 SME).
    Rejected: 002 (SME), 300 (ChiNext), 688 (STAR), 8/4 (BSE), etc.
    """
    code = code.strip()
    if not code.isdigit() or len(code) != 6:
        raise ValueError(f"invalid A-share code: {code!r} (expect 6 digits)")
    if is_main_board_a(code):
        return code
    if code.startswith("002"):
        raise ValueError(
            f"{code} 为中小板(002)，不在范围内；请使用沪市 60xxxx 或深市主板 000/001/003…"
        )
    raise ValueError(
        f"{code} 不在沪A/深A主板权限范围内；请使用 60xxxx 或深市主板 00xxxx "
        f"（不含中小板 002、创业板 300、科创板 688、北交所等）"
    )


def _stock_path(code: str) -> Path:
    return config.DATA_DIR / f"{code}.csv"


def _index_path(index_code: str) -> Path:
    return config.DATA_DIR / f"idx_{index_code}.csv"


def _legacy_stock_paths(code: str) -> list[Path]:
    return sorted(config.DATA_DIR.glob(f"{code}_*.csv"))


def _legacy_index_paths(index_code: str) -> list[Path]:
    return sorted(config.DATA_DIR.glob(f"idx_{index_code}_*.csv"))


def _normalize_hist(df: pd.DataFrame) -> pd.DataFrame:
    """Map akshare columns to backtrader-friendly names."""
    rename = {
        "日期": "datetime",
        "开盘": "open",
        "收盘": "close",
        "最高": "high",
        "最低": "low",
        "成交量": "volume",
        "换手率": "turnover",
    }
    out = df.rename(columns=rename)
    missing = [c for c in OHLCV if c not in out.columns]
    if missing:
        raise ValueError(f"unexpected akshare columns, missing: {missing}")

    cols = list(OHLCV)
    if "turnover" in out.columns:
        cols.append("turnover")
    out = out[cols].copy()
    out["datetime"] = pd.to_datetime(out["datetime"])
    for col in cols:
        if col == "datetime":
            continue
        out[col] = pd.to_numeric(out[col], errors="coerce")
    out = out.dropna(subset=OHLCV).sort_values("datetime").drop_duplicates(subset=["datetime"])
    return out.reset_index(drop=True)


def _normalize_index(df: pd.DataFrame) -> pd.DataFrame:
    rename = {
        "date": "datetime",
        "日期": "datetime",
        "open": "open",
        "high": "high",
        "low": "low",
        "close": "close",
        "volume": "volume",
        "开盘": "open",
        "收盘": "close",
        "最高": "high",
        "最低": "low",
        "成交量": "volume",
    }
    out = df.rename(columns=rename)
    missing = [c for c in OHLCV if c not in out.columns]
    if missing:
        raise ValueError(f"unexpected index columns, missing: {missing}")
    out = out[OHLCV].copy()
    out["datetime"] = pd.to_datetime(out["datetime"])
    for col in ("open", "high", "low", "close", "volume"):
        out[col] = pd.to_numeric(out[col], errors="coerce")
    out = out.dropna().sort_values("datetime").drop_duplicates(subset=["datetime"])
    return out.reset_index(drop=True)


def _read_csv(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, parse_dates=["datetime"])
    return df.sort_values("datetime").drop_duplicates(subset=["datetime"]).reset_index(drop=True)


def _merge_bars(old: pd.DataFrame | None, new: pd.DataFrame) -> pd.DataFrame:
    if old is None or old.empty:
        return new.reset_index(drop=True)
    out = pd.concat([old, new], ignore_index=True)
    out["datetime"] = pd.to_datetime(out["datetime"])
    out = out.sort_values("datetime").drop_duplicates(subset=["datetime"], keep="last")
    return out.reset_index(drop=True)


def _filter_range(df: pd.DataFrame, start: str, end: str) -> pd.DataFrame:
    start_ts = pd.Timestamp(start)
    end_ts = pd.Timestamp(end)
    out = df[(df["datetime"] >= start_ts) & (df["datetime"] <= end_ts)].reset_index(drop=True)
    if out.empty:
        raise RuntimeError(f"no bars in range {start} ~ {end}")
    return out


def _next_day(ts: pd.Timestamp) -> str:
    return (ts + pd.Timedelta(days=1)).strftime("%Y-%m-%d")


def _fetch_hist(code: str, start: str, end: str, adjust: str, retries: int = 5) -> pd.DataFrame:
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            raw = ak.stock_zh_a_hist(
                symbol=code,
                period="daily",
                start_date=start.replace("-", ""),
                end_date=end.replace("-", ""),
                adjust=adjust,
            )
            if raw is None or raw.empty:
                raise RuntimeError(f"no data returned for {code} ({start} ~ {end})")
            return raw
        except Exception as exc:  # noqa: BLE001 — network flaky for eastmoney
            last_err = exc
            if attempt < retries:
                wait = 2.0 * attempt
                print(f"[data] fetch failed ({attempt}/{retries}): {exc}; retry in {wait:.1f}s")
                time.sleep(wait)
    raise RuntimeError(f"failed to fetch {code} after {retries} attempts") from last_err


def _fetch_index(index_code: str, retries: int = 5) -> pd.DataFrame:
    symbol_map = {
        "000300": "sh000300",
        "000001": "sh000001",
        "399001": "sz399001",
        "399006": "sz399006",
    }
    symbol = symbol_map.get(index_code, f"sh{index_code}")
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            raw = ak.stock_zh_index_daily(symbol=symbol)
            if raw is None or raw.empty:
                raise RuntimeError(f"no index data for {symbol}")
            return raw
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if attempt < retries:
                wait = 2.0 * attempt
                print(f"[data] index fetch failed ({attempt}/{retries}): {exc}; retry in {wait:.1f}s")
                time.sleep(wait)
    raise RuntimeError(f"failed to fetch index {index_code}") from last_err


def _load_existing_stock(code: str) -> tuple[pd.DataFrame | None, Path]:
    """Prefer stable {code}.csv; else migrate from largest legacy dated file."""
    path = _stock_path(code)
    if path.exists():
        return _read_csv(path), path

    legacy = _legacy_stock_paths(code)
    if not legacy:
        return None, path

    # Merge all legacy files for this code, then persist to stable path.
    merged: pd.DataFrame | None = None
    for p in legacy:
        merged = _merge_bars(merged, _read_csv(p))
    assert merged is not None
    merged.to_csv(path, index=False)
    print(f"[data] migrated {code}: {len(legacy)} legacy file(s) → {path.name} ({len(merged)} bars)")
    return merged, path


def _load_existing_index(index_code: str) -> tuple[pd.DataFrame | None, Path]:
    path = _index_path(index_code)
    if path.exists():
        return _read_csv(path), path

    legacy = _legacy_index_paths(index_code)
    if not legacy:
        return None, path

    merged: pd.DataFrame | None = None
    for p in legacy:
        merged = _merge_bars(merged, _read_csv(p))
    assert merged is not None
    merged.to_csv(path, index=False)
    print(
        f"[data] migrated idx {index_code}: {len(legacy)} legacy file(s) → {path.name} ({len(merged)} bars)"
    )
    return merged, path


def list_raw_stock_codes() -> list[str]:
    """Codes discovered under data/raw/ (stable + legacy names)."""
    codes: set[str] = set()
    for p in config.DATA_DIR.glob("*.csv"):
        name = p.stem
        if name.startswith("idx_"):
            continue
        code = name.split("_")[0]
        if code.isdigit() and len(code) == 6:
            codes.add(code)
    return sorted(codes)


def load_daily(
    code: str | None = None,
    start: str | None = None,
    end: str | None = None,
    adjust: str | None = None,
    use_cache: bool = True,
) -> pd.DataFrame:
    """
    Load daily OHLCV with incremental cache update.

    Cache file: data/raw/{code}.csv
    - If file exists and last bar < end: fetch only the delta and append.
    - Returns rows filtered to [start, end].
    """
    code = assert_main_board_a(code or config.SYMBOL)
    start = start or config.START_DATE
    end = end or config.END_DATE
    adjust = adjust or config.ADJUST

    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    existing, path = _load_existing_stock(code) if use_cache else (None, _stock_path(code))

    if not use_cache:
        raw = _fetch_hist(code, start, end, adjust)
        df = _normalize_hist(raw)
        # Still merge into stable cache so local history grows.
        if path.exists():
            df = _merge_bars(_read_csv(path), df)
        df.to_csv(path, index=False)
        print(f"[data] full refresh {code} → {path.name} ({len(df)} bars)")
        return _filter_range(df, start, end)

    df = existing
    need_start = start
    if df is not None and not df.empty:
        last = pd.Timestamp(df["datetime"].iloc[-1])
        end_ts = pd.Timestamp(end)
        if last >= end_ts:
            print(f"[data] {code} cache up-to-date through {last.date()}")
            return _filter_range(df, start, end)
        need_start = _next_day(last)
        print(f"[data] {code} incremental {need_start} → {end} (cache ends {last.date()})")
    else:
        print(f"[data] {code} initial download {start} → {end}")
        need_start = start

    if pd.Timestamp(need_start) <= pd.Timestamp(end):
        try:
            raw = _fetch_hist(code, need_start, end, adjust)
            delta = _normalize_hist(raw)
            df = _merge_bars(df, delta)
            df.to_csv(path, index=False)
            print(f"[data] {code} wrote {path.name}: +{len(delta)} bars, total {len(df)}")
        except RuntimeError as exc:
            if df is None or df.empty:
                raise
            print(f"[data] {code} delta fetch failed, use cache: {exc}")

    assert df is not None
    return _filter_range(df, start, end)


def load_index_daily(
    index_code: str | None = None,
    start: str | None = None,
    end: str | None = None,
    use_cache: bool = True,
) -> pd.DataFrame:
    """Load index daily bars with incremental cache (data/raw/idx_{code}.csv)."""
    index_code = index_code or config.MARKET_INDEX
    start = start or config.START_DATE
    end = end or config.END_DATE
    end_ts = pd.Timestamp(end)

    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    existing, path = (
        _load_existing_index(index_code) if use_cache else (None, _index_path(index_code))
    )

    if use_cache and existing is not None and not existing.empty:
        last = pd.Timestamp(existing["datetime"].iloc[-1])
        if last >= end_ts:
            print(f"[data] idx {index_code} cache up-to-date through {last.date()}")
            return _filter_range(existing, start, end)

    # Need network only when cache missing or behind end.
    raw = _fetch_index(index_code)
    full = _normalize_index(raw)

    if use_cache and existing is not None and not existing.empty:
        last = pd.Timestamp(existing["datetime"].iloc[-1])
        delta = full[full["datetime"] > last]
        merged = _merge_bars(existing, delta)
        merged.to_csv(path, index=False)
        print(f"[data] idx {index_code} wrote {path.name}: +{len(delta)} bars, total {len(merged)}")
        return _filter_range(merged, start, end)

    start_ts = pd.Timestamp(start)
    clipped = full[(full["datetime"] >= start_ts) & (full["datetime"] <= end_ts)].reset_index(
        drop=True
    )
    if clipped.empty:
        raise RuntimeError(f"no index bars for {index_code} in {start} ~ {end}")
    store = full[full["datetime"] <= end_ts].reset_index(drop=True)
    if existing is not None:
        store = _merge_bars(existing, store)
    store.to_csv(path, index=False)
    print(f"[data] idx {index_code} wrote {path.name}: {len(store)} bars")
    return clipped


def sync_raw_incremental(end: str | None = None, adjust: str | None = None) -> None:
    """Scan data/raw stock CSVs and append missing bars through end."""
    end = end or config.END_DATE
    adjust = adjust or config.ADJUST
    codes = list_raw_stock_codes()
    if not codes:
        print("[data] raw/ has no stock csv yet")
        return
    print(f"[data] sync {len(codes)} symbol(s) through {end}")
    for i, code in enumerate(codes):
        if i:
            time.sleep(1.0)
        try:
            # start ignored for cache growth; filter uses config start only at return
            load_daily(code=code, start=config.START_DATE, end=end, adjust=adjust, use_cache=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[data] sync skip {code}: {exc}")
