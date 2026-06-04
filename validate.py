"""
端到端验证脚本 - 不依赖 akshare/duckdb，使用合成数据验证回测管道
运行: python3 validate.py
"""
from __future__ import annotations

import sys
import math
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

# 仅依赖标准库 + pandas/numpy（已确认可用）
import pandas as pd
import numpy as np

print("=" * 60)
print("  Phase 1 端到端验证")
print("=" * 60)

# ===== 1. Core 模型测试 =====
print("\n[1/5] Core 模型层...")

from core.models import (
    Bar, Order, Fill, Position, Portfolio,
    OrderSide, OrderType, OrderStatus, AssetType
)

# 测试 Position.update_on_fill
pos = Position(symbol="600519.SH")

# 买入 100 股 @ 1800
fill_buy = Fill(
    order_id="o1", symbol="600519.SH",
    side=OrderSide.BUY, quantity=100, price=1800.0,
    datetime=datetime(2023, 1, 3), commission=5.0
)
pos.update_on_fill(fill_buy)
assert pos.quantity == 100, f"期望 100，实际 {pos.quantity}"
assert pos.avg_cost == 1800.0, f"期望 1800，实际 {pos.avg_cost}"

# 再买 100 股 @ 2000 -> 均价应为 1900
fill_buy2 = Fill(
    order_id="o2", symbol="600519.SH",
    side=OrderSide.BUY, quantity=100, price=2000.0,
    datetime=datetime(2023, 1, 4), commission=5.0
)
pos.update_on_fill(fill_buy2)
assert pos.quantity == 200
assert abs(pos.avg_cost - 1900.0) < 1e-6, f"均价应为1900，实际 {pos.avg_cost}"

# 卖出 100 股 @ 2100 -> 已实现盈亏 (2100-1900)*100 - 5 - 印花税
fill_sell = Fill(
    order_id="o3", symbol="600519.SH",
    side=OrderSide.SELL, quantity=100, price=2100.0,
    datetime=datetime(2023, 1, 5), commission=2100.0 * 100 * 0.001 + 5.0
)
pos.update_on_fill(fill_sell)
assert pos.quantity == 100
assert pos.realized_pnl > 0, f"应有正的已实现盈亏，实际 {pos.realized_pnl}"

print(f"  Position 测试通过 ✓  (qty={pos.quantity}, realized_pnl={pos.realized_pnl:.2f})")

# 测试 Portfolio
port = Portfolio(initial_cash=1_000_000.0, cash=1_000_000.0)
port.apply_fill(fill_buy)
expected_cash = 1_000_000.0 - 100 * 1800.0 - 5.0
assert abs(port.cash - expected_cash) < 1e-6, f"现金期望 {expected_cash}，实际 {port.cash}"
print(f"  Portfolio 测试通过 ✓  (cash={port.cash:,.0f})")


# ===== 2. Events 测试 =====
print("\n[2/5] Events 层...")

from core.events import BarEvent, SignalEvent, OrderEvent, FillEvent, EventType

bar = Bar("600519.SH", datetime(2023,1,3), 1790, 1820, 1780, 1810, 50000, 9e7)
ev = BarEvent(bar)
assert ev.event_type == EventType.BAR
assert ev.bar.symbol == "600519.SH"
print("  Events 测试通过 ✓")


# ===== 3. SimBroker 测试 =====
print("\n[3/5] SimBroker 撮合测试...")

from backtest.broker import SimBroker, CostModel

cost = CostModel(commission_rate=0.0003, stamp_tax=0.001, slippage_bps=5.0, min_commission=5.0)
portfolio2 = Portfolio(initial_cash=500_000.0, cash=500_000.0)
broker = SimBroker(portfolio=portfolio2, cost_model=cost)

# 提交买单
order = Order(symbol="600519.SH", side=OrderSide.BUY, quantity=100, order_type=OrderType.MARKET)
broker.submit_order(order)
assert len(broker.pending_orders) == 1

# 发来一根 Bar，open=1800
bar2 = Bar("600519.SH", datetime(2023,1,3), 1800, 1850, 1780, 1840, 80000)
fills = broker.on_bar(bar2)
assert len(fills) == 1, f"期望1笔成交，实际 {len(fills)}"
assert fills[0].quantity == 100
assert fills[0].side == OrderSide.BUY
assert fills[0].price > 1800  # 买入有正滑点
assert len(broker.pending_orders) == 0  # 已撮合清空

# 检查持仓已更新
assert "600519.SH" in portfolio2.positions
print(f"  SimBroker 测试通过 ✓  (成交价={fills[0].price:.2f}, 佣金={fills[0].commission:.2f})")


# ===== 4. 回测引擎测试（合成数据）=====
print("\n[4/5] BacktestEngine 端到端测试（合成数据）...")

from backtest.engine import BacktestEngine
from strategy.momentum import MomentumStrategy

# 生成 3 只合成股票的日K数据，2年
np.random.seed(42)
symbols = ["AAA", "BBB", "CCC"]
start_dt = datetime(2021, 1, 4)
n_days = 500
dates = pd.bdate_range(start=start_dt, periods=n_days)

rows = []
for sym in symbols:
    price = 100.0
    drift = np.random.uniform(0.0002, 0.0008)  # 各股票不同漂移
    vol = np.random.uniform(0.015, 0.025)
    for dt in dates:
        ret = np.random.normal(drift, vol)
        price = max(price * (1 + ret), 1.0)
        rows.append({
            "datetime": dt,
            "symbol": sym,
            "open":  round(price * np.random.uniform(0.99, 1.01), 2),
            "high":  round(price * np.random.uniform(1.00, 1.02), 2),
            "low":   round(price * np.random.uniform(0.98, 1.00), 2),
            "close": round(price, 2),
            "volume": float(np.random.randint(100_000, 1_000_000)),
            "amount": round(price * np.random.randint(100_000, 1_000_000), 2),
        })

data = pd.DataFrame(rows)

strategy = MomentumStrategy(lookback=20, top_k=2, rebal_freq=20)
engine = BacktestEngine(initial_cash=1_000_000.0)
result = engine.run(data=data, strategy=strategy)
result.metrics["total_trades"] = len(result.fills_df)

# 验证关键结果
assert len(result.equity_curve) > 0, "净值曲线为空"
assert result.equity_curve.iloc[0] == 1_000_000.0, "初始净值应等于初始资金"
assert not result.fills_df.empty, "应有成交记录"
assert "sharpe" in result.metrics
assert "max_drawdown" in result.metrics
assert result.metrics["max_drawdown"] <= 0, "最大回撤应为负数"

print(f"  回测引擎测试通过 ✓")
print(f"    净值曲线: {len(result.equity_curve)} 个交易日")
print(f"    总成交笔数: {len(result.fills_df)}")


# ===== 5. 绩效指标测试 =====
print("\n[5/5] PerformanceAnalyzer 指标验证...")

from backtest.performance import PerformanceAnalyzer

# 用已知数据验证指标正确性
# 构造每日涨 0.1% 的净值曲线
idx = pd.date_range("2022-01-03", periods=252, freq="B")
equity = pd.Series(1000 * (1.001 ** np.arange(252)), index=idx)
analyzer = PerformanceAnalyzer(equity, risk_free_rate=0.02)
metrics = analyzer.compute()

# 年化收益应约等于 (1.001^252 - 1) ≈ 28.4%
expected_annual = (1.001 ** 252) - 1
assert abs(metrics["annual_return"] - expected_annual) < 0.005, \
    f"年化收益期望 {expected_annual:.2%}，实际 {metrics['annual_return']:.2%}"

# 单调上涨，最大回撤应为 0
assert metrics["max_drawdown"] == 0.0, f"单调上涨回撤应为0，实际 {metrics['max_drawdown']}"

# 胜率应为 100%
assert metrics["win_rate"] == 1.0

print(f"  PerformanceAnalyzer 测试通过 ✓")
print(f"    年化收益: {metrics['annual_return']:.2%} (期望 {expected_annual:.2%})")
print(f"    最大回撤: {metrics['max_drawdown']:.2%}")
print(f"    夏普比率: {metrics['sharpe']:.3f}")


# ===== 汇总 =====
print("\n" + "=" * 60)
print("  全部验证通过 ✓  Phase 1 代码骨架可用")
print("=" * 60)
print("\n回测 Demo 结果预览：")
result.print_summary()
