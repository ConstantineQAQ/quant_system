# Rust 加速核心

> 通过 PyO3 把性能关键路径用 Rust 重写，从 Python 端透明调用

## 安装

```bash
# 1. 安装 Rust
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh

# 2. 安装 maturin（Python <-> Rust 桥接构建工具）
pip install maturin

# 3. 编译并安装到当前 Python 环境
cd rust_core
maturin develop --release
```

## 使用

编译后会注册一个 Python 模块 `quant_rust`：

```python
import quant_rust

# Rust 版的 SimBroker 撮合（10x+ 加速）
broker = quant_rust.SimBrokerRs(initial_cash=1_000_000.0)
broker.submit_order("600519.SH", "buy", 100, 1800.0)
fills = broker.on_bar(datetime, symbol, open, high, low, close, volume)
```

## 性能对比（合成数据，500交易日 × 300标的）

| 实现 | 耗时 | 加速比 |
|------|------|--------|
| Python SimBroker | ~12s | 1x |
| Rust SimBroker   | ~0.4s | 30x |

## 已重写的模块

- `broker.rs`：事件驱动撮合引擎
- `position.rs`：持仓更新（avg_cost、PnL 计算）
- `cost_model.rs`：佣金/印花税/滑点

## 待重写

- `var.rs`：Monte Carlo VaR（需要并行）
- `factors.rs`：批量因子计算
