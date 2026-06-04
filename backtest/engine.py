"""回测引擎主体 - 事件驱动，按时间顺序回放 Bar"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

import pandas as pd
from loguru import logger

from core.models import Bar, Order, OrderSide, OrderType, Portfolio
from core.config import settings
from backtest.broker import SimBroker, CostModel
from backtest.performance import PerformanceAnalyzer


@dataclass
class BacktestResult:
    """回测结果容器"""
    equity_curve: pd.Series          # index=datetime, value=NAV
    fills_df: pd.DataFrame            # 成交记录
    metrics: dict                     # 绩效指标
    portfolio: Portfolio              # 最终组合状态

    def print_summary(self) -> None:
        m = self.metrics
        print("=" * 50)
        print(f"  年化收益率:    {m.get('annual_return', 0):.2%}")
        print(f"  夏普比率:      {m.get('sharpe', 0):.3f}")
        print(f"  最大回撤:      {m.get('max_drawdown', 0):.2%}")
        print(f"  卡玛比率:      {m.get('calmar', 0):.3f}")
        print(f"  胜率:          {m.get('win_rate', 0):.2%}")
        print(f"  总交易次数:    {m.get('total_trades', 0)}")
        print(f"  总收益率:      {m.get('total_return', 0):.2%}")
        print("=" * 50)


class BacktestEngine:
    """
    事件驱动回测引擎。

    使用方式：
        engine = BacktestEngine(initial_cash=1_000_000)
        result = engine.run(
            data=price_df,          # long格式，含 datetime/symbol/open/.../close/volume
            strategy=my_strategy,   # 实现 BaseStrategy 接口
        )
        result.print_summary()
    """

    def __init__(
        self,
        initial_cash: float = settings.initial_cash,
        cost_model: Optional[CostModel] = None,
    ):
        self.initial_cash = initial_cash
        self.cost_model = cost_model or CostModel()

    def run(
        self,
        data: pd.DataFrame,
        strategy,
        benchmark: Optional[pd.Series] = None,
    ) -> BacktestResult:
        """
        执行回测。

        data: long 格式 DataFrame，必须包含列:
              datetime, symbol, open, high, low, close, volume
              按 datetime 升序排列。
        strategy: 实现 on_bar(bar, portfolio, broker) 接口的策略对象。
        benchmark: 可选基准收益率序列（用于计算超额收益）。
        """
        data = data.copy()
        data["datetime"] = pd.to_datetime(data["datetime"])
        data = data.sort_values("datetime").reset_index(drop=True)

        portfolio = Portfolio(
            initial_cash=self.initial_cash,
            cash=self.initial_cash,
        )
        broker = SimBroker(portfolio=portfolio, cost_model=self.cost_model)

        # 初始化策略
        if hasattr(strategy, "on_start"):
            strategy.on_start(portfolio)

        # 按时间顺序分组处理（每个时间点处理所有标的的 Bar）
        equity_records = []
        dates = sorted(data["datetime"].unique())

        logger.info(f"开始回测: {len(dates)} 个交易日, {data['symbol'].nunique()} 个标的")

        for dt in dates:
            day_bars = data[data["datetime"] == dt]

            # 1. 将当日所有 Bar 送入 broker 撮合（使用 open 价）
            for _, row in day_bars.iterrows():
                bar = self._row_to_bar(row)
                broker.on_bar(bar)

            # 2. 策略收到当日所有 Bar，产生信号并提交订单（次日开盘成交）
            bars_today = {row["symbol"]: self._row_to_bar(row) for _, row in day_bars.iterrows()}
            orders = strategy.on_bars(bars_today, portfolio, broker)
            if orders:
                for order in orders:
                    broker.submit_order(order)

            # 3. 记录当日收盘后 NAV（用收盘价 MTM）
            close_prices = {row["symbol"]: row["close"] for _, row in day_bars.iterrows()}
            portfolio.mark_to_market(close_prices)
            portfolio.snapshot(dt)
            equity_records.append({"datetime": dt, "nav": portfolio.nav})

        if hasattr(strategy, "on_end"):
            strategy.on_end(portfolio)

        logger.info(f"回测完成: 最终 NAV={portfolio.nav:,.0f}, 总收益={portfolio.total_return:.2%}")

        equity_curve = pd.Series(
            [r["nav"] for r in equity_records],
            index=pd.to_datetime([r["datetime"] for r in equity_records]),
            name="nav",
        )

        analyzer = PerformanceAnalyzer(equity_curve, benchmark=benchmark)
        metrics = analyzer.compute()
        fills_df = broker.fills_as_df()

        return BacktestResult(
            equity_curve=equity_curve,
            fills_df=fills_df,
            metrics=metrics,
            portfolio=portfolio,
        )

    @staticmethod
    def _row_to_bar(row: pd.Series) -> Bar:
        return Bar(
            symbol=row["symbol"],
            datetime=pd.Timestamp(row["datetime"]).to_pydatetime(),
            open=float(row["open"]),
            high=float(row["high"]),
            low=float(row["low"]),
            close=float(row["close"]),
            volume=float(row["volume"]),
            amount=float(row.get("amount", 0.0)),
        )
