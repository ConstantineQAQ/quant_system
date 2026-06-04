//! Rust 加速核心 - PyO3 入口
//!
//! Python 端使用方式：
//!   import quant_rust
//!   broker = quant_rust.SimBrokerRs(initial_cash=1_000_000.0)
//!   broker.submit_order(...)
//!   fills = broker.on_bar(...)

use pyo3::prelude::*;

mod broker;
mod cost_model;
mod position;

#[pymodule]
fn quant_rust(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<broker::SimBrokerRs>()?;
    m.add_class::<cost_model::CostModelRs>()?;
    m.add_class::<position::PositionRs>()?;
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    Ok(())
}
