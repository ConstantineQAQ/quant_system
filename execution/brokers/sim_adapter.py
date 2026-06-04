"""
SimBrokerAdapter - 模拟券商适配器（实盘前的过渡）

特点：
  - 实现 BaseBrokerAdapter 接口，可与 OrderManager 配合
  - 内部复用 backtest.broker.SimBroker 做撮合
  - 模拟实盘的延迟/成交回报异步通知

实盘改造时，只需把这个类换成 XTPAdapter/CTPAdapter，上层代码不需要改。
"""
from __future__ import annotations

from typing import Optional

from loguru import logger

from backtest.broker import SimBroker
from core.models import Bar, Fill, Order, OrderStatus, Portfolio
from execution.brokers.base import BaseBrokerAdapter


class SimBrokerAdapter(BaseBrokerAdapter):
    """
    模拟券商适配器，包装 backtest.SimBroker。
    """

    def __init__(self, portfolio: Portfolio):
        self.portfolio = portfolio
        self._sim = SimBroker(portfolio=portfolio)
        self._on_fill = None
        self._on_status = None
        self._connected = False

    def connect(self) -> bool:
        self._connected = True
        logger.info("SimBrokerAdapter 已连接")
        return True

    def disconnect(self) -> None:
        self._connected = False
        logger.info("SimBrokerAdapter 已断开")

    def submit_order(self, order: Order) -> str:
        if not self._connected:
            raise RuntimeError("SimBrokerAdapter 未连接")
        self._sim.submit_order(order)
        return order.order_id

    def cancel_order(self, order_id: str) -> bool:
        success = self._sim.cancel_order(order_id)
        if success and self._on_status:
            self._on_status(order_id, OrderStatus.CANCELLED, "user_cancel")
        return success

    def query_position(self, symbol: str) -> Optional[dict]:
        pos = self.portfolio.positions.get(symbol)
        if pos is None:
            return None
        return {
            "symbol": symbol,
            "quantity": pos.quantity,
            "avg_cost": pos.avg_cost,
            "last_price": pos.last_price,
            "market_value": pos.market_value,
            "unrealized_pnl": pos.unrealized_pnl,
        }

    def on_bar(self, bar: Bar) -> list[Fill]:
        """
        每根 Bar 推给底层撮合引擎；触发回调通知 OrderManager。
        回测使用方需要在主循环里调用此方法。
        """
        fills = self._sim.on_bar(bar)
        if self._on_fill:
            for fill in fills:
                try:
                    self._on_fill(fill)
                except Exception as e:
                    logger.exception(f"on_fill 回调异常: {e}")
        return fills

    def cancel_all(self) -> None:
        for order in list(self._sim.pending_orders):
            self.cancel_order(order.order_id)
