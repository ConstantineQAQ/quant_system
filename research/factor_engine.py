"""
FactorEngine - 多因子计算引擎
============================================================
设计：
  - 每个 Factor 是一个函数：DataFrame(long格式) -> Series/DataFrame
  - FactorEngine 批量计算 + 标准化 + 截面 rank
  - 输出 long 格式：(datetime, symbol, factor_name, value)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np
import pandas as pd
from loguru import logger


@dataclass
class Factor:
    """单个因子定义"""
    name: str
    func: Callable[[pd.DataFrame], pd.Series]
    description: str = ""
    direction: int = 1   # +1: 越大越好  -1: 越小越好

    def compute(self, df: pd.DataFrame) -> pd.Series:
        """df: 单标的长时序 (索引=datetime)，返回 Series（索引同 df）"""
        return self.func(df)


class FactorEngine:
    """
    批量计算因子，支持横截面标准化、Z-score、rank。
    使用方式：
        engine = FactorEngine()
        engine.register(momentum_20d)
        engine.register(reversal_5d)
        factors = engine.compute(price_df)
    """

    def __init__(self):
        self._factors: dict[str, Factor] = {}

    def register(self, factor: Factor) -> None:
        self._factors[factor.name] = factor

    def register_many(self, factors: list[Factor]) -> None:
        for f in factors:
            self.register(f)

    @property
    def factor_names(self) -> list[str]:
        return list(self._factors.keys())

    def compute(
        self,
        bars_long: pd.DataFrame,
        standardize: bool = True,
        rank: bool = False,
    ) -> pd.DataFrame:
        """
        计算所有注册因子。

        bars_long: 长格式 DataFrame，必须含 datetime, symbol, open, high, low, close, volume
        standardize: 是否对每个截面 Z-score 标准化
        rank: 是否做截面 rank（0~1）

        返回 long 格式: datetime, symbol, factor_name, value
        """
        bars_long = bars_long.copy()
        bars_long["datetime"] = pd.to_datetime(bars_long["datetime"])

        results: list[pd.DataFrame] = []
        for name, factor in self._factors.items():
            logger.debug(f"计算因子: {name}")
            per_sym_series = []
            for sym, g in bars_long.groupby("symbol"):
                g = g.sort_values("datetime").set_index("datetime")
                try:
                    s = factor.compute(g)
                except Exception as e:
                    logger.warning(f"因子 {name} 计算 {sym} 失败: {e}")
                    continue
                if s is None or s.empty:
                    continue
                tmp = pd.DataFrame({
                    "datetime": s.index,
                    "symbol": sym,
                    "factor_name": name,
                    "value": s.values * factor.direction,
                })
                per_sym_series.append(tmp)

            if per_sym_series:
                results.append(pd.concat(per_sym_series, ignore_index=True))

        if not results:
            return pd.DataFrame(columns=["datetime", "symbol", "factor_name", "value"])

        out = pd.concat(results, ignore_index=True)
        out = out.dropna(subset=["value"])

        if standardize or rank:
            out = self._cross_section_normalize(out, standardize, rank)
        return out

    @staticmethod
    def _cross_section_normalize(
        df: pd.DataFrame,
        standardize: bool,
        rank: bool,
    ) -> pd.DataFrame:
        """对每个 (datetime, factor_name) 截面做 Z-score 或 rank"""
        if rank:
            df["value"] = df.groupby(["datetime", "factor_name"])["value"].transform(
                lambda x: x.rank(pct=True)
            )
        elif standardize:
            def zscore(s: pd.Series) -> pd.Series:
                std = s.std()
                if std == 0 or np.isnan(std):
                    return s * 0
                return (s - s.mean()) / std
            df["value"] = df.groupby(["datetime", "factor_name"])["value"].transform(zscore)
        return df


# ============================================================
# 内置因子库
# ============================================================

def momentum(window: int = 20, name: Optional[str] = None) -> Factor:
    """N 日动量"""
    n = name or f"momentum_{window}d"
    return Factor(
        name=n,
        description=f"{window}日累计收益率",
        direction=1,
        func=lambda df: df["close"].pct_change(window),
    )


def reversal(window: int = 5, name: Optional[str] = None) -> Factor:
    """N 日反转（动量取反）"""
    n = name or f"reversal_{window}d"
    return Factor(
        name=n,
        description=f"{window}日反转因子",
        direction=-1,
        func=lambda df: df["close"].pct_change(window),
    )


def volatility(window: int = 20, name: Optional[str] = None) -> Factor:
    """N 日波动率（年化）"""
    n = name or f"vol_{window}d"
    return Factor(
        name=n,
        description=f"{window}日波动率（低波动溢价）",
        direction=-1,
        func=lambda df: df["close"].pct_change().rolling(window).std() * np.sqrt(252),
    )


def turnover_ratio(window: int = 20, name: Optional[str] = None) -> Factor:
    """N 日平均换手率（成交量 / 总股本，这里用相对量代替）"""
    n = name or f"turnover_{window}d"
    return Factor(
        name=n,
        description=f"{window}日平均成交量",
        direction=-1,
        func=lambda df: df["volume"].rolling(window).mean() / df["volume"].rolling(window * 5).mean(),
    )


def ma_cross(short: int = 5, long: int = 20, name: Optional[str] = None) -> Factor:
    """短均线 / 长均线 - 1（趋势强度）"""
    n = name or f"ma_{short}_{long}"
    return Factor(
        name=n,
        description=f"{short}日 vs {long}日均线交叉",
        direction=1,
        func=lambda df: df["close"].rolling(short).mean() / df["close"].rolling(long).mean() - 1,
    )


def rsi(window: int = 14, name: Optional[str] = None) -> Factor:
    """相对强弱指标"""
    n = name or f"rsi_{window}"
    def _rsi(df):
        delta = df["close"].diff()
        gain = delta.where(delta > 0, 0).rolling(window).mean()
        loss = -delta.where(delta < 0, 0).rolling(window).mean()
        rs = gain / loss.replace(0, np.nan)
        return 100 - 100 / (1 + rs)
    return Factor(name=n, description=f"{window}日RSI", direction=-1, func=_rsi)


# 一键加载常用因子
def default_factor_set() -> list[Factor]:
    return [
        momentum(20),
        momentum(60),
        reversal(5),
        volatility(20),
        ma_cross(5, 20),
        rsi(14),
    ]
