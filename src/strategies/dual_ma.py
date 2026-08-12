"""Dual MA with 5/3/2 buy ladder, TP sells, and optional HS300 market filter.

Buy:
  - Gold cross → buy 50% of cash budget (only if market filter OK)
  - Price -10% from last buy → buy 30%
  - Price -10% again → buy 20%

Sell (vs average cost):
  - +20% → sell 30% of base position size
  - +30% → sell 20% of base position size
  - Death cross → close remaining

Market filter (optional 2nd data feed = 沪深300):
  - Allow new open/add only when index close > SMA(market_ma_period)

Note: Full A-share T+1 and limit-up/limit-down matching are NOT enforced here.
"""

from __future__ import annotations

import backtrader as bt

from src import config


class DualMAStrategy(bt.Strategy):
    params = (
        ("fast", config.FAST_PERIOD),
        ("slow", config.SLOW_PERIOD),
        ("buy_weights", config.BUY_WEIGHTS),
        ("buy_drop_pct", config.BUY_DROP_PCT),
        ("sell_steps", config.SELL_STEPS),
        ("use_market_filter", config.USE_MARKET_FILTER),
        ("market_ma_period", config.MARKET_MA_PERIOD),
        ("printlog", False),
    )

    def __init__(self):
        self.fast_ma = bt.ind.SMA(self.data.close, period=self.p.fast)
        self.slow_ma = bt.ind.SMA(self.data.close, period=self.p.slow)
        self.crossover = bt.ind.CrossOver(self.fast_ma, self.slow_ma)

        self.market_ma = None
        if self.p.use_market_filter and len(self.datas) > 1:
            self.market_ma = bt.ind.SMA(self.datas[1].close, period=self.p.market_ma_period)

        self.order = None
        self.buy_stage = 0
        self.last_buy_price = None
        self.sell_stage = 0
        self.base_size = 0
        self.start_cash = None
        self._bought_this_bar = False
        self._sold_this_bar = False
        self._pending_tp = False

    def start(self):
        self.start_cash = float(self.broker.getcash())

    def _reset_cycle(self):
        self.buy_stage = 0
        self.last_buy_price = None
        self.sell_stage = 0
        self.base_size = 0
        self._pending_tp = False

    def _market_ok(self) -> bool:
        """Bull market if index close is above its SMA."""
        if not self.p.use_market_filter or self.market_ma is None:
            return True
        m = self.datas[1]
        # Not enough bars / not aligned yet.
        if len(m) < self.p.market_ma_period or len(self.market_ma) < 1:
            return False
        return float(m.close[0]) > float(self.market_ma[0])

    def notify_order(self, order):
        if order.status in (order.Submitted, order.Accepted):
            return

        if order.status == order.Completed and order.isbuy():
            self.buy_stage += 1
            self.last_buy_price = float(order.executed.price)
            self._bought_this_bar = True
            if self.p.printlog:
                w = self.p.buy_weights
                print(
                    f"BUY  {self.data.datetime.date(0)} "
                    f"size={int(order.executed.size)} px={order.executed.price:.2f} "
                    f"leg={self.buy_stage}/{len(w)} weight={w[self.buy_stage - 1]:.0%}"
                )
        elif order.status == order.Completed and order.issell():
            self._sold_this_bar = True
            if self._pending_tp:
                self.sell_stage += 1
                self._pending_tp = False
            if self.p.printlog:
                print(
                    f"SELL {self.data.datetime.date(0)} "
                    f"size={int(abs(order.executed.size))} px={order.executed.price:.2f} "
                    f"tp_stage={self.sell_stage}"
                )
            if not self.position:
                self._reset_cycle()
        elif order.status in (order.Canceled, order.Margin, order.Rejected):
            self._pending_tp = False

        if order.status in (order.Completed, order.Canceled, order.Margin, order.Rejected):
            self.order = None

    def _lot_from_budget(self, budget: float) -> int:
        price = float(self.data.close[0])
        if price <= 0 or budget <= 0:
            return 0
        affordable = budget / price * 0.995
        return int(affordable / 100) * 100

    def _lot_from_shares(self, shares: float) -> int:
        return int(shares / 100) * 100

    def _try_buy_leg(self, reason: str) -> None:
        if not self._market_ok():
            if self.p.printlog:
                print(f"SKIP {reason} {self.data.datetime.date(0)}: market filter blocked")
            return
        weights = self.p.buy_weights
        if self.buy_stage >= len(weights):
            return
        weight = float(weights[self.buy_stage])
        budget = min(self.start_cash * weight, self.broker.getcash())
        size = self._lot_from_budget(budget)
        if size < 100:
            if self.p.printlog:
                print(
                    f"SKIP {reason} {self.data.datetime.date(0)}: "
                    f"budget too low for 1 lot (budget={budget:.2f}, px={self.data.close[0]:.2f})"
                )
            return
        self.order = self.buy(size=size)
        if self.p.printlog:
            print(f"SIGNAL {reason} {self.data.datetime.date(0)} size={size} weight={weight:.0%}")

    def _try_take_profit(self) -> bool:
        """Return True if a sell order was placed."""
        steps = self.p.sell_steps
        if self.sell_stage >= len(steps) or not self.position:
            return False

        avg = float(self.position.price)
        if avg <= 0:
            return False
        gain = float(self.data.close[0]) / avg - 1.0
        target_gain, sell_frac = steps[self.sell_stage]
        if gain < float(target_gain):
            return False

        if self.sell_stage == 0:
            self.base_size = int(self.position.size)

        raw = self.base_size * float(sell_frac)
        size = self._lot_from_shares(raw)
        size = min(size, int(self.position.size))
        if size < 100:
            return False
        if int(self.position.size) - size < 100 and self.sell_stage < len(steps) - 1:
            size = self._lot_from_shares(int(self.position.size) - 100)
            if size < 100:
                return False

        self._pending_tp = True
        self.order = self.sell(size=size)
        if self.p.printlog:
            print(
                f"SIGNAL tp{self.sell_stage + 1} {self.data.datetime.date(0)} "
                f"size={size} gain={gain:.1%} target={float(target_gain):.0%}"
            )
        return True

    def next(self):
        if self.order:
            return

        bought_this_bar = self._bought_this_bar
        sold_this_bar = self._sold_this_bar
        self._bought_this_bar = False
        self._sold_this_bar = False

        # Remaining position: death cross clears all.
        if self.position and self.crossover < 0:
            self._pending_tp = False
            self.order = self.close()
            if self.p.printlog:
                print(f"SIGNAL exit {self.data.datetime.date(0)} death-cross")
            return

        # Take profit before new buys on the same bar.
        if self.position and not sold_this_bar and not bought_this_bar:
            if self._try_take_profit():
                return

        # First leg on gold cross (market filter applied inside).
        if not self.position and self.crossover > 0:
            self._try_buy_leg("open")
            return

        # Add: -10% from last buy, still uptrend, and not yet taking profit.
        if (
            self.position
            and not bought_this_bar
            and not sold_this_bar
            and self.buy_stage < len(self.p.buy_weights)
            and self.sell_stage == 0
            and self.fast_ma[0] > self.slow_ma[0]
            and self.last_buy_price is not None
        ):
            trigger = self.last_buy_price * (1.0 - float(self.p.buy_drop_pct))
            if self.data.close[0] <= trigger:
                self._try_buy_leg("add")
