"""Cash / flat strategy: no trades (for grind-down names)."""

from __future__ import annotations

import backtrader as bt

from src import config


class CashStrategy(bt.Strategy):
    """Stay in cash — used when profile says do not trade."""

    params = (
        ("fast", config.SWING_FAST),
        ("slow", config.SWING_SLOW),
        ("trend", config.SWING_TREND),
        ("pullback_band", config.SWING_PULLBACK_BAND),
        ("trail_dd", config.SWING_TRAIL_DD),
        ("take_profit", config.SWING_TAKE_PROFIT),
        ("position_pct", 0.0),
        ("use_market_filter", False),
        ("market_ma_period", config.MARKET_MA_PERIOD),
        ("printlog", False),
    )

    def next(self):
        return
