"""绩效分析器 - 计算常用量化指标"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd


class PerformanceAnalyzer:
    """
    输入净值曲线，计算年化收益、夏普、最大回撤、胜率等。
    trading_days: A股约 252 个交易日/年
    """

    TRADING_DAYS = 252

    def __init__(
        self,
        equity_curve: pd.Series,
        benchmark: Optional[pd.Series] = None,
        risk_free_rate: float = 0.02,
    ):
        self.equity = equity_curve.sort_index().dropna()
        self.benchmark = benchmark
        self.rf = risk_free_rate

    def compute(self) -> dict:
        if len(self.equity) < 2:
            return {}

        daily_returns = self.equity.pct_change().dropna()

        metrics = {
            "total_return": self._total_return(),
            "annual_return": self._annual_return(daily_returns),
            "annual_volatility": self._annual_volatility(daily_returns),
            "sharpe": self._sharpe(daily_returns),
            "max_drawdown": self._max_drawdown(),
            "calmar": self._calmar(daily_returns),
            "win_rate": self._win_rate(daily_returns),
            "total_trades": 0,          # 由外部填充
            "start_nav": float(self.equity.iloc[0]),
            "end_nav": float(self.equity.iloc[-1]),
            "start_date": str(self.equity.index[0].date()),
            "end_date": str(self.equity.index[-1].date()),
        }

        if self.benchmark is not None:
            metrics["alpha"], metrics["beta"] = self._alpha_beta(daily_returns)
            metrics["information_ratio"] = self._information_ratio(daily_returns)

        return metrics

    # ===== 各指标计算 =====

    def _total_return(self) -> float:
        return (self.equity.iloc[-1] / self.equity.iloc[0]) - 1

    def _annual_return(self, daily_ret: pd.Series) -> float:
        n_days = len(daily_ret)
        total = (1 + daily_ret).prod()
        return total ** (self.TRADING_DAYS / n_days) - 1

    def _annual_volatility(self, daily_ret: pd.Series) -> float:
        return daily_ret.std() * np.sqrt(self.TRADING_DAYS)

    def _sharpe(self, daily_ret: pd.Series) -> float:
        excess = daily_ret - self.rf / self.TRADING_DAYS
        std = daily_ret.std()
        if std == 0:
            return 0.0
        return (excess.mean() / std) * np.sqrt(self.TRADING_DAYS)

    def _max_drawdown(self) -> float:
        rolling_max = self.equity.cummax()
        drawdown = (self.equity - rolling_max) / rolling_max
        return float(drawdown.min())

    def _calmar(self, daily_ret: pd.Series) -> float:
        ann_ret = self._annual_return(daily_ret)
        mdd = abs(self._max_drawdown())
        return ann_ret / mdd if mdd > 0 else 0.0

    def _win_rate(self, daily_ret: pd.Series) -> float:
        return float((daily_ret > 0).mean())

    def _alpha_beta(self, daily_ret: pd.Series):
        bm_ret = self.benchmark.pct_change().dropna()
        common = daily_ret.index.intersection(bm_ret.index)
        if len(common) < 10:
            return 0.0, 1.0
        y = daily_ret.loc[common].values
        x = bm_ret.loc[common].values
        beta = np.cov(y, x)[0, 1] / np.var(x)
        alpha = (y.mean() - beta * x.mean()) * self.TRADING_DAYS
        return float(alpha), float(beta)

    def _information_ratio(self, daily_ret: pd.Series) -> float:
        bm_ret = self.benchmark.pct_change().dropna()
        common = daily_ret.index.intersection(bm_ret.index)
        active = daily_ret.loc[common] - bm_ret.loc[common]
        tracking_error = active.std() * np.sqrt(self.TRADING_DAYS)
        if tracking_error == 0:
            return 0.0
        return float(active.mean() * self.TRADING_DAYS / tracking_error)

    # ===== 可视化 =====

    def plot(self, title: str = "策略净值曲线") -> None:
        try:
            import matplotlib.pyplot as plt
            import matplotlib.dates as mdates

            fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(12, 7), gridspec_kw={"height_ratios": [3, 1]})
            fig.suptitle(title)

            # 净值曲线
            norm = self.equity / self.equity.iloc[0]
            ax1.plot(norm.index, norm.values, label="策略", linewidth=1.5)
            if self.benchmark is not None:
                bm_norm = self.benchmark / self.benchmark.iloc[0]
                ax1.plot(bm_norm.index, bm_norm.values, label="基准", linewidth=1, alpha=0.7, linestyle="--")
            ax1.set_ylabel("净值")
            ax1.legend()
            ax1.grid(alpha=0.3)

            # 回撤曲线
            rolling_max = self.equity.cummax()
            drawdown = (self.equity - rolling_max) / rolling_max * 100
            ax2.fill_between(drawdown.index, drawdown.values, 0, alpha=0.4, color="red")
            ax2.set_ylabel("回撤 (%)")
            ax2.grid(alpha=0.3)

            for ax in (ax1, ax2):
                ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
                plt.setp(ax.xaxis.get_majorticklabels(), rotation=30)

            plt.tight_layout()
            plt.show()

        except ImportError:
            print("需要安装 matplotlib: pip install matplotlib")
