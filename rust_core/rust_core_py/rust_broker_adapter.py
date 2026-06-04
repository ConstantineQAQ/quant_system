"""
Python 端 Rust 加速适配器 - 提供和 Python SimBroker 一致的接口
让 BacktestEngine 可以无缝切换 Rust 版

使用：
    from rust_core_py.rust_broker_adapter import RustBrokerAdapter
    broker = RustBrokerAdapter(portfolio)
    fills = broker.on_bar(bar)
"""
from __future__ import annotations

from typing import Optional

from core.models import Bar, Fill, Order, OrderSide, OrderStatus, Portfolio

try:
    import quant_rust  # type: ignore
    _RUST_AVAILABLE = True
except ImportError:
    _RUST_AVAILABLE = False


class RustBrokerAdapter:
    """
    包装 Rust 版 SimBrokerRs，提供 Python SimBroker 的等价接口。
    当 quant_rust 模块不可用时抛错（让调用方降级到 Python 版）。
    """

    def __init__(self, portfolio: Portfolio):
        if not _RUST_AVAILABLE:
            raise ImportError(
                "quant_rust 未编译。请在 rust_core/ 目录运行 `maturin develop --release`"
            )
        self.portfolio = portfolio
        self._rs = quant_rust.SimBrokerRs(initial_cash=portfolio.cash)
        self._py_orders: dict[str, Order] = {}     # rust order_id -> Python Order

    def submit_order(self, order: Order) -> None:
        """提交订单"""
        rs_oid = self._rs.submit_order(
            symbol=order.symbol,
            side=order.side.value,
            quantity=order.quantity,
            limit_price=order.price,
        )
        order.order_id = rs_oid          # 用 Rust 端的 oid 覆盖
        order.status = OrderStatus.SUBMITTED
        self._py_orders[rs_oid] = order

    def on_bar(self, bar: Bar) -> list[Fill]:
        """撮合一根 Bar，返回 Python Fill 列表 + 同步 Portfolio"""
        rs_fills = self._rs.on_bar(
            symbol=bar.symbol,
            open=bar.open,
            _high=bar.high,
            _low=bar.low,
            close=bar.close,
            _volume=bar.volume,
        )

        py_fills: list[Fill] = []
        for rsf in rs_fills:
            side = OrderSide.BUY if rsf.is_buy else OrderSide.SELL
            fill = Fill(
                order_id=rsf.order_id,
                symbol=rsf.symbol,
                side=side,
                quantity=rsf.quantity,
                price=rsf.price,
                datetime=bar.datetime,
                commission=rsf.commission,
                slippage=rsf.slippage,
            )
            py_fills.append(fill)
            self.portfolio.apply_fill(fill)
            # 同步 Python 订单状态
            order = self._py_orders.get(rsf.order_id)
            if order is not None:
                order.filled_quantity += rsf.quantity
                order.avg_fill_price = rsf.price
                order.status = OrderStatus.FILLED if order.filled_quantity >= order.quantity - 1e-8 else OrderStatus.PARTIAL
                order.update_time = bar.datetime

        # 同步 MTM
        if bar.symbol in self.portfolio.positions:
            self.portfolio.positions[bar.symbol].last_price = bar.close

        return py_fills

    def cancel_order(self, order_id: str) -> bool:
        return self._rs.cancel_order(order_id)

    def cancel_all(self) -> None:
        for oid in list(self._py_orders.keys()):
            self._rs.cancel_order(oid)

    @property
    def pending_orders(self) -> list[Order]:
        return [o for o in self._py_orders.values() if o.is_active]


def is_rust_available() -> bool:
    return _RUST_AVAILABLE
