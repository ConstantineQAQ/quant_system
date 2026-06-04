"""事件系统 - 回测和实盘统一的事件总线"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Optional

from .models import Bar, Fill, Order, OrderSide


class EventType(str, Enum):
    BAR = "bar"
    TICK = "tick"
    SIGNAL = "signal"
    ORDER = "order"
    FILL = "fill"
    TIMER = "timer"


@dataclass
class Event:
    """事件基类"""
    event_type: EventType
    datetime: datetime


@dataclass
class BarEvent(Event):
    """K线事件"""
    bar: Bar

    def __init__(self, bar: Bar):
        super().__init__(EventType.BAR, bar.datetime)
        self.bar = bar


@dataclass
class SignalEvent(Event):
    """策略信号事件 - 输出目标权重或目标仓位"""
    symbol: str
    target_weight: float          # 目标权重（占总资产的比例）
    strategy_id: str = ""
    confidence: float = 1.0       # 信号置信度
    reason: str = ""

    def __init__(
        self,
        dt: datetime,
        symbol: str,
        target_weight: float,
        strategy_id: str = "",
        confidence: float = 1.0,
        reason: str = "",
    ):
        super().__init__(EventType.SIGNAL, dt)
        self.symbol = symbol
        self.target_weight = target_weight
        self.strategy_id = strategy_id
        self.confidence = confidence
        self.reason = reason


@dataclass
class OrderEvent(Event):
    """订单事件"""
    order: Order

    def __init__(self, order: Order):
        super().__init__(EventType.ORDER, order.create_time)
        self.order = order


@dataclass
class FillEvent(Event):
    """成交事件"""
    fill: Fill

    def __init__(self, fill: Fill):
        super().__init__(EventType.FILL, fill.datetime)
        self.fill = fill
