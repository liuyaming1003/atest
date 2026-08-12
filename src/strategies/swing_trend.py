"""Swing: uptrend + (pullback | trend) entry + (trail | trend-only) exit."""

from __future__ import annotations

import backtrader as bt

from src import config


class SwingTrendStrategy(bt.Strategy):
    params = (
        ("fast", config.SWING_FAST),  # pullback MA
        ("slow", config.SWING_SLOW),
        ("trend", config.SWING_TREND),
        ("pullback_band", config.SWING_PULLBACK_BAND),
        ("trail_dd", config.SWING_TRAIL_DD),
        ("take_profit", config.SWING_TAKE_PROFIT),
        ("position_pct", config.SWING_POSITION_PCT),
        # pullback = 回踩再买入; trend = 站上趋势线买入（更适合慢牛大票）
        ("entry_mode", "pullback"),
        # trail = 峰值回撤离场; trend_only = 仅跌破趋势线离场（避免深回撤被洗）
        ("exit_mode", "trail"),
        ("use_market_filter", config.USE_MARKET_FILTER),
        ("market_ma_period", config.MARKET_MA_PERIOD),
        ("printlog", False),
    )

    def __init__(self):
        self.ma_pull = bt.ind.SMA(self.data.close, period=self.p.fast)
        self.ma_trend = bt.ind.SMA(self.data.close, period=self.p.trend)
        self.reclaim_pull = bt.ind.CrossOver(self.data.close, self.ma_pull)
        self.reclaim_trend = bt.ind.CrossOver(self.data.close, self.ma_trend)

        self.market_ma = None
        if self.p.use_market_filter and len(self.datas) > 1:
            self.market_ma = bt.ind.SMA(self.datas[1].close, period=self.p.market_ma_period)

        self.order = None
        self.entry_price = None
        self.peak_price = None
        self.seen_pullback = False
        self.start_cash = None

    def start(self):
        self.start_cash = float(self.broker.getcash())

    def _market_ok(self) -> bool:
        if not self.p.use_market_filter or self.market_ma is None:
            return True
        m = self.datas[1]
        if len(m) < self.p.market_ma_period or len(self.market_ma) < 1:
            return False
        return float(m.close[0]) > float(self.market_ma[0])

    def _is_uptrend(self) -> bool:
        return (
            float(self.data.close[0]) > float(self.ma_trend[0])
            and float(self.ma_pull[0]) > float(self.ma_trend[0])
        )

    def notify_order(self, order):
        if order.status in (order.Submitted, order.Accepted):
            return
        if order.status == order.Completed and order.isbuy():
            self.entry_price = float(order.executed.price)
            self.peak_price = self.entry_price
            self.seen_pullback = False
            if self.p.printlog:
                print(
                    f"BUY  {self.data.datetime.date(0)} "
                    f"size={int(order.executed.size)} px={order.executed.price:.2f}"
                )
        elif order.status == order.Completed and order.issell():
            if self.p.printlog:
                print(
                    f"SELL {self.data.datetime.date(0)} "
                    f"size={int(abs(order.executed.size))} px={order.executed.price:.2f}"
                )
            if not self.position:
                self.entry_price = None
                self.peak_price = None
                self.seen_pullback = False
        if order.status in (order.Completed, order.Canceled, order.Margin, order.Rejected):
            self.order = None

    def _lot_size(self) -> int:
        price = float(self.data.close[0])
        if price <= 0:
            return 0
        budget = min(self.start_cash * float(self.p.position_pct), self.broker.getcash())
        return int(budget / price * 0.995 / 100) * 100

    def _place_buy(self, reason: str) -> None:
        size = self._lot_size()
        if size < 100:
            if self.p.printlog:
                print(f"SKIP enter {self.data.datetime.date(0)}: cash too low")
            return
        self.order = self.buy(size=size)
        if self.p.printlog:
            print(f"SIGNAL enter {self.data.datetime.date(0)} size={size} ({reason})")

    def _try_enter(self) -> None:
        if not self._market_ok():
            self.seen_pullback = False
            return

        mode = str(self.p.entry_mode)
        if mode == "trend":
            # 站上长期趋势线才买，避免弱势反弹里反复抄底
            if self.reclaim_trend > 0 and float(self.ma_pull[0]) >= float(self.ma_trend[0]):
                self._place_buy("trend reclaim")
            return

        # default: pullback reclaim
        if not self._is_uptrend():
            self.seen_pullback = False
            return

        close = float(self.data.close[0])
        ma = float(self.ma_pull[0])
        if ma <= 0:
            return

        band = float(self.p.pullback_band)
        if close <= ma * (1.0 + band):
            self.seen_pullback = True

        if self.seen_pullback and self.reclaim_pull > 0:
            self._place_buy("pullback reclaim")

    def _try_exit(self) -> None:
        close = float(self.data.close[0])
        if self.peak_price is None or self.entry_price is None:
            return
        self.peak_price = max(self.peak_price, close)

        gain = close / self.entry_price - 1.0
        peak_dd = close / self.peak_price - 1.0
        exit_mode = str(self.p.exit_mode)

        if float(self.p.take_profit) > 0 and gain >= float(self.p.take_profit):
            self.order = self.close()
            if self.p.printlog:
                print(f"SIGNAL tp {self.data.datetime.date(0)} gain={gain:.1%}")
            return

        if exit_mode != "trend_only" and float(self.p.trail_dd) > 0:
            if peak_dd <= -float(self.p.trail_dd):
                self.order = self.close()
                if self.p.printlog:
                    print(f"SIGNAL trail {self.data.datetime.date(0)} peakDD={peak_dd:.1%}")
                return

        # Always allow hard trend break as last line of defense
        if close < float(self.ma_trend[0]):
            self.order = self.close()
            if self.p.printlog:
                print(f"SIGNAL trend-lost {self.data.datetime.date(0)}")

    def next(self):
        if self.order:
            return
        if self.position:
            self._try_exit()
        else:
            self._try_enter()
