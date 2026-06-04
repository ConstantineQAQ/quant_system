"""
Phase 2 集成 Demo
======================================================
端到端串通：
  1. 数据 → 因子计算（FactorEngine）
  2. 因子缓存（FeatureStore）
  3. 训练 LGBMRanker 模型（可选，需 lightgbm）
  4. 风控（RiskManager）
  5. 执行（OrderManager + SimBrokerAdapter）
  6. 记账（AccountingBook）
  7. 监控（metrics + alerts）

使用：
    cd quant_system
    python phase2_demo.py
"""
from __future__ import annotations

import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import numpy as np
import pandas as pd
from loguru import logger

from core.config import settings
from core.models import Order, OrderSide, OrderType, Portfolio
from backtest import BacktestEngine
from backtest.performance import PerformanceAnalyzer
from execution import OrderManager, SimBrokerAdapter
from monitoring import setup_logger, metrics, AlertManager, AlertLevel, ConsoleChannel, FileChannel
from portfolio.accounting import AccountingBook
from portfolio.attribution import PnLAttribution
from research import FactorEngine, FeatureStore
from research.factor_engine import default_factor_set
from risk_manager import RiskManager, PositionLimitRule, DrawdownRule, DailyLossRule, OrderSizeRule
from strategy.base import BaseStrategy


# ============================================================
# 1. 合成数据（不依赖 akshare，方便快速验证）
# ============================================================

def make_synthetic_data(
    n_symbols: int = 20,
    n_days: int = 500,
    seed: int = 42,
) -> pd.DataFrame:
    """生成多标的合成日K数据"""
    np.random.seed(seed)
    symbols = [f"S{i:03d}" for i in range(n_symbols)]
    dates = pd.bdate_range(start="2022-01-04", periods=n_days)

    rows = []
    for sym in symbols:
        price = float(np.random.uniform(20, 150))
        drift = float(np.random.uniform(-0.0002, 0.0008))
        vol = float(np.random.uniform(0.015, 0.030))
        for dt in dates:
            ret = np.random.normal(drift, vol)
            price = max(price * (1 + ret), 1.0)
            o = price * np.random.uniform(0.99, 1.01)
            h = max(o, price) * np.random.uniform(1.00, 1.02)
            l = min(o, price) * np.random.uniform(0.98, 1.00)
            v = float(np.random.randint(100_000, 1_000_000))
            rows.append({
                "datetime": dt, "symbol": sym,
                "open": round(o, 2), "high": round(h, 2),
                "low": round(l, 2), "close": round(price, 2),
                "volume": v, "amount": round(price * v, 2),
            })
    return pd.DataFrame(rows)


# ============================================================
# 2. 基于因子打分的策略
# ============================================================

class FactorRankStrategy(BaseStrategy):
    """
    简单实现：
    每隔 rebal_freq 天，根据预计算好的因子综合得分选 top_k 等权持有。
    （这里因子综合得分用等权平均，实际可以用 LGBMRanker 预测）
    """

    def __init__(
        self,
        factor_scores: pd.DataFrame,    # datetime, symbol, score
        rebal_freq: int = 20,
        top_k: int = 5,
        max_weight: float = 0.20,
    ):
        self.scores = factor_scores.copy()
        self.scores["datetime"] = pd.to_datetime(self.scores["datetime"])
        self.scores = self.scores.sort_values(["datetime", "score"], ascending=[True, False])
        self.rebal_freq = rebal_freq
        self.top_k = top_k
        self.max_weight = max_weight
        self._bar_count = 0

    def on_bars(self, bars, portfolio, broker) -> list[Order]:
        self._bar_count += 1
        if self._bar_count % self.rebal_freq != 0:
            return []

        # 取当前日期
        dt = next(iter(bars.values())).datetime
        cross_section = self.scores[self.scores["datetime"] == pd.Timestamp(dt)]
        if cross_section.empty:
            return []

        # 选 top_k
        target_syms = set(cross_section.nlargest(self.top_k, "score")["symbol"])
        weight = min(1.0 / max(len(target_syms), 1), self.max_weight)
        nav = portfolio.nav

        orders: list[Order] = []
        # 平仓：不在 target_syms 中的
        for sym, pos in list(portfolio.positions.items()):
            if sym not in target_syms and pos.quantity > 0:
                orders.append(Order(
                    symbol=sym, side=OrderSide.SELL,
                    quantity=pos.quantity, order_type=OrderType.MARKET,
                    strategy_id="factor_rank", note="rebal_exit",
                ))

        # 调仓买入
        for sym in target_syms:
            if sym not in bars:
                continue
            price = bars[sym].close
            target_qty = int(nav * weight / price / 100) * 100
            cur_qty = portfolio.positions[sym].quantity if sym in portfolio.positions else 0
            diff = target_qty - cur_qty
            if diff > 0:
                orders.append(Order(
                    symbol=sym, side=OrderSide.BUY,
                    quantity=diff, order_type=OrderType.MARKET,
                    strategy_id="factor_rank", note="rebal_buy",
                ))
            elif diff < 0:
                orders.append(Order(
                    symbol=sym, side=OrderSide.SELL,
                    quantity=abs(diff), order_type=OrderType.MARKET,
                    strategy_id="factor_rank", note="rebal_trim",
                ))

        return orders


# ============================================================
# 3. 主流程
# ============================================================

def main():
    setup_logger(log_dir=settings.log_dir, console_level="INFO")
    logger.info("=" * 60)
    logger.info("  Phase 2 集成 Demo")
    logger.info("=" * 60)

    # ---- Step 1: 准备数据 ----
    logger.info("\n[1/6] 生成合成数据...")
    data = make_synthetic_data(n_symbols=20, n_days=500)
    logger.info(f"  数据: {len(data)} 条, {data['symbol'].nunique()} 只标的, "
                f"日期 {data['datetime'].min().date()} ~ {data['datetime'].max().date()}")

    # ---- Step 2: 因子计算 ----
    logger.info("\n[2/6] 计算因子...")
    engine = FactorEngine()
    engine.register_many(default_factor_set())
    factors_long = engine.compute(data, standardize=True)
    logger.info(f"  因子: {factors_long['factor_name'].nunique()} 个, "
                f"{len(factors_long)} 个观测")

    # ---- Step 3: 因子缓存 ----
    logger.info("\n[3/6] 写入 FeatureStore...")
    fs_path = settings.data_dir / "features.duckdb"
    with FeatureStore(fs_path) as fs:
        fs.write_factors(factors_long, version="phase2_demo")
        logger.info(f"  已缓存到 {fs_path}")

        # 计算综合得分（等权平均 - 简化版，实际可用 LGBMRanker.predict）
        scores = factors_long.groupby(["datetime", "symbol"])["value"].mean().reset_index()
        scores = scores.rename(columns={"value": "score"})

    # ---- Step 4: 风控配置 ----
    logger.info("\n[4/6] 配置风控规则...")
    risk = RiskManager(rules=[
        OrderSizeRule(max_notional=300_000),
        PositionLimitRule(max_weight=0.25),
        DailyLossRule(max_loss=0.03),
        DrawdownRule(warning_level=0.05, shrink_level=0.10, halt_level=0.20),
    ])
    logger.info(f"  已加载 {len(risk.rules)} 条风控规则")

    # ---- Step 5: 监控配置 ----
    alerts = AlertManager(default_cooldown_sec=30)
    alerts.add_channel_for_levels(
        [AlertLevel.WARNING, AlertLevel.ERROR, AlertLevel.CRITICAL],
        ConsoleChannel(),
    )
    alerts.add_channel_for_levels(
        list(AlertLevel),
        FileChannel(settings.log_dir / "alerts.jsonl"),
    )

    # ---- Step 6: 运行回测 ----
    logger.info("\n[5/6] 运行回测（带风控）...")
    portfolio = Portfolio(initial_cash=1_000_000.0, cash=1_000_000.0)
    book = AccountingBook(initial_cash=1_000_000.0)
    om = OrderManager()
    sim_adapter = SimBrokerAdapter(portfolio=portfolio)
    sim_adapter.connect()

    # 注册：成交时同步到记账簿和 metrics
    def on_fill_callback(fill, order):
        book.record_fill(fill, strategy_id=order.strategy_id)
        metrics.counter("fills_total").inc()
        metrics.histogram("fill_size").observe(fill.gross_value)

    sim_adapter.set_callbacks(on_fill=lambda f: om.on_broker_fill(f))
    om.on_fill(on_fill_callback)

    strategy = FactorRankStrategy(scores, rebal_freq=20, top_k=5, max_weight=0.20)
    strategy.on_start(portfolio)

    # 主循环
    dates = sorted(data["datetime"].unique())
    metrics.gauge("backtest_progress").set(0)

    for idx, dt in enumerate(dates):
        day_bars = data[data["datetime"] == dt]

        # 撮合
        bars_today = {}
        for _, row in day_bars.iterrows():
            from core.models import Bar
            bar = Bar(
                symbol=row["symbol"],
                datetime=pd.Timestamp(row["datetime"]).to_pydatetime(),
                open=float(row["open"]), high=float(row["high"]),
                low=float(row["low"]), close=float(row["close"]),
                volume=float(row["volume"]), amount=float(row["amount"]),
            )
            bars_today[row["symbol"]] = bar
            sim_adapter.on_bar(bar)

        # 风控：开盘重置
        risk.on_day_open(pd.Timestamp(dt).date(), portfolio)

        # 策略生成订单
        raw_orders = strategy.on_bars(bars_today, portfolio, sim_adapter)

        # 风控过滤
        prices = {s: b.close for s, b in bars_today.items()}
        approved = risk.check_orders(raw_orders, portfolio, prices)

        # 提交订单
        for order in approved:
            om.register(order)
            sim_adapter.submit_order(order)

        if len(raw_orders) > len(approved):
            blocked = len(raw_orders) - len(approved)
            metrics.counter("orders_blocked").inc(blocked)
            alerts.send(
                AlertLevel.WARNING, "订单被风控拦截",
                f"{dt}: {blocked} 个订单被风控拦截",
                dedup_key=f"risk_block_{dt}",
            )

        # 收盘 MTM + 快照
        close_prices = {s: b.close for s, b in bars_today.items()}
        portfolio.mark_to_market(close_prices)
        book.take_snapshot(pd.Timestamp(dt).to_pydatetime(), portfolio)
        portfolio.snapshot(pd.Timestamp(dt).to_pydatetime())

        metrics.gauge("portfolio_nav").set(portfolio.nav)
        metrics.gauge("backtest_progress").set((idx + 1) / len(dates) * 100)

    sim_adapter.disconnect()

    # ---- Step 7: 报告 ----
    logger.info("\n[6/6] 生成报告...\n")

    # 绩效
    equity = pd.Series(
        [s.nav for s in book.snapshots],
        index=pd.to_datetime([s.datetime for s in book.snapshots]),
        name="nav",
    )
    perf = PerformanceAnalyzer(equity).compute()
    perf["total_trades"] = len(book.trades)

    print("=" * 60)
    print("  绩效指标")
    print("=" * 60)
    for k, v in perf.items():
        if isinstance(v, float):
            print(f"  {k:25s}  {v:.4f}")
        else:
            print(f"  {k:25s}  {v}")

    # 风控统计
    print("\n" + "=" * 60)
    print("  风控统计")
    print("=" * 60)
    for k, v in risk.stats().items():
        print(f"  {k:25s}  {v}")

    # 归因
    attr = PnLAttribution(book)
    by_sym = attr.by_symbol()
    if not by_sym.empty:
        print("\n" + "=" * 60)
        print("  Top 5 盈利标的")
        print("=" * 60)
        print(by_sym.head(5)[["symbol", "n_trades", "realized_pnl", "unrealized_pnl", "total_pnl"]].to_string(index=False))

    # 监控指标
    print("\n" + "=" * 60)
    print("  Monitoring Metrics 快照")
    print("=" * 60)
    snap = metrics.snapshot()
    for cat, items in snap.items():
        if items:
            print(f"\n  [{cat}]")
            for k, v in items.items():
                print(f"    {k} = {v}")

    print("\n" + "=" * 60)
    print(f"  ✓ Phase 2 集成 Demo 完成")
    print(f"  日志: {settings.log_dir}/app.log")
    print(f"  报警: {settings.log_dir}/alerts.jsonl")
    print(f"  因子缓存: {settings.data_dir}/features.duckdb")
    print("=" * 60)


if __name__ == "__main__":
    main()
