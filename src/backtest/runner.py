"""Assemble Cerebro, run backtest, print a short summary."""

from __future__ import annotations

from typing import Any

import backtrader as bt
import pandas as pd

from src import config
from src.stock_profile import format_profile, profile_params, profile_stock
from src.strategies.cash import CashStrategy
from src.strategies.dual_ma import DualMAStrategy
from src.strategies.swing_trend import SwingTrendStrategy

STRATEGIES = {
    "dual_ma": DualMAStrategy,
    "swing": SwingTrendStrategy,
    "cash": CashStrategy,
}


class AShareCommission(bt.CommInfoBase):
    """Simplified A-share costs: commission both sides + stamp duty on sell."""

    params = (
        ("commission", config.COMMISSION),
        ("stamp_duty", config.STAMP_DUTY),
        ("stocklike", True),
        ("commtype", bt.CommInfoBase.COMM_PERC),
        ("percabs", True),
        ("min_commission", config.MIN_COMMISSION),
    )

    def _getcommission(self, size, price, pseudoexec):
        value = abs(size) * price
        commission = value * self.p.commission
        if size < 0:  # sell
            commission += value * self.p.stamp_duty
        return max(commission, self.p.min_commission)


def _pandas_data(df: pd.DataFrame, name: str = "stock") -> bt.feeds.PandasData:
    data = df.copy()
    if "datetime" not in data.columns:
        raise ValueError("dataframe must contain a datetime column")
    # Only pass OHLCV to backtrader.
    keep = ["datetime", "open", "high", "low", "close", "volume"]
    data = data[[c for c in keep if c in data.columns]].set_index("datetime")
    feed = bt.feeds.PandasData(
        dataname=data,
        datetime=None,
        open="open",
        high="high",
        low="low",
        close="close",
        volume="volume",
        openinterest=-1,
    )
    feed._name = name
    return feed


def run_backtest(
    df: pd.DataFrame,
    *,
    market_df: pd.DataFrame | None = None,
    code: str | None = None,
    strategy: str | None = None,
    fast: int | None = None,
    slow: int | None = None,
    cash: float | None = None,
    use_market_filter: bool | None = None,
    market_ma_period: int | None = None,
    plot: bool = False,
    printlog: bool = False,
    quiet: bool = False,
) -> dict[str, Any]:
    strategy_req = (strategy or config.STRATEGY).lower()
    code = code or ""

    profile_info = None
    profile_name = "default"
    params = profile_params("default")

    if strategy_req == "auto":
        profile_info = profile_stock(code, df, market_df=market_df)
        profile_name = profile_info.profile
        params = profile_params(profile_name)
        strategy_name = params["strategy"]
        if not quiet:
            print(f"[auto] {format_profile(profile_info)}")
    else:
        strategy_name = strategy_req
        if strategy_name == "swing":
            params = profile_params("default")
            params["strategy"] = "swing"
        elif strategy_name == "cash":
            params = profile_params("grind_down")
        elif strategy_name == "dual_ma":
            params = {"strategy": "dual_ma"}

    if strategy_name not in STRATEGIES:
        raise ValueError(f"unknown strategy {strategy_name!r}; choose from {list(STRATEGIES)}")

    # CLI overrides
    if fast is not None:
        params["fast"] = fast
    if slow is not None:
        params["slow"] = slow

    cash = cash if cash is not None else config.INITIAL_CASH
    if use_market_filter is None:
        use_market_filter = bool(params.get("use_market_filter", config.USE_MARKET_FILTER))
    market_ma_period = (
        config.MARKET_MA_PERIOD if market_ma_period is None else market_ma_period
    )

    # cash strategy needs no market feed
    if strategy_name == "cash":
        use_market_filter = False

    if strategy_name == "swing":
        fast_v = int(params.get("fast", config.SWING_FAST))
        slow_v = int(params.get("slow", config.SWING_SLOW))
        if fast_v >= slow_v and slow_v > 0:
            # large_bluechip may set fast=30 trend=120; slow is unused — relax check
            slow_v = max(slow_v, fast_v + 1)
            params["slow"] = slow_v
    elif strategy_name == "dual_ma":
        fast_v = fast if fast is not None else config.FAST_PERIOD
        slow_v = slow if slow is not None else config.SLOW_PERIOD
        if fast_v >= slow_v:
            raise ValueError(f"fast period ({fast_v}) must be < slow period ({slow_v})")
    else:
        fast_v = int(params.get("fast", config.SWING_FAST))
        slow_v = int(params.get("slow", config.SWING_SLOW))

    if use_market_filter and market_df is None:
        raise ValueError("use_market_filter=True requires market_df")

    cerebro = bt.Cerebro()
    cerebro.adddata(_pandas_data(df, name=code or "stock"))
    if use_market_filter and market_df is not None:
        cerebro.adddata(_pandas_data(market_df, name="hs300"))

    strat_cls = STRATEGIES[strategy_name]
    if strategy_name == "dual_ma":
        strat_kwargs: dict[str, Any] = {
            "fast": fast_v,
            "slow": slow_v,
            "use_market_filter": use_market_filter,
            "market_ma_period": market_ma_period,
            "printlog": printlog,
        }
    else:
        strat_kwargs = {
            "fast": fast_v,
            "slow": slow_v,
            "trend": int(params.get("trend", config.SWING_TREND)),
            "pullback_band": float(params.get("pullback_band", config.SWING_PULLBACK_BAND)),
            "trail_dd": float(params.get("trail_dd", config.SWING_TRAIL_DD)),
            "take_profit": float(params.get("take_profit", config.SWING_TAKE_PROFIT)),
            "position_pct": float(params.get("position_pct", config.SWING_POSITION_PCT)),
            "entry_mode": str(params.get("entry_mode", "pullback")),
            "exit_mode": str(params.get("exit_mode", "trail")),
            "use_market_filter": use_market_filter,
            "market_ma_period": market_ma_period,
            "printlog": printlog,
        }

    cerebro.addstrategy(strat_cls, **strat_kwargs)
    cerebro.broker.setcash(cash)
    cerebro.broker.addcommissioninfo(
        AShareCommission(
            commission=config.COMMISSION,
            stamp_duty=config.STAMP_DUTY,
            min_commission=config.MIN_COMMISSION,
        )
    )

    cerebro.addanalyzer(bt.analyzers.SharpeRatio, _name="sharpe", timeframe=bt.TimeFrame.Days)
    cerebro.addanalyzer(bt.analyzers.DrawDown, _name="drawdown")
    cerebro.addanalyzer(bt.analyzers.TradeAnalyzer, _name="trades")
    cerebro.addanalyzer(bt.analyzers.Transactions, _name="transactions")

    start_value = cerebro.broker.getvalue()
    results = cerebro.run()
    strat = results[0]
    end_value = cerebro.broker.getvalue()

    dd = strat.analyzers.drawdown.get_analysis()
    trades = strat.analyzers.trades.get_analysis()
    sharpe = strat.analyzers.sharpe.get_analysis()
    trans = strat.analyzers.transactions.get_analysis()

    total_trades = 0
    if trades and "total" in trades:
        total_trades = trades.total.get("total", 0) or 0

    from src.universe import pair_transactions, record_backtest

    trade_records = pair_transactions(trans or {})

    bh = float(df["close"].iloc[-1] / df["close"].iloc[0] - 1.0) * 100.0

    summary = {
        "code": code or "",
        "strategy": strategy_name,
        "strategy_req": strategy_req,
        "profile": profile_name if strategy_req == "auto" else strategy_req,
        "profile_tags": profile_info.tags if profile_info else [],
        "profile_reason": profile_info.reason if profile_info else "",
        "start_value": start_value,
        "end_value": end_value,
        "return_pct": (end_value / start_value - 1.0) * 100.0,
        "buy_hold_pct": bh,
        "max_drawdown_pct": float(dd.max.drawdown) if dd else 0.0,
        "sharpe": sharpe.get("sharperatio"),
        "total_trades": total_trades,
        "trade_records": trade_records,
        "fast": fast_v,
        "slow": slow_v,
        "buy_weights": config.BUY_WEIGHTS,
        "buy_drop_pct": config.BUY_DROP_PCT,
        "sell_steps": config.SELL_STEPS,
        "commission": config.COMMISSION,
        "use_market_filter": use_market_filter,
        "market_ma_period": market_ma_period,
        "trail_dd": float(params.get("trail_dd", config.SWING_TRAIL_DD)),
        "take_profit": float(params.get("take_profit", config.SWING_TAKE_PROFIT)),
        "trend": int(params.get("trend", config.SWING_TREND)),
        "position_pct": float(params.get("position_pct", config.SWING_POSITION_PCT)),
        "entry_mode": str(params.get("entry_mode", "pullback")),
        "exit_mode": str(params.get("exit_mode", "trail")),
    }

    if code:
        try:
            record_backtest(code, summary, trade_records)
        except Exception as exc:  # noqa: BLE001
            print(f"[universe] record failed: {exc}")

    if not quiet:
        print_summary(summary)
        if trade_records and printlog:
            print("--- trades ---")
            for t in trade_records:
                print(
                    f"  {t['buy_date']}@{t['buy_price']:.2f} -> "
                    f"{t['sell_date']}@{t['sell_price']:.2f}  "
                    f"size={t['size']}  ret={t['return_pct']:+.2f}%"
                )

    if plot:
        try:
            cerebro.plot()
        except Exception as exc:  # noqa: BLE001
            print(f"[plot skipped] {exc}")

    return summary


def print_summary(summary: dict[str, Any]) -> None:
    sharpe = summary["sharpe"]
    sharpe_txt = f"{sharpe:.4f}" if isinstance(sharpe, (int, float)) and sharpe is not None else "n/a"
    mkt = (
        f"ON (HS300>{summary['market_ma_period']}MA)"
        if summary["use_market_filter"]
        else "OFF"
    )
    title = summary.get("code") or "Backtest"
    print(f"========== {title} ==========")
    print(f"Strategy         : {summary['strategy']} (req={summary.get('strategy_req')})")
    if summary.get("profile"):
        tags = ",".join(summary.get("profile_tags") or []) or "-"
        print(f"Profile          : {summary['profile']} [{tags}]")
        if summary.get("profile_reason"):
            print(f"Route reason     : {summary['profile_reason']}")
    print(f"MA fast/slow     : {summary['fast']} / {summary['slow']}")
    print(f"Market filter    : {mkt}")
    if summary["strategy"] in ("swing", "cash"):
        tp = summary["take_profit"]
        tp_txt = f"{tp * 100:.0f}%" if tp > 0 else "off"
        trail = summary["trail_dd"]
        trail_txt = f"{trail * 100:.0f}%" if trail > 0 else "off"
        print(
            f"Swing rules      : entry={summary.get('entry_mode')} / "
            f"exit={summary.get('exit_mode')} / TP={tp_txt} / trail={trail_txt} / "
            f"trendMA={summary['trend']} / pos={summary['position_pct'] * 100:.0f}%"
        )
    elif summary["strategy"] == "dual_ma":
        buy_w = "/".join(f"{int(w * 10)}成" for w in summary["buy_weights"])
        sell_desc = ", ".join(
            f"+{int(g * 100)}%卖{int(f * 10)}成" for g, f in summary["sell_steps"]
        )
        print(f"Buy ladder       : {buy_w} (跌{summary['buy_drop_pct'] * 100:.0f}%补仓)")
        print(f"Sell ladder      : {sell_desc}；余仓死叉清仓")
    print(f"Commission       : 万{summary['commission'] * 10000:.0f}")
    print(f"Start value      : {summary['start_value']:,.2f}")
    print(f"End value        : {summary['end_value']:,.2f}")
    print(f"Strategy return  : {summary['return_pct']:.2f}%")
    print(f"Buy&hold return  : {summary['buy_hold_pct']:.2f}%")
    print(f"Max drawdown     : {summary['max_drawdown_pct']:.2f}%")
    print(f"Sharpe           : {sharpe_txt}")
    print(f"Total trades     : {summary['total_trades']}")
    print("======================================")


def print_compare_table(rows: list[dict[str, Any]]) -> None:
    print("\n========== Multi-stock compare ==========")
    header = f"{'code':<8} {'profile':<16} {'strat%':>8} {'bh%':>8} {'mdd%':>8} {'trades':>7}"
    print(header)
    print("-" * len(header))
    for s in rows:
        print(
            f"{s.get('code', ''):<8} "
            f"{str(s.get('profile', '')):<16} "
            f"{s['return_pct']:>7.2f}% "
            f"{s['buy_hold_pct']:>7.2f}% "
            f"{s['max_drawdown_pct']:>7.2f}% "
            f"{s['total_trades']:>7d}"
        )
    print("=========================================")
