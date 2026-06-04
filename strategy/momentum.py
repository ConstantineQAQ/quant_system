"""
A股截面动量策略 Demo
===================================
逻辑：
  每月末，计算所有标的过去 N 天的动量得分（收益率），
  选出得分最高的 TOP_K 只股票等权持有，持有至下个月末换仓。

参数：
  lookback:  动量回看窗口（交易日数）默认 20
  top_k:     持仓股票数量，默认 10
  rebal_freq: 调仓频率（按交易日计），默认 20（约月度）
"""
from __future__ import annotations

from collections import defaultdict

import pandas as pd

from core.models import Bar, Order, OrderSide, OrderType, Portfolio
from strategy.base import BaseStrategy


class MomentumStrategy(BaseStrategy):
    """
    截面动量策略：每隔 rebal_freq 根 Bar 换仓一次，
    选过去 lookback 日涨幅最高的 top_k 只股票等权买入。
    """

    def __init__(
        self,
        lookback: int = 20,
        top_k: int = 10,
        rebal_freq: int = 20,
        max_weight: float = 0.15,      # 单票最大权重上限
    ):
        self.lookback = lookback
        self.top_k = top_k
        self.rebal_freq = rebal_freq
        self.max_weight = max_weight

        self._bar_count = 0
        self._price_history: dict[str, list[float]] = defaultdict(list)
        self._last_rebal_positions: set[str] = set()

    def on_start(self, portfolio: Portfolio) -> None:
        self._bar_count = 0
        self._price_history.clear()

    def on_bars(
        self,
        bars: dict[str, Bar],
        portfolio: Portfolio,
        broker,
    ) -> list[Order]:
        # 更新价格历史
        for sym, bar in bars.items():
            self._price_history[sym].append(bar.close)
            if len(self._price_history[sym]) > self.lookback + 5:
                self._price_history[sym].pop(0)

        self._bar_count += 1

        # 非换仓日不操作
        if self._bar_count % self.rebal_freq != 0:
            return []

        # 计算动量得分
        scores = {}
        for sym, prices in self._price_history.items():
            if len(prices) >= self.lookback:
                ret = prices[-1] / prices[-self.lookback] - 1
                scores[sym] = ret

        if not scores:
            return []

        # 选出 top_k
        sorted_syms = sorted(scores, key=lambda s: scores[s], reverse=True)
        target_syms = set(sorted_syms[: self.top_k])

        # 计算目标权重：等权
        weight = min(1.0 / len(target_syms), self.max_weight) if target_syms else 0.0

        orders = []
        nav = portfolio.nav

        # 1. 平掉不在目标池的持仓
        for sym, pos in list(portfolio.positions.items()):
            if sym not in target_syms and pos.quantity > 0:
                orders.append(Order(
                    symbol=sym,
                    side=OrderSide.SELL,
                    quantity=pos.quantity,
                    order_type=OrderType.MARKET,
                    strategy_id="momentum",
                    note="rebal_exit",
                ))

        # 2. 目标仓位买入/调整
        current_bar_prices = {sym: bar.close for sym, bar in bars.items()}

        for sym in target_syms:
            price = current_bar_prices.get(sym)
            if price is None or price <= 0:
                continue

            target_value = nav * weight
            target_qty = int(target_value / price / 100) * 100   # A股手数取整（100股/手）
            if target_qty <= 0:
                continue

            current_qty = portfolio.positions[sym].quantity if sym in portfolio.positions else 0
            diff_qty = target_qty - current_qty

            if diff_qty > 0:
                orders.append(Order(
                    symbol=sym,
                    side=OrderSide.BUY,
                    quantity=diff_qty,
                    order_type=OrderType.MARKET,
                    strategy_id="momentum",
                    note="rebal_entry",
                ))
            elif diff_qty < 0:
                orders.append(Order(
                    symbol=sym,
                    side=OrderSide.SELL,
                    quantity=abs(diff_qty),
                    order_type=OrderType.MARKET,
                    strategy_id="momentum",
                    note="rebal_trim",
                ))

        self._last_rebal_positions = target_syms
        return orders
