"""
期货 CTA 趋势策略 - 双均线 + ATR 止损
============================================================
逻辑：
  - 快线（短期均线）上穿慢线 → 做多
  - 快线下穿慢线 → 做空（或平仓）
  - 价格回撤超过 N 倍 ATR → 止损
  - 单品种仓位上限 = 总NAV * max_weight

适用：商品期货、股指期货等趋势性强的品种
"""
from __future__ import annotations

from collections import defaultdict
from typing import Optional

import pandas as pd

from core.models import Bar, Order, OrderSide, OrderType, Portfolio
from strategy.base import BaseStrategy


class CTAMomentumStrategy(BaseStrategy):
    """
    多品种双均线 CTA 策略。
    支持多空，每个品种独立持仓。
    """

    def __init__(
        self,
        fast_window: int = 20,
        slow_window: int = 60,
        atr_window: int = 14,
        atr_stop_mult: float = 3.0,
        max_weight_per_symbol: float = 0.20,
        contract_multiplier: float = 1.0,        # 合约乘数（股指 IF=300, 螺纹 RB=10 等）
    ):
        assert fast_window < slow_window, "快线窗口必须小于慢线"
        self.fast = fast_window
        self.slow = slow_window
        self.atr_window = atr_window
        self.atr_stop_mult = atr_stop_mult
        self.max_weight = max_weight_per_symbol
        self.multiplier = contract_multiplier

        # 每个 symbol 的历史 OHLC
        self._highs: dict[str, list[float]] = defaultdict(list)
        self._lows: dict[str, list[float]] = defaultdict(list)
        self._closes: dict[str, list[float]] = defaultdict(list)
        self._prev_signal: dict[str, int] = {}     # +1 多, -1 空, 0 空仓
        self._entry_price: dict[str, float] = {}

    def on_start(self, portfolio: Portfolio) -> None:
        self._highs.clear()
        self._lows.clear()
        self._closes.clear()
        self._prev_signal.clear()
        self._entry_price.clear()

    # ============ 计算 ============

    def _update_history(self, bar: Bar) -> None:
        keep = max(self.slow, self.atr_window) + 2
        self._highs[bar.symbol].append(bar.high)
        self._lows[bar.symbol].append(bar.low)
        self._closes[bar.symbol].append(bar.close)
        for d in (self._highs, self._lows, self._closes):
            if len(d[bar.symbol]) > keep * 2:
                d[bar.symbol] = d[bar.symbol][-keep:]

    def _compute_signal(self, sym: str) -> Optional[int]:
        closes = self._closes[sym]
        if len(closes) < self.slow:
            return None
        s = pd.Series(closes)
        fast_ma = s.rolling(self.fast).mean().iloc[-1]
        slow_ma = s.rolling(self.slow).mean().iloc[-1]
        if pd.isna(fast_ma) or pd.isna(slow_ma):
            return None
        return 1 if fast_ma > slow_ma else -1

    def _compute_atr(self, sym: str) -> Optional[float]:
        highs = self._highs[sym]
        lows = self._lows[sym]
        closes = self._closes[sym]
        if len(closes) < self.atr_window + 1:
            return None
        h = pd.Series(highs)
        l = pd.Series(lows)
        c = pd.Series(closes)
        tr = pd.concat([
            (h - l),
            (h - c.shift()).abs(),
            (l - c.shift()).abs(),
        ], axis=1).max(axis=1)
        return float(tr.rolling(self.atr_window).mean().iloc[-1])

    # ============ 主循环 ============

    def on_bars(
        self,
        bars: dict[str, Bar],
        portfolio: Portfolio,
        broker,
    ) -> list[Order]:
        orders: list[Order] = []

        for sym, bar in bars.items():
            self._update_history(bar)

            signal = self._compute_signal(sym)
            if signal is None:
                continue
            atr = self._compute_atr(sym)

            prev_signal = self._prev_signal.get(sym, 0)
            pos = portfolio.positions.get(sym)
            cur_qty = pos.quantity if pos else 0

            # 止损检查（有仓位时）
            if pos is not None and atr is not None and sym in self._entry_price:
                entry = self._entry_price[sym]
                loss_per_unit = (entry - bar.close) if cur_qty > 0 else (bar.close - entry)
                if loss_per_unit > self.atr_stop_mult * atr:
                    # 触发止损：平仓
                    orders.append(Order(
                        symbol=sym,
                        side=OrderSide.SELL if cur_qty > 0 else OrderSide.BUY,
                        quantity=abs(cur_qty),
                        order_type=OrderType.MARKET,
                        strategy_id="cta_momentum",
                        note="atr_stop_loss",
                    ))
                    self._prev_signal[sym] = 0
                    self._entry_price.pop(sym, None)
                    continue

            # 信号变化时调仓
            if signal == prev_signal:
                continue

            # 平掉旧仓
            if cur_qty != 0:
                orders.append(Order(
                    symbol=sym,
                    side=OrderSide.SELL if cur_qty > 0 else OrderSide.BUY,
                    quantity=abs(cur_qty),
                    order_type=OrderType.MARKET,
                    strategy_id="cta_momentum",
                    note="signal_flip_close",
                ))

            # 开新仓
            target_value = portfolio.nav * self.max_weight
            # 合约乘数：实际名义价值 = qty * price * multiplier
            target_qty = int(target_value / (bar.close * self.multiplier))
            if target_qty > 0:
                orders.append(Order(
                    symbol=sym,
                    side=OrderSide.BUY if signal > 0 else OrderSide.SELL,
                    quantity=target_qty,
                    order_type=OrderType.MARKET,
                    strategy_id="cta_momentum",
                    note=f"signal_{'long' if signal > 0 else 'short'}",
                ))
                self._entry_price[sym] = bar.close

            self._prev_signal[sym] = signal

        return orders
