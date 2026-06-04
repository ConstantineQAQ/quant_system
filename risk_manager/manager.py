"""
RiskManager - 风险检查的统一入口

工作流：
  1. 策略产生订单
  2. RiskManager.check_order() 串联所有规则
  3. 根据结果：通过/拒单/缩量/熔断
"""
from __future__ import annotations

import copy
from datetime import date
from typing import Optional

from loguru import logger

from core.models import Order, Portfolio
from risk_manager.rules import (
    RiskRule,
    RiskAction,
    RiskCheckResult,
    DailyLossRule,
)


class RiskManager:
    """
    串联多条风险规则。
    每根 Bar 收盘后调用 on_bar_close() 更新内部状态；
    下单前调用 check_order() 做 pre-trade 检查。
    """

    def __init__(self, rules: Optional[list[RiskRule]] = None):
        self.rules: list[RiskRule] = rules or []
        self._halted: bool = False
        self._halt_reason: str = ""
        self._reject_count: int = 0
        self._shrink_count: int = 0
        self._halt_count: int = 0

    def add_rule(self, rule: RiskRule) -> None:
        self.rules.append(rule)

    @property
    def is_halted(self) -> bool:
        return self._halted

    def reset_halt(self) -> None:
        """手动解除熔断（如新交易日开始时）"""
        self._halted = False
        self._halt_reason = ""

    def on_day_open(self, today: date, portfolio: Portfolio) -> None:
        """每日开盘时调用：重置日内状态"""
        for rule in self.rules:
            if isinstance(rule, DailyLossRule):
                rule.reset_daily(today, portfolio.nav)
        # 新交易日解除熔断（也可改为手动）
        self.reset_halt()

    def check_order(
        self,
        order: Order,
        portfolio: Portfolio,
        prices: dict[str, float],
    ) -> tuple[Optional[Order], list[RiskCheckResult]]:
        """
        Pre-trade 风险检查。
        返回 (检查后的订单或 None, 各规则的结果列表)。
        - 若 HALT/REJECT，返回 None
        - 若 SHRINK，返回缩量后的订单副本（不改原对象）
        - 全部 PASS，返回原订单
        """
        results: list[RiskCheckResult] = []

        if self._halted:
            results.append(RiskCheckResult(
                RiskAction.REJECT, "GlobalHalt",
                f"已熔断: {self._halt_reason}"
            ))
            return None, results

        current_order: Optional[Order] = order

        for rule in self.rules:
            if current_order is None:
                break
            try:
                result = rule.check(current_order, portfolio, prices)
            except Exception as e:
                logger.exception(f"规则 {rule.name} 异常: {e}")
                result = RiskCheckResult(
                    RiskAction.REJECT, rule.name,
                    f"规则异常: {e}"
                )
            results.append(result)

            if result.action == RiskAction.HALT:
                self._halted = True
                self._halt_reason = f"{result.rule_name}: {result.reason}"
                self._halt_count += 1
                logger.error(f"风险熔断 触发: {self._halt_reason}")
                return None, results
            elif result.action == RiskAction.REJECT:
                self._reject_count += 1
                logger.warning(f"订单拒绝 [{rule.name}] {order.symbol}: {result.reason}")
                return None, results
            elif result.action == RiskAction.SHRINK:
                self._shrink_count += 1
                # 缩量：复制订单避免影响调用方
                new_order = copy.copy(current_order)
                new_qty = int(current_order.quantity * result.shrink_ratio / 100) * 100
                if new_qty <= 0:
                    return None, results
                new_order.quantity = float(new_qty)
                new_order.note = f"shrunk_by_{rule.name}"
                logger.info(
                    f"订单缩量 [{rule.name}] {order.symbol}: "
                    f"{order.quantity} -> {new_qty} ({result.reason})"
                )
                current_order = new_order

        return current_order, results

    def check_orders(
        self,
        orders: list[Order],
        portfolio: Portfolio,
        prices: dict[str, float],
    ) -> list[Order]:
        """批量检查：返回经过风控后的订单列表"""
        approved: list[Order] = []
        for order in orders:
            checked, _ = self.check_order(order, portfolio, prices)
            if checked is not None:
                approved.append(checked)
        return approved

    def stats(self) -> dict:
        return {
            "halted": self._halted,
            "halt_reason": self._halt_reason,
            "reject_count": self._reject_count,
            "shrink_count": self._shrink_count,
            "halt_count": self._halt_count,
        }
