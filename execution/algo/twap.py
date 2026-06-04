"""
TWAP 执行算法 - 时间加权平均
============================================================
把一个大单拆成 N 等份，按指定时间间隔逐笔下单。
适合：换仓时降低冲击成本、避免单笔订单暴露策略意图。

用法：
    executor = TWAPExecutor(slices=10, interval_sec=60)
    child_orders = executor.split(big_order)
    for child in child_orders:
        broker.submit_order(child)
"""
from __future__ import annotations

import copy
import math
from typing import Iterator

from core.models import Order, OrderType


class TWAPExecutor:
    """
    把母单拆成等量子单。
    实盘时配合定时器/调度器实现按时间下发；回测中可一次性下发。
    """

    def __init__(
        self,
        slices: int = 10,
        min_lot: int = 100,        # 最小手数（A股 = 100）
    ):
        self.slices = max(1, slices)
        self.min_lot = min_lot

    def split(self, parent_order: Order) -> list[Order]:
        """
        拆单。返回子订单列表。
        - 数量按 min_lot 对齐
        - 最后一笔吸收余数，确保总量精确等于母单
        """
        total = parent_order.quantity
        if total <= self.min_lot:
            return [parent_order]

        per_slice = total / self.slices
        # 对齐到 min_lot
        per_slice_lot = max(self.min_lot, int(per_slice / self.min_lot) * self.min_lot)

        children: list[Order] = []
        cumulative = 0.0
        for i in range(self.slices):
            if i == self.slices - 1:
                qty = total - cumulative
            else:
                qty = per_slice_lot
            if qty < self.min_lot:
                continue
            child = copy.copy(parent_order)
            child.order_id = f"{parent_order.order_id}-c{i:02d}"
            child.quantity = qty
            child.note = f"twap_slice_{i+1}/{self.slices}"
            children.append(child)
            cumulative += qty

        return children
