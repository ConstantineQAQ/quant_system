"""
风险平价多资产组合策略
============================================================
逻辑：
  - 每隔 N 天根据各资产历史波动率分配权重
  - 高波动品种权重低，低波动品种权重高
  - 目标：每个资产对组合风险的贡献相等

数学：
  weight_i ∝ 1 / volatility_i
  然后归一化使 sum(weight) = leverage（默认 1）
"""
from __future__ import annotations

from collections import defaultdict
from typing import Optional

import numpy as np
import pandas as pd

from core.models import Bar, Order, OrderSide, OrderType, Portfolio
from strategy.base import BaseStrategy


class RiskParityStrategy(BaseStrategy):
    """
    风险平价：用滚动波动率倒数作为权重。
    适用：多资产组合（股+债+商品+黄金）。
    """

    def __init__(
        self,
        lookback: int = 60,
        rebal_freq: int = 20,
        target_vol: Optional[float] = None,   # 设定后总仓位会缩放到该年化波动
        leverage: float = 1.0,                # 不用波动率目标时，总权重 = leverage
        min_lot: int = 100,
    ):
        self.lookback = lookback
        self.rebal_freq = rebal_freq
        self.target_vol = target_vol
        self.leverage = leverage
        self.min_lot = min_lot

        self._bar_count = 0
        self._closes: dict[str, list[float]] = defaultdict(list)

    def on_start(self, portfolio: Portfolio) -> None:
        self._bar_count = 0
        self._closes.clear()

    def on_bars(self, bars, portfolio, broker) -> list[Order]:
        for sym, bar in bars.items():
            self._closes[sym].append(bar.close)
            # 节省内存
            if len(self._closes[sym]) > self.lookback * 3:
                self._closes[sym] = self._closes[sym][-self.lookback * 2:]

        self._bar_count += 1
        if self._bar_count % self.rebal_freq != 0:
            return []

        # 计算各资产年化波动率
        vols: dict[str, float] = {}
        for sym, prices in self._closes.items():
            if len(prices) < self.lookback:
                continue
            ret = pd.Series(prices).pct_change().dropna()
            sigma = ret.iloc[-self.lookback:].std() * np.sqrt(252)
            if sigma > 0:
                vols[sym] = sigma

        if not vols:
            return []

        # 权重 = 1/vol，归一化
        inv_vol = {s: 1.0 / v for s, v in vols.items()}
        total = sum(inv_vol.values())
        raw_weights = {s: w / total for s, w in inv_vol.items()}

        # 应用 leverage 或 target_vol
        if self.target_vol is not None:
            # 估算等权组合波动率（简化版，忽略相关性）
            port_vol = sum((w * vols[s]) ** 2 for s, w in raw_weights.items()) ** 0.5
            scale = self.target_vol / port_vol if port_vol > 0 else 1.0
            scale = min(scale, 1.5)   # 防止过度加杠杆
        else:
            scale = self.leverage

        target_weights = {s: w * scale for s, w in raw_weights.items()}
        return self._build_orders(target_weights, bars, portfolio)

    def _build_orders(
        self,
        target_weights: dict[str, float],
        bars: dict[str, Bar],
        portfolio: Portfolio,
    ) -> list[Order]:
        orders: list[Order] = []
        nav = portfolio.nav

        # 不在目标集中的全部平仓
        target_syms = set(target_weights)
        for sym, pos in list(portfolio.positions.items()):
            if sym not in target_syms and pos.quantity > 0:
                orders.append(Order(
                    symbol=sym, side=OrderSide.SELL,
                    quantity=pos.quantity, order_type=OrderType.MARKET,
                    strategy_id="risk_parity", note="rebalance_exit",
                ))

        for sym, weight in target_weights.items():
            if sym not in bars:
                continue
            price = bars[sym].close
            if price <= 0:
                continue
            target_qty = int(nav * weight / price / self.min_lot) * self.min_lot
            cur_qty = portfolio.positions[sym].quantity if sym in portfolio.positions else 0
            diff = target_qty - cur_qty

            if diff > 0:
                orders.append(Order(
                    symbol=sym, side=OrderSide.BUY,
                    quantity=diff, order_type=OrderType.MARKET,
                    strategy_id="risk_parity", note="rebalance_buy",
                ))
            elif diff < 0:
                orders.append(Order(
                    symbol=sym, side=OrderSide.SELL,
                    quantity=abs(diff), order_type=OrderType.MARKET,
                    strategy_id="risk_parity", note="rebalance_sell",
                ))

        return orders
