//! SimBrokerRs - Rust 版模拟券商
//!
//! 性能关键点：
//!   - 使用 ahash 替代标准 HashMap，hash 速度更快
//!   - 持仓和挂单都用 String 作为 key，但 String 复制开销已优化
//!   - 主路径无堆分配（除了 fill 返回）

use ahash::AHashMap;
use pyo3::prelude::*;

use crate::cost_model::CostModelRs;
use crate::position::PositionRs;

#[pyclass]
#[derive(Clone, Debug)]
pub struct OrderRs {
    #[pyo3(get)]
    pub order_id: String,
    #[pyo3(get)]
    pub symbol: String,
    #[pyo3(get)]
    pub is_buy: bool,
    #[pyo3(get)]
    pub quantity: f64,
    /// 限价：Some 为限价单，None 为市价单
    #[pyo3(get)]
    pub limit_price: Option<f64>,
}

#[pyclass]
#[derive(Clone, Debug)]
pub struct FillRs {
    #[pyo3(get)]
    pub order_id: String,
    #[pyo3(get)]
    pub symbol: String,
    #[pyo3(get)]
    pub is_buy: bool,
    #[pyo3(get)]
    pub quantity: f64,
    #[pyo3(get)]
    pub price: f64,
    #[pyo3(get)]
    pub commission: f64,
    #[pyo3(get)]
    pub slippage: f64,
}

#[pyclass]
pub struct SimBrokerRs {
    #[pyo3(get, set)]
    pub cash: f64,
    #[pyo3(get)]
    pub initial_cash: f64,
    cost: CostModelRs,
    positions: AHashMap<String, PositionRs>,
    pending: Vec<OrderRs>,
    next_oid: u64,
    fills: Vec<FillRs>,
}

#[pymethods]
impl SimBrokerRs {
    #[new]
    #[pyo3(signature = (initial_cash, cost_model=None))]
    pub fn new(initial_cash: f64, cost_model: Option<CostModelRs>) -> Self {
        Self {
            cash: initial_cash,
            initial_cash,
            cost: cost_model.unwrap_or_default(),
            positions: AHashMap::new(),
            pending: Vec::new(),
            next_oid: 1,
            fills: Vec::new(),
        }
    }

    /// 提交订单，返回 order_id
    #[pyo3(signature = (symbol, side, quantity, limit_price=None))]
    pub fn submit_order(
        &mut self,
        symbol: String,
        side: &str,
        quantity: f64,
        limit_price: Option<f64>,
    ) -> String {
        let is_buy = side.eq_ignore_ascii_case("buy");
        let oid = format!("o{}", self.next_oid);
        self.next_oid += 1;
        self.pending.push(OrderRs {
            order_id: oid.clone(),
            symbol,
            is_buy,
            quantity,
            limit_price,
        });
        oid
    }

    /// 撤销订单
    pub fn cancel_order(&mut self, order_id: &str) -> bool {
        let before = self.pending.len();
        self.pending.retain(|o| o.order_id != order_id);
        before != self.pending.len()
    }

    /// 撮合一根 Bar：用 open 价撮合该 symbol 的所有挂单
    /// 同时用 close 价更新持仓 MTM
    /// 返回新生成的 fills（Python 端可消费）
    #[pyo3(signature = (symbol, open, _high, _low, close, _volume))]
    pub fn on_bar(
        &mut self,
        symbol: String,
        open: f64,
        _high: f64,
        _low: f64,
        close: f64,
        _volume: f64,
    ) -> Vec<FillRs> {
        let mut new_fills: Vec<FillRs> = Vec::new();

        // 撮合该 symbol 的挂单
        let (matched, remaining): (Vec<OrderRs>, Vec<OrderRs>) =
            std::mem::take(&mut self.pending)
                .into_iter()
                .partition(|o| o.symbol == symbol);
        self.pending = remaining;

        for order in matched {
            let exec_price = self.cost.apply_slippage(open, order.is_buy);

            // 限价单价格检查
            if let Some(limit) = order.limit_price {
                if order.is_buy && exec_price > limit {
                    self.pending.push(order);
                    continue;
                }
                if !order.is_buy && exec_price < limit {
                    self.pending.push(order);
                    continue;
                }
            }

            // 卖出时数量不超过持仓
            let mut qty = order.quantity;
            if !order.is_buy {
                let available = self.positions
                    .get(&order.symbol)
                    .map(|p| p.quantity)
                    .unwrap_or(0.0);
                if available <= 0.0 {
                    continue; // 拒单
                }
                qty = qty.min(available);
            }

            let commission = self.cost.calc_commission(qty, exec_price, order.is_buy);
            let slippage = (exec_price - open).abs() * qty;

            // 更新持仓
            let pos = self.positions
                .entry(order.symbol.clone())
                .or_insert_with(|| PositionRs::new(order.symbol.clone()));
            pos.update_on_fill(order.is_buy, qty, exec_price, commission);

            // 更新现金
            let sign = if order.is_buy { -1.0 } else { 1.0 };
            self.cash += sign * qty * exec_price - commission;

            // 清理空仓
            if pos.is_empty() {
                self.positions.remove(&order.symbol);
            }

            let fill = FillRs {
                order_id: order.order_id,
                symbol: order.symbol,
                is_buy: order.is_buy,
                quantity: qty,
                price: exec_price,
                commission,
                slippage,
            };
            self.fills.push(fill.clone());
            new_fills.push(fill);
        }

        // 更新该 symbol 的 last_price
        if let Some(pos) = self.positions.get_mut(&symbol) {
            pos.last_price = close;
        }

        new_fills
    }

    #[getter]
    pub fn nav(&self) -> f64 {
        let mv: f64 = self.positions.values().map(|p| p.market_value()).sum();
        self.cash + mv
    }

    #[getter]
    pub fn total_return(&self) -> f64 {
        if self.initial_cash > 0.0 {
            (self.nav() - self.initial_cash) / self.initial_cash
        } else {
            0.0
        }
    }

    #[getter]
    pub fn n_positions(&self) -> usize {
        self.positions.len()
    }

    #[getter]
    pub fn pending_count(&self) -> usize {
        self.pending.len()
    }

    pub fn get_position(&self, symbol: &str) -> Option<PositionRs> {
        self.positions.get(symbol).cloned()
    }

    pub fn all_fills(&self) -> Vec<FillRs> {
        self.fills.clone()
    }
}
