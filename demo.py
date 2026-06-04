"""
Demo: 沪深300成分股动量策略回测
=====================================
运行：
    cd quant_system
    python demo.py

会自动从 AKShare 下载数据（首次运行较慢），落库后复用。
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

# 确保项目根目录在 Python 路径
sys.path.insert(0, str(Path(__file__).parent))

from loguru import logger

from core.config import settings
from data_layer import DataProvider
from backtest import BacktestEngine
from strategy.momentum import MomentumStrategy


# ===== 参数配置 =====
START_DATE = date(2021, 1, 1)
END_DATE   = date(2023, 12, 31)
INITIAL_CASH = 1_000_000          # 100万初始资金

# 用少量标的做快速 demo（避免等待时间过长）
# 实际使用可替换为 provider.get_hs300_symbols()
DEMO_SYMBOLS = [
    "600519.SH",  # 贵州茅台
    "000858.SZ",  # 五粮液
    "601318.SH",  # 中国平安
    "600036.SH",  # 招商银行
    "000333.SZ",  # 美的集团
    "002415.SZ",  # 海康威视
    "600900.SH",  # 长江电力
    "601166.SH",  # 兴业银行
    "000776.SZ",  # 广发证券
    "002714.SZ",  # 牧原股份
    "601888.SH",  # 中国中免
    "600030.SH",  # 中信证券
    "601728.SH",  # 中国电信
    "600309.SH",  # 万华化学
    "002304.SZ",  # 洋河股份
]
BENCHMARK_SYMBOL = "000300.SH"    # 沪深300指数


def main():
    logger.info("=" * 60)
    logger.info("  AI 量化系统 - 动量策略 Demo 回测")
    logger.info("=" * 60)

    # 1. 下载数据
    logger.info(f"下载 {len(DEMO_SYMBOLS)} 只股票数据 [{START_DATE} ~ {END_DATE}]...")
    with DataProvider() as provider:
        data = provider.get_bars_batch(
            symbols=DEMO_SYMBOLS,
            start=START_DATE,
            end=END_DATE,
            freq="1d",
            adjust="qfq",
            auto_download=True,
            show_progress=True,
        )

        # 下载基准指数
        benchmark_df = provider.get_bars(
            symbol=BENCHMARK_SYMBOL,
            start=START_DATE,
            end=END_DATE,
        )

    if data.empty:
        logger.error("未获取到数据，请检查网络或 akshare 版本")
        return

    logger.info(f"数据加载完成: {len(data)} 条, {data['symbol'].nunique()} 只标的")

    # 2. 整理基准净值
    benchmark = None
    if not benchmark_df.empty:
        import pandas as pd
        benchmark = pd.Series(
            benchmark_df["close"].values,
            index=pd.to_datetime(benchmark_df["datetime"]),
            name="benchmark",
        )

    # 3. 初始化策略
    strategy = MomentumStrategy(
        lookback=20,       # 20日动量
        top_k=8,           # 持仓8只
        rebal_freq=20,     # 月度换仓
        max_weight=0.15,   # 单票最大15%
    )

    # 4. 运行回测
    engine = BacktestEngine(
        initial_cash=INITIAL_CASH,
    )

    logger.info("开始回测...")
    result = engine.run(data=data, strategy=strategy, benchmark=benchmark)
    result.metrics["total_trades"] = len(result.fills_df)

    # 5. 输出结果
    result.print_summary()

    # 6. 打印最后持仓
    print("\n最终持仓：")
    for sym, pos in result.portfolio.positions.items():
        print(f"  {sym:12s}  {pos.quantity:>8.0f} 股  "
              f"成本 {pos.avg_cost:>8.2f}  "
              f"现价 {pos.last_price:>8.2f}  "
              f"浮盈 {pos.unrealized_pnl:>+10.0f}")

    # 7. 绘图（可选）
    try:
        analyzer_instance = result.equity_curve
        from backtest.performance import PerformanceAnalyzer
        PerformanceAnalyzer(result.equity_curve, benchmark=benchmark).plot(
            title=f"动量策略 ({START_DATE} ~ {END_DATE})"
        )
    except Exception as e:
        logger.warning(f"绘图失败（可在无 GUI 环境中忽略）: {e}")


if __name__ == "__main__":
    main()
