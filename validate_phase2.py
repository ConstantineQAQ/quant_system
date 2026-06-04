"""
Phase 2 端到端验证脚本（不依赖 duckdb / akshare / lightgbm）

只验证：
  - core / risk_manager / portfolio / execution / monitoring 能 import
  - FactorEngine 计算因子
  - 策略+风控+成交+记账 整条链路
  - Phase 2 各个组件能协同工作
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import numpy as np
import pandas as pd

print("=" * 60)
print("  Phase 2 端到端验证")
print("=" * 60)

# ===== 1. 风控模块测试 =====
print("\n[1/6] Risk Manager...")
from risk_manager import RiskManager, PositionLimitRule, OrderSizeRule, DrawdownRule, DailyLossRule
from risk_manager.rules import RiskAction
from core.models import Order, OrderSide, OrderType, Portfolio

risk = RiskManager(rules=[
    OrderSizeRule(max_notional=200_000),
    PositionLimitRule(max_weight=0.20),
    DailyLossRule(max_loss=0.05),
])

portfolio = Portfolio(initial_cash=1_000_000.0, cash=1_000_000.0)

# 应该通过
ok_order = Order(symbol="600519.SH", side=OrderSide.BUY, quantity=100, order_type=OrderType.MARKET)
checked, _ = risk.check_order(ok_order, portfolio, {"600519.SH": 1500.0})
assert checked is not None, "正常订单应通过"

# 超 OrderSize 上限的应拒
big_order = Order(symbol="600519.SH", side=OrderSide.BUY, quantity=200, order_type=OrderType.MARKET)
checked, results = risk.check_order(big_order, portfolio, {"600519.SH": 1500.0})
assert checked is None, "超大订单应被拒"
assert any(r.action == RiskAction.REJECT for r in results)
print(f"  Risk Manager 通过 ✓ (拒单数={risk.stats()['reject_count']})")


# ===== 2. Portfolio / Accounting =====
print("\n[2/6] Portfolio / Accounting...")
from portfolio.accounting import AccountingBook, TradeRecord
from core.models import Fill
from datetime import datetime

book = AccountingBook(initial_cash=1_000_000.0)
fill = Fill(
    order_id="o1", symbol="600519.SH", side=OrderSide.BUY,
    quantity=100, price=1800.0, datetime=datetime(2023, 1, 3), commission=54.0
)
portfolio.apply_fill(fill)
book.record_fill(fill, "test_strategy")
book.take_snapshot(datetime(2023, 1, 3), portfolio)

assert len(book.trades) == 1
assert len(book.snapshots) == 1
assert book.snapshots[0].nav < 1_000_000  # 现金减少
print(f"  Accounting Book 通过 ✓ (n_trades={len(book.trades)}, NAV={book.snapshots[0].nav:,.0f})")


# ===== 3. Execution =====
print("\n[3/6] Execution (OrderManager + SimBrokerAdapter)...")
from execution import OrderManager, SimBrokerAdapter

portfolio2 = Portfolio(initial_cash=500_000.0, cash=500_000.0)
om = OrderManager()
adapter = SimBrokerAdapter(portfolio=portfolio2)
adapter.connect()

fills_received = []
def on_fill(fill):
    fills_received.append(fill)
    om.on_broker_fill(fill)
adapter.set_callbacks(on_fill=on_fill)

order = Order(symbol="600519.SH", side=OrderSide.BUY, quantity=100, order_type=OrderType.MARKET)
om.register(order)
adapter.submit_order(order)

from core.models import Bar
bar = Bar("600519.SH", datetime(2023,1,3), 1800, 1850, 1780, 1840, 80000)
fills = adapter.on_bar(bar)
assert len(fills) == 1, f"应有1笔成交，实际 {len(fills)}"
assert len(fills_received) == 1, "回调应被触发"
assert order.status.value == "filled"
print(f"  Execution 通过 ✓ (订单状态={order.status.value}, 成交价={fills[0].price:.2f})")


# ===== 4. Monitoring =====
print("\n[4/6] Monitoring (Metrics + Alerts)...")
from monitoring import metrics, AlertManager, AlertLevel, ConsoleChannel

metrics.counter("test_counter").inc(5)
metrics.gauge("test_gauge").set(42.5)
metrics.histogram("test_hist").observe(100.0)
metrics.histogram("test_hist").observe(200.0)

snap = metrics.snapshot()
assert snap["counters"]["test_counter"] == 5
assert snap["gauges"]["test_gauge"] == 42.5
assert snap["histograms"]["test_hist"]["count"] == 2

alerts = AlertManager(default_cooldown_sec=0)
alerts.add_channel(AlertLevel.INFO, ConsoleChannel())
sent = alerts.send(AlertLevel.INFO, "测试报警", "这是一条测试消息")
assert sent is True
# 防抖测试
sent2 = alerts.send(AlertLevel.INFO, "测试报警", "这是一条测试消息", cooldown=10)
assert sent2 is False, "应被防抖抑制"
print(f"  Monitoring 通过 ✓ (counter=5, gauge=42.5, p50={snap['histograms']['test_hist']['p50']})")


# ===== 5. Research / FactorEngine =====
print("\n[5/6] Research FactorEngine...")
from research import FactorEngine
from research.factor_engine import default_factor_set, momentum, volatility

# 合成数据
np.random.seed(0)
symbols = ["A", "B", "C", "D"]
dates = pd.bdate_range("2023-01-01", periods=120)
rows = []
for sym in symbols:
    p = 100.0
    for dt in dates:
        p *= (1 + np.random.normal(0, 0.02))
        rows.append({
            "datetime": dt, "symbol": sym,
            "open": p, "high": p*1.01, "low": p*0.99,
            "close": p, "volume": 100000, "amount": p*100000,
        })
data = pd.DataFrame(rows)

engine = FactorEngine()
engine.register(momentum(20))
engine.register(volatility(20))
factors = engine.compute(data, standardize=True)

assert not factors.empty
assert factors["factor_name"].nunique() == 2
# Z-score 后均值应接近 0
for fname in factors["factor_name"].unique():
    sub = factors[factors["factor_name"] == fname]
    means = sub.groupby("datetime")["value"].mean().abs()
    # 截面均值应接近 0
    assert (means < 1e-6).all() or means.dropna().mean() < 1e-6
print(f"  FactorEngine 通过 ✓ ({factors['factor_name'].nunique()} 个因子, {len(factors)} 个观测)")


# ===== 6. 策略集成测试 =====
print("\n[6/6] 策略集成（FactorRank + Risk + Execution + Accounting）...")
from backtest import BacktestEngine

# 用 momentum 因子打分
mom_factors = factors[factors["factor_name"] == "momentum_20d"]
scores = mom_factors[["datetime", "symbol", "value"]].rename(columns={"value": "score"})

# 简单策略：每月选 top 2
import sys
sys.path.insert(0, str(Path(__file__).parent))

class TestStrategy:
    def __init__(self, scores_df):
        self.scores = scores_df.copy()
        self.scores["datetime"] = pd.to_datetime(self.scores["datetime"])
        self.bar_count = 0
    def on_start(self, portfolio):
        self.bar_count = 0
    def on_bars(self, bars, portfolio, broker):
        self.bar_count += 1
        if self.bar_count % 20 != 0:
            return []
        dt = next(iter(bars.values())).datetime
        cs = self.scores[self.scores["datetime"] == pd.Timestamp(dt)]
        if cs.empty:
            return []
        top = cs.nlargest(2, "score")["symbol"].tolist()
        orders = []
        # 平不在 top 的
        for sym, pos in list(portfolio.positions.items()):
            if sym not in top:
                orders.append(Order(symbol=sym, side=OrderSide.SELL, quantity=pos.quantity, order_type=OrderType.MARKET))
        # 买 top
        nav = portfolio.nav
        for sym in top:
            if sym not in bars:
                continue
            price = bars[sym].close
            target_qty = int(nav * 0.4 / price / 100) * 100
            cur_qty = portfolio.positions[sym].quantity if sym in portfolio.positions else 0
            diff = target_qty - cur_qty
            if diff > 0:
                orders.append(Order(symbol=sym, side=OrderSide.BUY, quantity=diff, order_type=OrderType.MARKET))
            elif diff < 0:
                orders.append(Order(symbol=sym, side=OrderSide.SELL, quantity=abs(diff), order_type=OrderType.MARKET))
        return orders
    def on_end(self, portfolio):
        pass

bt = BacktestEngine(initial_cash=1_000_000.0)
result = bt.run(data, TestStrategy(scores))
result.metrics["total_trades"] = len(result.fills_df)

assert len(result.equity_curve) > 0
assert "sharpe" in result.metrics
print(f"  策略集成通过 ✓")
print(f"    总收益: {result.metrics['total_return']:.2%}")
print(f"    夏普: {result.metrics['sharpe']:.3f}")
print(f"    最大回撤: {result.metrics['max_drawdown']:.2%}")
print(f"    交易笔数: {len(result.fills_df)}")


# ===== 总结 =====
print("\n" + "=" * 60)
print("  全部 6 个模块验证通过 ✓  Phase 2 整体可用")
print("=" * 60)
