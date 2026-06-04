"""策略基类"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from core.models import Bar, Order, Portfolio


class BaseStrategy(ABC):
    """
    所有策略继承此基类，实现 on_bars() 方法。

    on_bars 在每个时间步调用，返回需要提交的订单列表。
    注意：订单将在下一个 Bar 的 open 价成交（严格防止未来数据）。
    """

    def on_start(self, portfolio: Portfolio) -> None:
        """回测开始时调用，可做初始化"""
        pass

    @abstractmethod
    def on_bars(
        self,
        bars: dict[str, Bar],
        portfolio: Portfolio,
        broker,
    ) -> list[Order]:
        """
        每个时间步调用。
        bars: {symbol: Bar} 当日所有标的的 Bar
        portfolio: 当前组合状态（只读）
        broker: 可调用 broker.cancel_all() 等
        返回: 需要提交的 Order 列表
        """
        ...

    def on_end(self, portfolio: Portfolio) -> None:
        """回测结束时调用"""
        pass
