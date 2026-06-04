//! Position - 持仓数据结构 + 增量更新

use pyo3::prelude::*;

#[pyclass]
#[derive(Clone, Debug)]
pub struct PositionRs {
    #[pyo3(get)]
    pub symbol: String,
    #[pyo3(get)]
    pub quantity: f64,         // 正多，负空
    #[pyo3(get)]
    pub avg_cost: f64,
    #[pyo3(get, set)]
    pub last_price: f64,
    #[pyo3(get)]
    pub realized_pnl: f64,
}

#[pymethods]
impl PositionRs {
    #[new]
    pub fn new(symbol: String) -> Self {
        Self {
            symbol,
            quantity: 0.0,
            avg_cost: 0.0,
            last_price: 0.0,
            realized_pnl: 0.0,
        }
    }

    #[getter]
    pub fn market_value(&self) -> f64 {
        self.quantity * self.last_price
    }

    #[getter]
    pub fn unrealized_pnl(&self) -> f64 {
        (self.last_price - self.avg_cost) * self.quantity
    }

    #[getter]
    pub fn is_empty(&self) -> bool {
        self.quantity.abs() < 1e-8
    }

    /// 根据成交更新持仓
    pub fn update_on_fill(
        &mut self,
        is_buy: bool,
        quantity: f64,
        price: f64,
        commission: f64,
    ) {
        let signed_qty = if is_buy { quantity } else { -quantity };
        let new_qty = self.quantity + signed_qty;

        if self.quantity == 0.0 || (self.quantity > 0.0) == (signed_qty > 0.0) {
            // 开仓 / 加仓：均价加权
            let total_cost = self.avg_cost * self.quantity + price * signed_qty;
            self.avg_cost = if new_qty != 0.0 { total_cost / new_qty } else { 0.0 };
        } else {
            // 平仓 / 反向：结算已实现盈亏
            let close_qty = signed_qty.abs().min(self.quantity.abs());
            let sign = if self.quantity > 0.0 { 1.0 } else { -1.0 };
            self.realized_pnl += (price - self.avg_cost) * close_qty * sign;
            if signed_qty.abs() > self.quantity.abs() {
                self.avg_cost = price;
            }
        }

        self.quantity = new_qty;
        self.realized_pnl -= commission;
    }
}
