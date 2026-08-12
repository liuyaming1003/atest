"""A-share universe ledger: full list, data flags, RS vs market, backtest records."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import akshare as ak
import pandas as pd

from src import config
from src.data_loader import is_main_board_a

UNIVERSE_DIR = config.ROOT_DIR / "data" / "universe"
LEDGER_PATH = UNIVERSE_DIR / "a_shares.csv"
TRADES_DIR = UNIVERSE_DIR / "trades"
TABLE_HTML = UNIVERSE_DIR / "table.html"
TABLE_MD = UNIVERSE_DIR / "table_ready.md"

COLS = [
    "code",
    "name",
    "board",
    "has_data",
    "data_start",
    "data_end",
    "mkt_ret_pct",
    "stock_ret_pct",
    "rs_pct",
    "rs_label",
    "backtested",
    "bt_return_pct",
    "bt_profile",
    "bt_strategy",
    "bt_trades_n",
    "bt_updated_at",
    "trades_file",
]


def _board_of(code: str) -> str:
    if code.startswith("60"):
        return "沪市主板"
    if code.startswith("002"):
        return "中小板"
    if code.startswith("00"):
        return "深市主板"
    if code.startswith("30"):
        return "创业板"
    if code.startswith("68"):
        return "科创板"
    if code.startswith(("8", "4")):
        return "北交所"
    return "其他"


def ensure_dirs() -> None:
    UNIVERSE_DIR.mkdir(parents=True, exist_ok=True)
    TRADES_DIR.mkdir(parents=True, exist_ok=True)


def load_ledger() -> pd.DataFrame:
    ensure_dirs()
    if not LEDGER_PATH.exists():
        return pd.DataFrame({c: pd.Series(dtype="object") for c in COLS})
    df = pd.read_csv(LEDGER_PATH, dtype=str).fillna("")
    for c in COLS:
        if c not in df.columns:
            df[c] = ""
    df["code"] = df["code"].astype(str).str.zfill(6)
    return df[COLS]


def save_ledger(df: pd.DataFrame) -> None:
    ensure_dirs()
    out = df.copy()
    for c in COLS:
        if c not in out.columns:
            out[c] = ""
    out = out[COLS]
    out["code"] = out["code"].astype(str).str.zfill(6)
    out.to_csv(LEDGER_PATH, index=False)


def _filter_main_board(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["code"] = out["code"].astype(str).str.zfill(6)
    out = out[out["code"].map(is_main_board_a)].reset_index(drop=True)
    return out


def _fetch_a_share_frames(retries: int = 3) -> pd.DataFrame:
    """Fetch SH+SZ lists; keep only main board (60 + 00, excluding 002 SME)."""
    import time

    frames: list[pd.DataFrame] = []

    # Shanghai
    last_err: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            sh = ak.stock_info_sh_name_code()
            sh = sh.rename(columns={"证券代码": "code", "证券简称": "name"})[["code", "name"]]
            frames.append(sh)
            break
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            print(f"[universe] SH list failed ({attempt}/{retries}): {exc}")
            time.sleep(1.5 * attempt)
    else:
        raise RuntimeError("failed to fetch SH list") from last_err

    # Shenzhen
    for attempt in range(1, retries + 1):
        try:
            sz = ak.stock_info_sz_name_code()
            sz = sz.rename(columns={"A股代码": "code", "A股简称": "name"})[["code", "name"]]
            frames.append(sz)
            break
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            print(f"[universe] SZ list failed ({attempt}/{retries}): {exc}")
            time.sleep(1.5 * attempt)
    else:
        raise RuntimeError("failed to fetch SZ list") from last_err

    raw = pd.concat(frames, ignore_index=True)
    raw["code"] = raw["code"].astype(str).str.zfill(6)
    raw["name"] = raw["name"].astype(str).str.replace(r"\s+", "", regex=True)
    raw = raw.drop_duplicates(subset=["code"]).reset_index(drop=True)
    before = len(raw)
    raw = _filter_main_board(raw)
    print(f"[universe] main-board filter (60/00, no 002): {before} → {len(raw)}")
    return raw


def sync_a_share_list() -> pd.DataFrame:
    """Fetch 沪A/深A主板列表 (60 + 00，不含中小板 002) and merge into ledger."""
    ensure_dirs()
    print("[universe] fetching main-board list (60/00, no 002) via akshare ...")
    try:
        raw = _fetch_a_share_frames()
    except Exception as exc:  # noqa: BLE001
        print(f"[universe] SH/SZ path failed ({exc}), try stock_info_a_code_name ...")
        raw = ak.stock_info_a_code_name()
        raw = raw.rename(columns={"code": "code", "name": "name"})
        raw["code"] = raw["code"].astype(str).str.zfill(6)
        raw["name"] = raw["name"].astype(str).str.replace(r"\s+", "", regex=True)
        raw = _filter_main_board(raw)

    raw["board"] = raw["code"].map(_board_of)

    old = load_ledger()
    if old.empty:
        df = raw.copy()
        for c in COLS:
            if c not in df.columns:
                df[c] = ""
        df["has_data"] = "未获取"
        df["backtested"] = "未回测"
        df["rs_label"] = "-"
    else:
        df = raw.merge(old.drop(columns=["name", "board"], errors="ignore"), on="code", how="left")
        for c in COLS:
            if c not in df.columns:
                df[c] = ""
        df["has_data"] = df["has_data"].fillna("未获取").replace("", "未获取")
        df["backtested"] = df["backtested"].fillna("未回测").replace("", "未回测")
        df["rs_label"] = df["rs_label"].fillna("-").replace("", "-")

    df = df[COLS].sort_values(["board", "code"]).reset_index(drop=True)
    save_ledger(df)
    print(f"[universe] saved {len(df)} symbols → {LEDGER_PATH}")
    return df


def refresh_data_flags(
    rs_start: str | None = None,
    rs_end: str | None = None,
) -> pd.DataFrame:
    """Scan data/raw/{code}.csv, mark has_data, compute RS vs HS300."""
    rs_start = rs_start or config.START_DATE
    rs_end = rs_end or config.END_DATE
    start_ts = pd.Timestamp(rs_start)
    end_ts = pd.Timestamp(rs_end)

    df = load_ledger()
    if df.empty:
        df = sync_a_share_list()

    idx_path = config.DATA_DIR / f"idx_{config.MARKET_INDEX}.csv"
    mkt_ret = None
    if idx_path.exists():
        idx = pd.read_csv(idx_path, parse_dates=["datetime"]).sort_values("datetime")
        i_sub = idx[(idx["datetime"] >= start_ts) & (idx["datetime"] <= end_ts)]
        if len(i_sub) >= 2:
            mkt_ret = float(i_sub.iloc[-1]["close"] / i_sub.iloc[0]["close"] - 1.0) * 100.0

    has_count = 0
    for i, row in df.iterrows():
        code = str(row["code"]).zfill(6)
        path = config.DATA_DIR / f"{code}.csv"
        if not path.exists():
            # keep previous backtest fields; reset data/rs if missing
            if df.at[i, "has_data"] != "未获取":
                df.at[i, "has_data"] = "未获取"
                df.at[i, "data_start"] = ""
                df.at[i, "data_end"] = ""
                df.at[i, "stock_ret_pct"] = ""
                df.at[i, "rs_pct"] = ""
                df.at[i, "rs_label"] = "-"
                df.at[i, "mkt_ret_pct"] = ""
            continue

        bars = pd.read_csv(path, parse_dates=["datetime"]).sort_values("datetime")
        if bars.empty:
            df.at[i, "has_data"] = "未获取"
            continue

        has_count += 1
        df.at[i, "has_data"] = "已获取"
        df.at[i, "data_start"] = str(bars["datetime"].iloc[0].date())
        df.at[i, "data_end"] = str(bars["datetime"].iloc[-1].date())

        if mkt_ret is None:
            continue
        sub = bars[(bars["datetime"] >= start_ts) & (bars["datetime"] <= end_ts)]
        if len(sub) < 2:
            df.at[i, "mkt_ret_pct"] = round(mkt_ret, 2)
            df.at[i, "stock_ret_pct"] = ""
            df.at[i, "rs_pct"] = ""
            df.at[i, "rs_label"] = "-"
            continue
        # require start reasonably close to rs_start
        if sub.iloc[0]["datetime"] > start_ts + pd.Timedelta(days=10):
            df.at[i, "mkt_ret_pct"] = round(mkt_ret, 2)
            df.at[i, "stock_ret_pct"] = ""
            df.at[i, "rs_pct"] = ""
            df.at[i, "rs_label"] = "-"
            continue
        s_ret = float(sub.iloc[-1]["close"] / sub.iloc[0]["close"] - 1.0) * 100.0
        rs = s_ret - mkt_ret
        df.at[i, "mkt_ret_pct"] = round(mkt_ret, 2)
        df.at[i, "stock_ret_pct"] = round(s_ret, 2)
        df.at[i, "rs_pct"] = round(rs, 2)
        df.at[i, "rs_label"] = "跑赢" if rs >= 0 else "跑输"

    save_ledger(df)
    print(f"[universe] refresh done: has_data={has_count}/{len(df)}  RS窗口={rs_start}~{rs_end}")
    return df


def pair_transactions(trans: dict) -> list[dict[str, Any]]:
    """FIFO pair backtrader Transactions into round-trip trades."""
    lots: list[dict[str, Any]] = []
    closed: list[dict[str, Any]] = []
    for dt, rows in trans.items():
        day = pd.Timestamp(dt).strftime("%Y-%m-%d")
        for row in rows:
            size = int(row[0])
            price = float(row[1])
            if size > 0:
                lots.append({"buy_date": day, "buy_price": price, "size": size})
                continue
            need = -size
            while need > 0 and lots:
                lot = lots[0]
                take = min(need, lot["size"])
                ret = price / lot["buy_price"] - 1.0
                closed.append(
                    {
                        "buy_date": lot["buy_date"],
                        "buy_price": round(lot["buy_price"], 4),
                        "sell_date": day,
                        "sell_price": round(price, 4),
                        "size": take,
                        "return_pct": round(ret * 100.0, 2),
                    }
                )
                lot["size"] -= take
                need -= take
                if lot["size"] <= 0:
                    lots.pop(0)
    return closed


def record_backtest(
    code: str,
    summary: dict[str, Any],
    trade_records: list[dict[str, Any]] | None = None,
) -> None:
    """Mark backtested and persist trade list for one symbol."""
    code = str(code).zfill(6)
    ensure_dirs()
    df = load_ledger()
    if df.empty or code not in set(df["code"]):
        # ensure row exists
        if df.empty:
            df = sync_a_share_list()
        if code not in set(df["code"]):
            df = pd.concat(
                [
                    df,
                    pd.DataFrame(
                        [
                            {
                                "code": code,
                                "name": code,
                                "board": _board_of(code),
                                "has_data": "已获取",
                                "backtested": "未回测",
                                "rs_label": "-",
                            }
                        ]
                    ),
                ],
                ignore_index=True,
            )

    trades = trade_records or []
    trades_path = TRADES_DIR / f"{code}.json"
    payload = {
        "code": code,
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "summary": {
            "return_pct": summary.get("return_pct"),
            "buy_hold_pct": summary.get("buy_hold_pct"),
            "max_drawdown_pct": summary.get("max_drawdown_pct"),
            "profile": summary.get("profile"),
            "strategy": summary.get("strategy"),
            "total_trades": summary.get("total_trades"),
        },
        "trades": trades,
    }
    trades_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    idx = df.index[df["code"] == code]
    for i in idx:
        df.at[i, "has_data"] = "已获取"
        df.at[i, "backtested"] = "已回测"
        df.at[i, "bt_return_pct"] = round(float(summary.get("return_pct") or 0.0), 2)
        df.at[i, "bt_profile"] = summary.get("profile") or ""
        df.at[i, "bt_strategy"] = summary.get("strategy") or ""
        df.at[i, "bt_trades_n"] = int(summary.get("total_trades") or len(trades))
        df.at[i, "bt_updated_at"] = payload["updated_at"]
        df.at[i, "trades_file"] = str(trades_path.relative_to(config.ROOT_DIR))

    save_ledger(df)
    print(f"[universe] backtest recorded for {code} → {trades_path.name}")


def export_tables(df: pd.DataFrame | None = None) -> None:
    """Export HTML (full) + markdown (ready subset) tables."""
    ensure_dirs()
    df = load_ledger() if df is None else df

    # Markdown: only stocks with data or backtested (readable)
    ready = df[(df["has_data"] == "已获取") | (df["backtested"] == "已回测")].copy()
    ready = ready.sort_values(["rs_label", "rs_pct"], ascending=[True, False])
    lines = [
        f"# A股台账（已获取/已回测）",
        "",
        f"生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"主板(60/00,不含002)：{len(df)} | 已获取：{(df['has_data']=='已获取').sum()} | 已回测：{(df['backtested']=='已回测').sum()}",
        "",
        "| 代码 | 名称 | 板块 | 数据 | 相对大盘% | 标签 | 回测 | 回测收益% | 成交笔数 |",
        "|---|---|---|---|---:|---|---|---:|---:|",
    ]
    for _, r in ready.iterrows():
        rs = r["rs_pct"] if pd.notna(r["rs_pct"]) and str(r["rs_pct"]) != "" else "-"
        bt = r["bt_return_pct"] if pd.notna(r["bt_return_pct"]) and str(r["bt_return_pct"]) != "" else "-"
        n = r["bt_trades_n"] if pd.notna(r["bt_trades_n"]) and str(r["bt_trades_n"]) != "" else "-"
        lines.append(
            f"| {r['code']} | {r['name']} | {r['board']} | {r['has_data']} | {rs} | "
            f"{r['rs_label']} | {r['backtested']} | {bt} | {n} |"
        )
    TABLE_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # HTML full table (filterable via browser search)
    html_rows = []
    for _, r in df.iterrows():
        cls = "ok" if r["has_data"] == "已获取" else "miss"
        if r["backtested"] == "已回测":
            cls += " bt"
        html_rows.append(
            "<tr class='{cls}'>"
            f"<td>{r['code']}</td><td>{r['name']}</td><td>{r['board']}</td>"
            f"<td>{r['has_data']}</td><td>{r['rs_pct']}</td><td>{r['rs_label']}</td>"
            f"<td>{r['backtested']}</td><td>{r['bt_return_pct']}</td>"
            f"<td>{r['bt_trades_n']}</td><td>{r['trades_file']}</td>"
            "</tr>"
        )
    html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"/>
<title>A股台账</title>
<style>
body{{font-family:ui-sans-serif,system-ui;margin:24px;background:#f7f7f5;color:#1a1a1a}}
h1{{font-size:20px}}
.meta{{color:#666;margin-bottom:12px}}
input{{padding:8px 12px;width:320px;margin-bottom:12px}}
table{{border-collapse:collapse;width:100%;background:#fff;font-size:13px}}
th,td{{border:1px solid #ddd;padding:6px 8px;text-align:left}}
th{{background:#eee;position:sticky;top:0}}
tr.miss{{color:#999}}
tr.ok td:nth-child(4){{color:#0a7;font-weight:600}}
tr.bt td:nth-child(7){{color:#06c;font-weight:600}}
</style></head><body>
<h1>A股主板台账 (60/00, 不含中小板)</h1>
<div class="meta">共 {len(df)} 只 | 已获取 {(df['has_data']=='已获取').sum()} | 已回测 {(df['backtested']=='已回测').sum()} |
<a href="a_shares.csv">下载 CSV</a> | <a href="table_ready.md">已获取 Markdown</a></div>
<input id="q" placeholder="搜索代码/名称/板块/跑赢跑输..." oninput="filter()"/>
<table id="t"><thead><tr>
<th>代码</th><th>名称</th><th>板块</th><th>数据</th><th>相对大盘%</th><th>标签</th>
<th>回测</th><th>回测收益%</th><th>成交笔数</th><th>成交文件</th>
</tr></thead><tbody>
{''.join(html_rows)}
</tbody></table>
<script>
function filter(){{
  const q=document.getElementById('q').value.trim().toLowerCase();
  document.querySelectorAll('#t tbody tr').forEach(tr=>{{
    tr.style.display=!q||tr.innerText.toLowerCase().includes(q)?'':'none';
  }});
}}
</script></body></html>
"""
    TABLE_HTML.write_text(html, encoding="utf-8")
    print(f"[universe] tables → {TABLE_HTML.name}, {TABLE_MD.name}")


def show_summary() -> None:
    df = load_ledger()
    if df.empty:
        print("台账为空，请先: python run_universe.py --sync-list")
        return
    print(f"主板(60/00,不含002): {len(df)}")
    print(f"已获取: {(df['has_data']=='已获取').sum()}  未获取: {(df['has_data']!='已获取').sum()}")
    print(f"已回测: {(df['backtested']=='已回测').sum()}")
    ready = df[df["has_data"] == "已获取"]
    if not ready.empty:
        print("\n--- 已获取数据 ---")
        cols = ["code", "name", "has_data", "rs_pct", "rs_label", "backtested", "bt_return_pct", "bt_trades_n"]
        print(ready[cols].to_string(index=False))
