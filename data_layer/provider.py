"""DataProvider - 统一数据接口，屏蔽底层 fetcher/store 细节"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

import pandas as pd
from loguru import logger
from tqdm import tqdm

from core.config import settings
from core.models import Bar
from data_layer.fetchers.akshare_fetcher import AKShareFetcher
from data_layer.store.duckdb_store import DuckDBStore


class DataProvider:
    """
    上层接口：先查本地 DuckDB，缺失部分从 AKShare 补充并落库。
    回测/策略层只需调用此类，无需关心数据来源。
    """

    def __init__(
        self,
        store: Optional[DuckDBStore] = None,
        fetcher: Optional[AKShareFetcher] = None,
    ):
        self.store = store or DuckDBStore(settings.db_path)
        self.fetcher = fetcher or AKShareFetcher()

    # ===== 主接口 =====

    def get_bars(
        self,
        symbol: str,
        start: date,
        end: date,
        freq: str = "1d",
        adjust: str = "qfq",
        auto_download: bool = True,
    ) -> pd.DataFrame:
        """
        获取单个标的 K线。本地没有时自动拉取。
        返回列: datetime, symbol, open, high, low, close, volume, amount
        """
        if auto_download:
            self._ensure_data(symbol, start, end, freq, adjust)
        return self.store.read_bars(symbol, start, end, freq, adjust)

    def get_bars_batch(
        self,
        symbols: list[str],
        start: date,
        end: date,
        freq: str = "1d",
        adjust: str = "qfq",
        auto_download: bool = True,
        show_progress: bool = False,
    ) -> pd.DataFrame:
        """
        批量获取多个标的 K线（long格式）。
        下载失败的标的会跳过并在末尾汇报，不中断整体流程。
        """
        if auto_download:
            failed: list[str] = []
            iter_symbols = tqdm(symbols, desc="下载数据") if show_progress else symbols
            for sym in iter_symbols:
                try:
                    self._ensure_data(sym, start, end, freq, adjust)
                except Exception as e:
                    logger.warning(f"下载 {sym} 跳过: {e}")
                    failed.append(sym)

            if failed:
                logger.warning(
                    f"{len(failed)}/{len(symbols)} 只标的下载失败，"
                    f"可重跑 scheduler 补充:\n  " + "\n  ".join(failed)
                )

        return self.store.read_bars_batch(symbols, start, end, freq, adjust)

    def get_bars_pivot(
        self,
        symbols: list[str],
        start: date,
        end: date,
        field: str = "close",
        freq: str = "1d",
        adjust: str = "qfq",
        auto_download: bool = True,
    ) -> pd.DataFrame:
        """
        返回宽格式（日期×标的）的价格矩阵，适合截面分析。
        field: 'open' / 'high' / 'low' / 'close' / 'volume' / 'amount'
        """
        df = self.get_bars_batch(symbols, start, end, freq, adjust, auto_download)
        if df.empty:
            return pd.DataFrame()
        pivot = df.pivot(index="datetime", columns="symbol", values=field)
        pivot.index = pd.to_datetime(pivot.index)
        return pivot.sort_index()

    def get_hs300_symbols(self) -> list[str]:
        """获取当前沪深300成分股 symbol 列表"""
        df = self.fetcher.fetch_hs300_constituents()
        return df["symbol"].tolist() if not df.empty else []

    def get_stock_list(self) -> pd.DataFrame:
        """获取全部 A股列表"""
        return self.fetcher.fetch_stock_list()

    # ===== 内部：增量下载 =====

    def _ensure_data(
        self,
        symbol: str,
        start: date,
        end: date,
        freq: str,
        adjust: str,
    ) -> None:
        """
        检查本地数据是否覆盖 [start, end]，不足则从 akshare 补充。
        下载失败时不写 download_log，下次运行会重新尝试。
        """
        last_local = self.store.get_last_date(symbol, freq, adjust)

        # 确定需要下载的起始日期
        if last_local is None:
            fetch_start = start
        elif last_local >= end:
            return  # 本地数据已覆盖
        else:
            fetch_start = last_local + timedelta(days=1)

        if fetch_start > end:
            return

        logger.debug(f"下载 {symbol} [{fetch_start} ~ {end}] freq={freq} adjust={adjust}")

        # 根据资产类型选择 fetcher
        df = self._fetch(symbol, fetch_start, end, freq, adjust)

        if df is not None and not df.empty:
            self.store.write_bars(df)
            actual_last = df["datetime"].max().date()
            self.store.update_download_log(symbol, freq, adjust, actual_last)
            logger.info(f"已落库 {symbol}: {len(df)} 条，最新 {actual_last}")
        else:
            # 注意：网络失败时不写 log，让下次运行可以重试
            # 只有真的"无数据"（如退市股/停牌）才记录，避免反复请求
            logger.warning(f"{symbol} [{fetch_start}~{end}] 无数据（可能已退市或接口返回空）")

    def _fetch(
        self,
        symbol: str,
        start: date,
        end: date,
        freq: str,
        adjust: str,
    ) -> Optional[pd.DataFrame]:
        """根据 symbol 后缀分发到对应 fetcher"""
        suffix = symbol.split(".")[-1].upper()
        prefix = symbol.split(".")[0]

        # 指数（6位数字且以000/399开头）
        if prefix.startswith(("000", "399")) and suffix in ("SH", "SZ", "CSI"):
            result = self.fetcher.fetch_index_daily(symbol, start, end)
            if result is not None and not result.empty:
                return result
            # 回退到股票日K（防止指数接口失败）

        # 期货
        if suffix in ("SHF", "DCE", "CZC", "CFX", "INE"):
            return self.fetcher.fetch_futures_daily(symbol, start, end)

        # A股 / ETF（默认）
        if suffix in ("SZ", "SH"):
            return self.fetcher.fetch_stock_daily(symbol, start, end, adjust)

        logger.warning(f"未知 symbol 格式 {symbol}，尝试作为 A股处理")
        return self.fetcher.fetch_stock_daily(symbol, start, end, adjust)

    def close(self) -> None:
        self.store.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
