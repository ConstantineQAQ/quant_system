"""模拟券商 - 撮合引擎与成本模型"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

import pandas as pd
from loguru import logger

from core.models import (
    Bar, Fill, Order, OrderSide, OrderStatus, OrderType, Portfolio
)
from core.config import settings


class CostModel:
    """
    A股交易成本模型：
    - 佣金：买卖双向，万3，最低5元
    - 印花税：卖出单向，千1
    - 滑点：按成交价的 bps 计
    """

    def __init__(
        self,
        commission_rate: float = settings.commission_rate,
        stamp_tax: float = settings.stamp_tax,
        slippage_bps: float = settings.slippage_bps,
        min_commission: float = settings.min_commission,
    ):
        self.commission_rate = commission_rate
        self.stamp_tax = stamp_tax
        self.slippage_bps = slippage_bps
        self.min_commission = min_commission

    def apply_slippage(self, price: float, side: OrderSide) -> float:
        """在成交价上加入滑点（买涨卖跌）"""
        slip = price * self.slippage_bps / 10_000
        return price + slip if side == OrderSide.BUY else price - slip

    def calc_commission(self, quantity: float, price: float, side: OrderSide) -> float:
        """计算佣金"""
        gross = quantity * price
        commission = max(gross * self.commission_rate, self.min_commission)
        if side == OrderSide.SELL:
            commission += gross * self.stamp_tax
        return commission


class SimBroker:
    """
    事件驱动模拟券商。
    每根 Bar 到来时，按 Bar 的 open 价撮合上一根 Bar 结束后提交的订单（"下一根开盘价成交"原则，严格防止未来数据）。
    """

    def __init__(
        self,
        portfolio: Portfolio,
        cost_model: Optional[CostModel] = None,
    ):
        self.portfolio = portfolio
        self.cost_model = cost_model or CostModel()
        self._pending_orders: dict[str, Order] = {}  # order_id -> Order
        self._fills: list[Fill] = []

    # ===== 下单接口 =====

    def submit_order(self, order: Order) -> None:
        """提交订单到待撮合队列"""
        order.status = OrderStatus.SUBMITTED
        self._pending_orders[order.order_id] = order
        logger.debug(f"Order submitted: {order.order_id} {order.side.value} {order.symbol} x{order.quantity}")

    def cancel_order(self, order_id: str) -> bool:
        """撤销订单"""
        if order_id in self._pending_orders:
            self._pending_orders[order_id].status = OrderStatus.CANCELLED
            del self._pending_orders[order_id]
            return True
        return False

    def cancel_all(self) -> None:
        """撤销全部待成交订单"""
        for order in list(self._pending_orders.values()):
            order.status = OrderStatus.CANCELLED
        self._pending_orders.clear()

    # ===== 撮合 =====

    def on_bar(self, bar: Bar) -> list[Fill]:
        """
        处理新 K线：
        1. 用该 Bar 的 open 撮合全部 pending 订单（对应该 symbol）
        2. 更新持仓的 last_price 用于 MTM
        """
        new_fills: list[Fill] = []

        # 先撮合该 symbol 的挂单
        to_match = [
            o for o in list(self._pending_orders.values())
            if o.symbol == bar.symbol and o.is_active
        ]

        for order in to_match:
            fill = self._match(order, bar)
            if fill:
                new_fills.append(fill)
                self._fills.append(fill)
                self.portfolio.apply_fill(fill)
                del self._pending_orders[order.order_id]

        # 更新持仓市价
        if bar.symbol in self.portfolio.positions:
            self.portfolio.positions[bar.symbol].last_price = bar.close

        return new_fills

    def _match(self, order: Order, bar: Bar) -> Optional[Fill]:
        """
        简单撮合：使用 Bar.open 作为成交价（+ 滑点）。
        限价单检查价格是否满足条件。
        """
        exec_price = self.cost_model.apply_slippage(bar.open, order.side)

        # 限价单价格检查
        if order.order_type == OrderType.LIMIT and order.price is not None:
            if order.side == OrderSide.BUY and exec_price > order.price:
                return None  # 买入：开盘价高于限价，不成交
            if order.side == OrderSide.SELL and exec_price < order.price:
                return None  # 卖出：开盘价低于限价，不成交

        # 数量检查：卖出时不超过持仓
        qty = order.quantity
        if order.side == OrderSide.SELL:
            pos = self.portfolio.positions.get(order.symbol)
            available = pos.quantity if pos else 0.0
            if available <= 0:
                order.status = OrderStatus.REJECTED
                return None
            qty = min(qty, available)

        commission = self.cost_model.calc_commission(qty, exec_price, order.side)
        fill = Fill(
            order_id=order.order_id,
            symbol=order.symbol,
            side=order.side,
            quantity=qty,
            price=exec_price,
            datetime=bar.datetime,
            commission=commission,
            slippage=abs(exec_price - bar.open) * qty,
        )
        order.filled_quantity += qty
        order.avg_fill_price = exec_price
        order.status = OrderStatus.FILLED
        order.update_time = bar.datetime
        return fill

    # ===== 查询 =====

    @property
    def pending_orders(self) -> list[Order]:
        return list(self._pending_orders.values())

    @property
    def all_fills(self) -> list[Fill]:
        return list(self._fills)

    def fills_as_df(self) -> pd.DataFrame:
        if not self._fills:
            return pd.DataFrame()
        return pd.DataFrame([
            {
                "datetime": f.datetime,
                "symbol": f.symbol,
                "side": f.side.value,
                "quantity": f.quantity,
                "price": f.price,
                "commission": f.commission,
                "slippage": f.slippage,
                "gross_value": f.gross_value,
            }
            for f in self._fills
        ])
