#!/usr/bin/env python3
"""CLI entry: load A-share data and run backtest."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import config
from src.backtest.runner import print_compare_table, run_backtest
from src.data_loader import load_daily, load_index_daily, list_raw_stock_codes, sync_raw_incremental


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="A-share backtest (auto profile / swing / dual_ma)")
    p.add_argument(
        "--strategy",
        choices=("auto", "swing", "dual_ma", "cash"),
        default=config.STRATEGY,
        help="auto=按画像分流；swing/dual_ma/cash=强制指定",
    )
    p.add_argument("--code", default=None, help="单标的主板代码")
    p.add_argument("--codes", default=None, help="多标的对比，逗号分隔")
    p.add_argument("--compare", action="store_true", help="用 COMPARE_SYMBOLS 批量对比")
    p.add_argument(
        "--sync-data",
        action="store_true",
        help="扫描 data/raw 已有股票 CSV，差量下载并写回后退出",
    )
    p.add_argument("--start", default=config.START_DATE, help="start date YYYY-MM-DD")
    p.add_argument("--end", default=config.END_DATE, help="end date YYYY-MM-DD")
    p.add_argument("--fast", type=int, default=None, help="fast MA override")
    p.add_argument("--slow", type=int, default=None, help="slow MA override")
    p.add_argument("--cash", type=float, default=config.INITIAL_CASH, help="initial cash")
    p.add_argument("--no-market-filter", action="store_true", help="关闭沪深300过滤")
    p.add_argument("--market-ma", type=int, default=config.MARKET_MA_PERIOD, help="大盘均线周期")
    p.add_argument("--no-cache", action="store_true", help="强制重拉区间并合并进缓存")
    p.add_argument("--plot", action="store_true", help="plot if GUI available")
    p.add_argument("--printlog", action="store_true", help="print each signal")
    return p.parse_args()


def _resolve_codes(args: argparse.Namespace) -> list[str]:
    if args.compare:
        return list(config.COMPARE_SYMBOLS)
    if args.codes:
        return [c.strip() for c in args.codes.split(",") if c.strip()]
    return [args.code or config.SYMBOL]


def main() -> None:
    args = parse_args()

    if args.sync_data:
        codes = list_raw_stock_codes()
        print(f"raw stocks: {', '.join(codes) if codes else '(none)'}")
        sync_raw_incremental(end=args.end)
        print("sync done.")
        return

    codes = _resolve_codes(args)
    # auto / swing usually need market for filter or RS
    need_market = (not args.no_market_filter) or args.strategy in ("auto", "swing")

    market_df = None
    if need_market:
        print(f"Loading HS300 {args.start} ~ {args.end} ...")
        market_df = load_index_daily(
            index_code=config.MARKET_INDEX,
            start=args.start,
            end=args.end,
            use_cache=not args.no_cache,
        )
        print(f"HS300 bars: {len(market_df)}")

    rows = []
    multi = len(codes) > 1
    for i, code in enumerate(codes):
        if i > 0:
            time.sleep(1.5)
        print(f"\nLoading {code} {args.start} ~ {args.end} ...")
        try:
            df = load_daily(
                code=code,
                start=args.start,
                end=args.end,
                use_cache=not args.no_cache,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[skip] {code}: {exc}")
            continue
        print(f"Bars: {len(df)}  ({df['datetime'].iloc[0].date()} → {df['datetime'].iloc[-1].date()})")
        summary = run_backtest(
            df,
            market_df=market_df,
            code=code,
            strategy=args.strategy,
            fast=args.fast,
            slow=args.slow,
            cash=args.cash,
            use_market_filter=False if args.no_market_filter else None,
            market_ma_period=args.market_ma,
            plot=args.plot and not multi,
            printlog=args.printlog and not multi,
            quiet=False,
        )
        rows.append(summary)

    if multi:
        if not rows:
            print("No symbols succeeded.")
            sys.exit(1)
        print_compare_table(rows)


if __name__ == "__main__":
    main()
