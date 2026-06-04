"""
OrderManager - 订单生命周期管理
============================================================
职责：
  - 维护订单全生命周期（PENDING → SUBMITTED → PARTIAL/FILLED/CANCELLED）
  - 监听 broker 回报，更新订单状态
  - 提供查询接口（active orders, history orders）
"""
from __future__ import annotations

from datetime import datetime
from typing import Callable, Optional

import pandas as pd
from loguru import logger

from core.models import Fill, Order, OrderStatus


class OrderManager:
    """订单管理器（实盘和回测共用）"""

    def __init__(self):
        self._orders: dict[str, Order] = {}      # order_id -> Order
        self._fills_by_order: dict[str, list[Fill]] = {}
        self._on_fill_callbacks: list[Callable[[Fill, Order], None]] = []
        self._on_status_callbacks: list[Callable[[Order], None]] = []

    # ===== 订阅回调 =====

    def on_fill(self, cb: Callable[[Fill, Order], None]) -> None:
        self._on_fill_callbacks.append(cb)

    def on_status_change(self, cb: Callable[[Order], None]) -> None:
        self._on_status_callbacks.append(cb)

    # ===== 录入 / 更新 =====

    def register(self, order: Order) -> None:
        """登记新订单"""
        self._orders[order.order_id] = order
        self._fills_by_order[order.order_id] = []
        logger.debug(f"OM 登记订单: {order.order_id} {order.side.value} {order.symbol} x{order.quantity}")

    def on_broker_fill(self, fill: Fill) -> None:
        """接收 broker 回报：更新订单状态 + 触发回调"""
        order = self._orders.get(fill.order_id)
        if order is None:
            logger.warning(f"OM 收到未知订单的成交: {fill.order_id}")
            return

        order.filled_quantity += fill.quantity
        order.avg_fill_price = (
            (order.avg_fill_price * (order.filled_quantity - fill.quantity)
             + fill.price * fill.quantity)
            / order.filled_quantity
            if order.filled_quantity > 0 else fill.price
        )
        order.update_time = fill.datetime
        self._fills_by_order[fill.order_id].append(fill)

        if order.filled_quantity >= order.quantity - 1e-8:
            order.status = OrderStatus.FILLED
        else:
            order.status = OrderStatus.PARTIAL

        for cb in self._on_fill_callbacks:
            try:
                cb(fill, order)
            except Exception as e:
                logger.exception(f"on_fill 回调异常: {e}")
        for cb in self._on_status_callbacks:
            try:
                cb(order)
            except Exception as e:
                logger.exception(f"on_status 回调异常: {e}")

    def on_broker_status(self, order_id: str, new_status: OrderStatus, reason: str = "") -> None:
        """接收 broker 状态变更（拒单/撤单等）"""
        order = self._orders.get(order_id)
        if order is None:
            return
        order.status = new_status
        order.update_time = datetime.now()
        if reason:
            order.note = reason
        for cb in self._on_status_callbacks:
            try:
                cb(order)
            except Exception:
                logger.exception("on_status 回调异常")

    # ===== 查询 =====

    def get(self, order_id: str) -> Optional[Order]:
        return self._orders.get(order_id)

    @property
    def active_orders(self) -> list[Order]:
        return [o for o in self._orders.values() if o.is_active]

    @property
    def all_orders(self) -> list[Order]:
        return list(self._orders.values())

    def orders_df(self) -> pd.DataFrame:
        if not self._orders:
            return pd.DataFrame()
        return pd.DataFrame([
            {
                "order_id": o.order_id,
                "symbol": o.symbol,
                "side": o.side.value,
                "quantity": o.quantity,
                "filled": o.filled_quantity,
                "avg_price": o.avg_fill_price,
                "status": o.status.value,
                "create_time": o.create_time,
                "update_time": o.update_time,
                "strategy_id": o.strategy_id,
                "note": o.note,
            }
            for o in self._orders.values()
        ])
