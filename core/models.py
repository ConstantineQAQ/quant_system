"""核心数据模型 - 使用 dataclass + pydantic 兼顾性能和校验"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional


class AssetType(str, Enum):
    """资产类型"""
    STOCK = "stock"           # A股
    FUTURES = "futures"       # 期货
    OPTION = "option"         # 期权
    ETF = "etf"               # ETF
    BOND = "bond"             # 债券
    INDEX = "index"           # 指数


class OrderSide(str, Enum):
    """订单方向"""
    BUY = "buy"
    SELL = "sell"


class OrderType(str, Enum):
    """订单类型"""
    MARKET = "market"         # 市价单
    LIMIT = "limit"           # 限价单
    STOP = "stop"             # 止损单


class OrderStatus(str, Enum):
    """订单状态"""
    PENDING = "pending"       # 待提交
    SUBMITTED = "submitted"   # 已提交
    PARTIAL = "partial"       # 部分成交
    FILLED = "filled"         # 全部成交
    CANCELLED = "cancelled"   # 已撤单
    REJECTED = "rejected"     # 被拒绝


# ============== 行情数据 ==============

@dataclass
class Bar:
    """K线数据 (OHLCV)"""
    symbol: str
    datetime: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float             # 成交量（股数/手数）
    amount: float = 0.0       # 成交额（元）
    freq: str = "1d"          # 频率: 1d/1m/5m/1h
    adjust: str = "qfq"       # 复权: qfq(前复权)/hfq(后复权)/none

    @property
    def vwap(self) -> float:
        """成交均价"""
        return self.amount / self.volume if self.volume > 0 else self.close


@dataclass
class Tick:
    """逐笔/快照行情"""
    symbol: str
    datetime: datetime
    last_price: float
    bid_price: float
    ask_price: float
    bid_volume: float
    ask_volume: float
    volume: float = 0.0


# ============== 订单与成交 ==============

@dataclass
class Order:
    """订单"""
    symbol: str
    side: OrderSide
    quantity: float                         # 委托数量（正数）
    order_type: OrderType = OrderType.MARKET
    price: Optional[float] = None           # 限价单价格
    order_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    status: OrderStatus = OrderStatus.PENDING
    filled_quantity: float = 0.0
    avg_fill_price: float = 0.0
    create_time: datetime = field(default_factory=datetime.now)
    update_time: datetime = field(default_factory=datetime.now)
    strategy_id: str = ""
    note: str = ""

    @property
    def remaining(self) -> float:
        """剩余未成交数量"""
        return self.quantity - self.filled_quantity

    @property
    def is_active(self) -> bool:
        return self.status in (
            OrderStatus.PENDING,
            OrderStatus.SUBMITTED,
            OrderStatus.PARTIAL,
        )


@dataclass
class Fill:
    """成交记录"""
    order_id: str
    symbol: str
    side: OrderSide
    quantity: float
    price: float
    datetime: datetime
    commission: float = 0.0
    slippage: float = 0.0
    fill_id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])

    @property
    def gross_value(self) -> float:
        """成交金额（不含手续费）"""
        return self.quantity * self.price

    @property
    def net_value(self) -> float:
        """净成交金额（买入为负，卖出为正）"""
        sign = -1 if self.side == OrderSide.BUY else 1
        return sign * self.gross_value - self.commission


# ============== 持仓与组合 ==============

@dataclass
class Position:
    """持仓"""
    symbol: str
    quantity: float = 0.0                    # 持仓数量（多头正，空头负）
    avg_cost: float = 0.0                    # 平均成本价
    last_price: float = 0.0                  # 最新价
    realized_pnl: float = 0.0                # 已实现盈亏（累计）
    asset_type: AssetType = AssetType.STOCK

    @property
    def market_value(self) -> float:
        """市值"""
        return self.quantity * self.last_price

    @property
    def cost_value(self) -> float:
        """成本金额"""
        return self.quantity * self.avg_cost

    @property
    def unrealized_pnl(self) -> float:
        """未实现盈亏"""
        return (self.last_price - self.avg_cost) * self.quantity

    @property
    def total_pnl(self) -> float:
        return self.realized_pnl + self.unrealized_pnl

    def is_empty(self) -> bool:
        return abs(self.quantity) < 1e-8

    def update_on_fill(self, fill: Fill) -> None:
        """根据成交更新持仓"""
        signed_qty = fill.quantity if fill.side == OrderSide.BUY else -fill.quantity
        new_qty = self.quantity + signed_qty

        if self.quantity == 0 or (self.quantity > 0) == (signed_qty > 0):
            # 开仓或加仓：重算平均成本
            total_cost = self.avg_cost * self.quantity + fill.price * signed_qty
            self.avg_cost = total_cost / new_qty if new_qty != 0 else 0.0
        else:
            # 平仓或反向：结算已实现盈亏
            close_qty = min(abs(signed_qty), abs(self.quantity))
            sign = 1 if self.quantity > 0 else -1
            self.realized_pnl += (fill.price - self.avg_cost) * close_qty * sign
            if abs(signed_qty) > abs(self.quantity):
                # 反向开仓部分以成交价为新成本
                self.avg_cost = fill.price

        self.quantity = new_qty
        self.realized_pnl -= fill.commission


@dataclass
class Portfolio:
    """投资组合（账户状态）"""
    initial_cash: float
    cash: float
    positions: dict[str, Position] = field(default_factory=dict)
    history_nav: list[tuple[datetime, float]] = field(default_factory=list)

    @property
    def market_value(self) -> float:
        """持仓总市值"""
        return sum(p.market_value for p in self.positions.values())

    @property
    def nav(self) -> float:
        """净资产值"""
        return self.cash + self.market_value

    @property
    def total_pnl(self) -> float:
        return self.nav - self.initial_cash

    @property
    def total_return(self) -> float:
        return self.total_pnl / self.initial_cash if self.initial_cash > 0 else 0.0

    def get_position(self, symbol: str) -> Position:
        if symbol not in self.positions:
            self.positions[symbol] = Position(symbol=symbol)
        return self.positions[symbol]

    def apply_fill(self, fill: Fill) -> None:
        """应用成交：更新持仓和现金"""
        pos = self.get_position(fill.symbol)
        pos.update_on_fill(fill)
        self.cash += fill.net_value

        if pos.is_empty():
            del self.positions[fill.symbol]

    def mark_to_market(self, prices: dict[str, float]) -> None:
        """按最新价估值"""
        for symbol, pos in self.positions.items():
            if symbol in prices:
                pos.last_price = prices[symbol]

    def snapshot(self, dt: datetime) -> None:
        """记录当前 NAV 快照"""
        self.history_nav.append((dt, self.nav))
