"""Broker adapter 基类 - 统一实盘/模拟接口"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Callable, Optional

from core.models import Fill, Order, OrderStatus


class BaseBrokerAdapter(ABC):
    """
    所有 broker（模拟/XTP/CTP）都实现此接口。
    回测和实盘的差别只在 adapter 层。
    """

    @abstractmethod
    def connect(self) -> bool:
        """建立连接，返回是否成功"""

    @abstractmethod
    def disconnect(self) -> None:
        ...

    @abstractmethod
    def submit_order(self, order: Order) -> str:
        """提交订单，返回 broker 端的订单 id"""

    @abstractmethod
    def cancel_order(self, order_id: str) -> bool:
        """撤单"""

    @abstractmethod
    def query_position(self, symbol: str) -> Optional[dict]:
        """查询单个标的持仓"""

    def set_callbacks(
        self,
        on_fill: Optional[Callable[[Fill], None]] = None,
        on_status: Optional[Callable[[str, OrderStatus, str], None]] = None,
    ) -> None:
        """注册回调（成交回报 / 订单状态变更）"""
        self._on_fill = on_fill
        self._on_status = on_status
