#!/usr/bin/env python3
"""Manage A-share universe ledger (list / data flags / RS / backtest marks)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import config
from src.universe import (
    LEDGER_PATH,
    TABLE_HTML,
    TABLE_MD,
    export_tables,
    refresh_data_flags,
    show_summary,
    sync_a_share_list,
)


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="A股主板台账 (60/00, 不含中小板 002)")
    p.add_argument("--sync-list", action="store_true", help="拉取沪A/深A主板 (60/00，不含 002)")
    p.add_argument(
        "--refresh",
        action="store_true",
        help="扫描 data/raw，标记已获取/未获取，并计算相对大盘收益",
    )
    p.add_argument("--export", action="store_true", help="导出 HTML/Markdown 表格")
    p.add_argument("--show", action="store_true", help="终端打印摘要（已获取股票）")
    p.add_argument("--rs-start", default=config.START_DATE, help="相对大盘收益起点")
    p.add_argument("--rs-end", default=config.END_DATE, help="相对大盘收益终点")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    did = False
    if args.sync_list:
        sync_a_share_list()
        did = True
    if args.refresh:
        refresh_data_flags(rs_start=args.rs_start, rs_end=args.rs_end)
        did = True
    if args.export or did:
        export_tables()
        did = True
    if args.show or not did:
        show_summary()
        print(f"\n台账 CSV : {LEDGER_PATH}")
        print(f"HTML表格 : {TABLE_HTML}")
        print(f"MD(已获取): {TABLE_MD}")


if __name__ == "__main__":
    main()
