"""
风险规则定义 - 每个规则独立实现，便于增删改

设计原则：
- 每个规则只关心一件事
- 规则返回 (是否通过, 处理动作, 说明)
- RiskManager 串联所有规则
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from enum import Enum
from typing import Optional

from core.models import Order, OrderSide, Portfolio


class RiskAction(str, Enum):
    """风险检查结果的处置动作"""
    PASS = "pass"               # 通过
    REJECT = "reject"           # 拒单
    SHRINK = "shrink"           # 缩量（按比例缩小订单）
    HALT = "halt"               # 熔断（停止所有交易）


@dataclass
class RiskCheckResult:
    """风险检查结果"""
    action: RiskAction
    rule_name: str
    reason: str = ""
    shrink_ratio: float = 1.0   # SHRINK 时的缩量比例（0~1）

    @property
    def is_pass(self) -> bool:
        return self.action == RiskAction.PASS

    @property
    def is_reject(self) -> bool:
        return self.action == RiskAction.REJECT

    @property
    def is_halt(self) -> bool:
        return self.action == RiskAction.HALT


class RiskRule(ABC):
    """风险规则基类"""

    name: str = "BaseRule"

    @abstractmethod
    def check(
        self,
        order: Optional[Order],
        portfolio: Portfolio,
        prices: dict[str, float],
    ) -> RiskCheckResult:
        """
        order: 待检查的订单（如果是 portfolio 级检查可能为 None）
        portfolio: 当前组合状态
        prices: {symbol: last_price} 最新价
        """
        ...


# ============================================================
# 仓位类规则
# ============================================================

class PositionLimitRule(RiskRule):
    """
    单标的仓位上限：买入后该标的市值占总NAV不得超过 max_weight
    """
    name = "PositionLimit"

    def __init__(self, max_weight: float = 0.10):
        self.max_weight = max_weight

    def check(self, order, portfolio, prices):
        if order is None or order.side != OrderSide.BUY:
            return RiskCheckResult(RiskAction.PASS, self.name)

        price = prices.get(order.symbol)
        if price is None or price <= 0:
            return RiskCheckResult(
                RiskAction.REJECT, self.name,
                f"无 {order.symbol} 最新价，无法校验仓位"
            )

        # 假设成交后的仓位市值
        cur_pos = portfolio.positions.get(order.symbol)
        cur_qty = cur_pos.quantity if cur_pos else 0
        new_qty = cur_qty + order.quantity
        new_value = new_qty * price
        weight = new_value / portfolio.nav if portfolio.nav > 0 else 0.0

        if weight <= self.max_weight:
            return RiskCheckResult(RiskAction.PASS, self.name)

        # 超限：尝试缩量到刚好不超
        max_value = self.max_weight * portfolio.nav
        max_qty = max_value / price - cur_qty
        if max_qty <= 0:
            return RiskCheckResult(
                RiskAction.REJECT, self.name,
                f"{order.symbol} 已达仓位上限 {self.max_weight:.0%}"
            )

        shrink_ratio = max_qty / order.quantity
        # A股 100 股取整
        new_order_qty = int(max_qty / 100) * 100
        if new_order_qty <= 0:
            return RiskCheckResult(
                RiskAction.REJECT, self.name,
                f"{order.symbol} 缩量后不足一手"
            )

        return RiskCheckResult(
            RiskAction.SHRINK, self.name,
            f"{order.symbol} 仓位将超 {self.max_weight:.0%}，缩量至 {new_order_qty}",
            shrink_ratio=new_order_qty / order.quantity,
        )


class OrderSizeRule(RiskRule):
    """单笔订单金额上限（防呆，避免误操作）"""
    name = "OrderSize"

    def __init__(self, max_notional: float = 500_000.0):
        self.max_notional = max_notional

    def check(self, order, portfolio, prices):
        if order is None:
            return RiskCheckResult(RiskAction.PASS, self.name)

        price = prices.get(order.symbol, order.price or 0.0)
        notional = order.quantity * price
        if notional <= self.max_notional:
            return RiskCheckResult(RiskAction.PASS, self.name)

        return RiskCheckResult(
            RiskAction.REJECT, self.name,
            f"单笔订单 {notional:,.0f} 超过上限 {self.max_notional:,.0f}"
        )


class SectorConcentrationRule(RiskRule):
    """
    行业集中度限制：单行业持仓占比不超过 max_weight
    需要外部传入 symbol -> sector 映射
    """
    name = "SectorConcentration"

    def __init__(
        self,
        sector_map: dict[str, str],
        max_weight: float = 0.30,
    ):
        self.sector_map = sector_map
        self.max_weight = max_weight

    def check(self, order, portfolio, prices):
        if order is None or order.side != OrderSide.BUY:
            return RiskCheckResult(RiskAction.PASS, self.name)

        sector = self.sector_map.get(order.symbol, "UNKNOWN")
        if sector == "UNKNOWN":
            return RiskCheckResult(RiskAction.PASS, self.name)

        # 计算该行业当前总市值
        sector_value = 0.0
        for sym, pos in portfolio.positions.items():
            if self.sector_map.get(sym) == sector:
                sector_value += pos.market_value

        price = prices.get(order.symbol, 0.0)
        sector_value += order.quantity * price

        weight = sector_value / portfolio.nav if portfolio.nav > 0 else 0.0
        if weight <= self.max_weight:
            return RiskCheckResult(RiskAction.PASS, self.name)

        return RiskCheckResult(
            RiskAction.REJECT, self.name,
            f"行业 {sector} 占比将达 {weight:.1%}，超 {self.max_weight:.0%}"
        )


# ============================================================
# 损失类规则
# ============================================================

class DrawdownRule(RiskRule):
    """
    最大回撤保护：
    - 回撤 >= warning_level: 仅记录警告
    - 回撤 >= shrink_level: 所有买单缩量 50%
    - 回撤 >= halt_level: 熔断，停止所有交易
    """
    name = "Drawdown"

    def __init__(
        self,
        warning_level: float = 0.05,
        shrink_level: float = 0.10,
        halt_level: float = 0.15,
    ):
        self.warning_level = warning_level
        self.shrink_level = shrink_level
        self.halt_level = halt_level
        self._peak_nav: float = 0.0

    def check(self, order, portfolio, prices):
        # 持续更新历史峰值
        if portfolio.nav > self._peak_nav:
            self._peak_nav = portfolio.nav

        if self._peak_nav <= 0:
            return RiskCheckResult(RiskAction.PASS, self.name)

        drawdown = (self._peak_nav - portfolio.nav) / self._peak_nav

        if drawdown >= self.halt_level:
            return RiskCheckResult(
                RiskAction.HALT, self.name,
                f"回撤 {drawdown:.2%} 达熔断线 {self.halt_level:.0%}，停止交易"
            )
        if drawdown >= self.shrink_level and order and order.side == OrderSide.BUY:
            return RiskCheckResult(
                RiskAction.SHRINK, self.name,
                f"回撤 {drawdown:.2%}，买单缩量 50%",
                shrink_ratio=0.5,
            )
        return RiskCheckResult(RiskAction.PASS, self.name)


class DailyLossRule(RiskRule):
    """
    日内最大亏损保护：当日亏损超过 max_loss 时熔断（停所有新订单）
    需要每个交易日开盘时调用 reset_daily()
    """
    name = "DailyLoss"

    def __init__(self, max_loss: float = 0.02):
        self.max_loss = max_loss
        self._day_start_nav: Optional[float] = None
        self._current_date: Optional[date] = None

    def reset_daily(self, today: date, current_nav: float) -> None:
        """每日开盘时调用"""
        self._current_date = today
        self._day_start_nav = current_nav

    def check(self, order, portfolio, prices):
        if self._day_start_nav is None or self._day_start_nav <= 0:
            return RiskCheckResult(RiskAction.PASS, self.name)

        loss = (self._day_start_nav - portfolio.nav) / self._day_start_nav
        if loss >= self.max_loss:
            return RiskCheckResult(
                RiskAction.HALT, self.name,
                f"日内亏损 {loss:.2%} 达限额 {self.max_loss:.0%}，停止交易"
            )
        return RiskCheckResult(RiskAction.PASS, self.name)
