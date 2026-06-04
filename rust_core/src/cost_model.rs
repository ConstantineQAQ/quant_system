//! 成本模型 - 佣金、印花税、滑点计算

use pyo3::prelude::*;

#[pyclass]
#[derive(Clone)]
pub struct CostModelRs {
    #[pyo3(get, set)]
    pub commission_rate: f64,
    #[pyo3(get, set)]
    pub stamp_tax: f64,
    #[pyo3(get, set)]
    pub slippage_bps: f64,
    #[pyo3(get, set)]
    pub min_commission: f64,
}

#[pymethods]
impl CostModelRs {
    #[new]
    #[pyo3(signature = (commission_rate=0.0003, stamp_tax=0.001, slippage_bps=5.0, min_commission=5.0))]
    pub fn new(
        commission_rate: f64,
        stamp_tax: f64,
        slippage_bps: f64,
        min_commission: f64,
    ) -> Self {
        Self {
            commission_rate,
            stamp_tax,
            slippage_bps,
            min_commission,
        }
    }

    /// 加滑点（买入正向加，卖出反向减）
    pub fn apply_slippage(&self, price: f64, is_buy: bool) -> f64 {
        let slip = price * self.slippage_bps / 10_000.0;
        if is_buy {
            price + slip
        } else {
            price - slip
        }
    }

    /// 计算佣金（含印花税，卖出时收）
    pub fn calc_commission(&self, quantity: f64, price: f64, is_buy: bool) -> f64 {
        let gross = quantity * price;
        let mut commission = (gross * self.commission_rate).max(self.min_commission);
        if !is_buy {
            commission += gross * self.stamp_tax;
        }
        commission
    }
}

impl Default for CostModelRs {
    fn default() -> Self {
        Self::new(0.0003, 0.001, 5.0, 5.0)
    }
}
