"""Stock style profiling and strategy-profile routing."""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import akshare as ak
import pandas as pd

from src import config


@dataclass
class StockProfile:
    code: str
    profile: str
    tags: list[str] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)
    reason: str = ""


def _meta_path(code: str) -> Path:
    return config.DATA_DIR / f"meta_{code}.json"


def fetch_market_cap(code: str, use_cache: bool = True) -> float | None:
    """Total market cap in 亿元 if available; cached under data/raw/meta_{code}.json."""
    path = _meta_path(code)
    if use_cache and path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            cap = data.get("market_cap_yi")
            return float(cap) if cap is not None else None
        except Exception:  # noqa: BLE001
            pass

    last_err: Exception | None = None
    for attempt in range(1, 2):  # single try; offline/proxy often blocks eastmoney
        try:
            info = ak.stock_individual_info_em(symbol=code)
            # rows like item/value: 总市值
            cap = None
            if "item" in info.columns and "value" in info.columns:
                for _, row in info.iterrows():
                    if str(row["item"]) in ("总市值", "市值"):
                        cap = float(row["value"])
                        break
            if cap is not None:
                # eastmoney often returns 元
                cap_yi = cap / 1e8 if cap > 1e6 else cap
                path.write_text(
                    json.dumps({"market_cap_yi": cap_yi, "code": code}, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                return cap_yi
            return None
        except Exception as exc:  # noqa: BLE001
            last_err = exc
    return None


def _ret(series: pd.Series, n: int) -> float:
    if len(series) <= n:
        return float("nan")
    a, b = float(series.iloc[-n - 1]), float(series.iloc[-1])
    if a == 0:
        return float("nan")
    return b / a - 1.0


def compute_metrics(
    df: pd.DataFrame,
    market_df: pd.DataFrame | None = None,
    code: str = "",
    market_cap_yi: float | None = None,
) -> dict[str, Any]:
    """Compute style metrics from OHLCV (+ optional HS300 / market cap)."""
    d = df.sort_values("datetime").reset_index(drop=True)
    close = d["close"]
    vol = d["volume"]

    # Amount proxy: close * volume (volume in 手 → *100 ≈ 元)
    amount = close * vol * 100.0
    avg_amount_20 = float(amount.tail(20).mean()) if len(amount) >= 5 else float(amount.mean())

    # Turnover: use column if present, else volume / median volume
    if "turnover" in d.columns:
        turn_20 = float(pd.to_numeric(d["turnover"], errors="coerce").tail(20).mean())
    else:
        med = float(vol.tail(60).median()) if len(vol) >= 20 else float(vol.median())
        turn_20 = float((vol.tail(20) / med).mean()) if med > 0 else float("nan")

    ret_60 = _ret(close, 60)
    ret_120 = _ret(close, min(120, max(len(close) - 1, 1)))

    ma60 = close.rolling(60).mean()
    below_ma60_ratio = float((close.tail(60) < ma60.tail(60)).mean()) if len(close) >= 60 else float("nan")

    # Realized vol (daily std of returns)
    r = close.pct_change().dropna()
    vol_20 = float(r.tail(20).std()) if len(r) >= 20 else float(r.std())

    rs_60 = float("nan")
    if market_df is not None and not market_df.empty:
        m = market_df.sort_values("datetime")
        aligned = pd.merge(
            d[["datetime", "close"]].rename(columns={"close": "s"}),
            m[["datetime", "close"]].rename(columns={"close": "m"}),
            on="datetime",
            how="inner",
        )
        if len(aligned) > 60:
            s_ret = float(aligned["s"].iloc[-1] / aligned["s"].iloc[-61] - 1.0)
            m_ret = float(aligned["m"].iloc[-1] / aligned["m"].iloc[-61] - 1.0)
            rs_60 = s_ret - m_ret

    return {
        "code": code,
        "market_cap_yi": market_cap_yi,
        "avg_amount_20": avg_amount_20,
        "turnover_proxy_20": turn_20,
        "ret_60": ret_60,
        "ret_120": ret_120,
        "below_ma60_ratio_60": below_ma60_ratio,
        "vol_20": vol_20,
        "rs_60": rs_60,
    }


def classify(metrics: dict[str, Any]) -> StockProfile:
    """
    Priority routing:
      grind_down > rs_weak > high_turnover > large_bluechip > rs_strong > default
    """
    code = str(metrics.get("code") or "")
    tags: list[str] = []

    cap = metrics.get("market_cap_yi")
    avg_amt = float(metrics.get("avg_amount_20") or 0)
    turn = metrics.get("turnover_proxy_20")
    ret60 = metrics.get("ret_60")
    below = metrics.get("below_ma60_ratio_60")
    vol20 = metrics.get("vol_20")
    rs60 = metrics.get("rs_60")

    # Tags
    large = False
    if cap is not None and cap >= config.PROFILE_LARGE_CAP_YI:
        tags.append("市值大")
        large = True
    if avg_amt >= config.PROFILE_LARGE_AMOUNT:
        tags.append("大盘活跃/蓝筹流动性")
        large = True

    high_turn = False
    if turn == turn:  # not NaN
        # Real 换手率(%) usually 1~20; volume/median proxy usually ~0.5–3.
        if turn >= 3.5:  # either high 换手率 or elevated volume ratio
            high_turn = turn >= config.PROFILE_HIGH_TURNOVER or (
                turn < 20 and turn >= config.PROFILE_HIGH_VOLUME_RATIO
            )
    if high_turn:
        tags.append("换手率高")

    grind = (
        ret60 == ret60
        and ret60 <= config.PROFILE_GRIND_RET_60
        and below == below
        and below >= config.PROFILE_GRIND_BELOW_MA60
    )
    if grind:
        tags.append("持续阴跌")

    if large and vol20 == vol20 and vol20 <= config.PROFILE_BLUECHIP_VOL:
        tags.append("蓝筹/大盘股")

    if rs60 == rs60:
        if rs60 >= config.PROFILE_RS_STRONG:
            tags.append("跑赢大盘")
        elif rs60 <= config.PROFILE_RS_WEAK:
            tags.append("跑输大盘")

    # Route (priority)
    if grind:
        profile, reason = "grind_down", "持续阴跌：空仓观望"
    elif rs60 == rs60 and rs60 <= config.PROFILE_RS_WEAK:
        # 大票跑输大盘也不要用“慢牛持有”，否则容易在反弹里挨打
        if large:
            profile, reason = "large_weak", "大市值但跑输大盘：防守/少做"
        else:
            profile, reason = "rs_weak", "跑输大盘：轻仓短做/防守"
    elif high_turn and not large:
        profile, reason = "high_turnover", "高换手：短波段、紧止盈止损"
    elif rs60 == rs60 and rs60 >= config.PROFILE_RS_STRONG:
        profile, reason = "rs_strong", "跑赢大盘：趋势持有、放宽止盈"
    elif large:
        profile, reason = "large_bluechip", "大市值/蓝筹：趋势线持有"
    else:
        profile, reason = "default", "默认回踩波段"

    return StockProfile(code=code, profile=profile, tags=tags, metrics=metrics, reason=reason)


def profile_stock(
    code: str,
    df: pd.DataFrame,
    market_df: pd.DataFrame | None = None,
    use_cache: bool = True,
) -> StockProfile:
    cap = fetch_market_cap(code, use_cache=use_cache)
    metrics = compute_metrics(df, market_df=market_df, code=code, market_cap_yi=cap)
    return classify(metrics)


def profile_params(profile_name: str) -> dict[str, Any]:
    """Map profile → strategy name + SwingTrendStrategy params."""
    base = {
        "strategy": "swing",
        "fast": config.SWING_FAST,
        "slow": config.SWING_SLOW,
        "trend": config.SWING_TREND,
        "pullback_band": config.SWING_PULLBACK_BAND,
        "trail_dd": config.SWING_TRAIL_DD,
        "take_profit": config.SWING_TAKE_PROFIT,
        "position_pct": config.SWING_POSITION_PCT,
        "use_market_filter": True,
        "entry_mode": "pullback",
        "exit_mode": "trail",
    }
    overrides = {
        "grind_down": {
            "strategy": "cash",
            "position_pct": 0.0,
            "use_market_filter": False,
        },
        "large_weak": {
            # 大票弱势：基本空仓，避免反弹接刀
            "strategy": "cash",
            "position_pct": 0.0,
            "use_market_filter": False,
        },
        "rs_weak": {
            "fast": 15,
            "trail_dd": 0.05,
            "take_profit": 0.06,
            "position_pct": 0.4,
            "use_market_filter": True,
            "entry_mode": "pullback",
            "exit_mode": "trail",
        },
        "high_turnover": {
            "fast": 10,
            "trend": 60,
            "trail_dd": 0.06,
            "take_profit": 0.08,
            "position_pct": 0.6,
            "pullback_band": 0.03,
            "entry_mode": "pullback",
            "exit_mode": "trail",
        },
        "large_bluechip": {
            # 真正偏强的大票：站上120日线买入，跌破才卖；不用12%峰值止损洗掉长趋势
            "fast": 60,
            "trend": 120,
            "trail_dd": 0.0,
            "take_profit": 0.0,
            "position_pct": 0.9,
            "pullback_band": 0.02,
            "entry_mode": "trend",
            "exit_mode": "trend_only",
            "use_market_filter": True,
        },
        "rs_strong": {
            "fast": 20,
            "trend": 120,
            "trail_dd": 0.0,
            "take_profit": 0.0,
            "position_pct": 0.9,
            "pullback_band": 0.02,
            "entry_mode": "trend",
            "exit_mode": "trend_only",
        },
        "default": {
            "entry_mode": "pullback",
            "exit_mode": "trail",
        },
    }
    out = dict(base)
    out.update(overrides.get(profile_name, {}))
    return out


def format_profile(p: StockProfile) -> str:
    tags = ",".join(p.tags) if p.tags else "-"
    m = p.metrics
    cap = m.get("market_cap_yi")
    cap_s = f"{cap:.0f}亿" if isinstance(cap, (int, float)) and cap == cap else "n/a"
    rs = m.get("rs_60")
    rs_s = f"{rs * 100:.1f}%" if isinstance(rs, (int, float)) and rs == rs else "n/a"
    ret = m.get("ret_60")
    ret_s = f"{ret * 100:.1f}%" if isinstance(ret, (int, float)) and ret == ret else "n/a"
    return (
        f"profile={p.profile} | tags=[{tags}] | cap={cap_s} | "
        f"ret60={ret_s} | rs60={rs_s} | {p.reason}"
    )


def profile_to_dict(p: StockProfile) -> dict[str, Any]:
    return asdict(p)
