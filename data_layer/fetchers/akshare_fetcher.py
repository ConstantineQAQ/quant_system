"""AKShare 数据获取器 - 封装 akshare 接口，统一列名输出，支持多数据源回退"""
from __future__ import annotations

import random
import time
from datetime import date, datetime
from typing import Callable, Optional

import akshare as ak
import pandas as pd
from loguru import logger


class AKShareFetcher:
    """
    封装 akshare 接口，统一列名和数据类型。

    内置两层容错：
      1. 重试 + 指数退避：同一接口最多重试 MAX_RETRIES 次
      2. 多数据源回退：东方财富 → 新浪 → 腾讯，任一成功即返回
    """

    REQUEST_INTERVAL = 0.8      # 请求间隔（秒）
    MAX_RETRIES = 3             # 每个数据源最多重试次数
    RETRY_BASE = 3.0            # 退避基数（秒）
    RETRY_JITTER = 1.0          # 随机抖动（秒）

    RETRYABLE_KEYWORDS = (
        "RemoteDisconnected", "ConnectionError", "Connection aborted",
        "Connection reset", "Read timed out", "ReadTimeout", "ConnectTimeout",
        "Max retries exceeded", "ProtocolError", "EOF occurred", "BadStatusLine",
        "IncompleteRead", "ChunkedEncodingError", "Timeout", "timeout",
        "10054", "10060",
    )

    def __init__(
        self,
        request_interval: Optional[float] = None,
        max_retries: Optional[int] = None,
    ):
        self._last_request_time = 0.0
        if request_interval is not None:
            self.REQUEST_INTERVAL = request_interval
        if max_retries is not None:
            self.MAX_RETRIES = max_retries

    # ===== 限速 & 重试 =====

    def _throttle(self) -> None:
        elapsed = time.time() - self._last_request_time
        if elapsed < self.REQUEST_INTERVAL:
            time.sleep(self.REQUEST_INTERVAL - elapsed)
        self._last_request_time = time.time()

    def _is_retryable(self, err: BaseException) -> bool:
        msg = f"{type(err).__name__}: {err}"
        return any(kw in msg for kw in self.RETRYABLE_KEYWORDS)

    def _call_with_retry(
        self, name: str, fn: Callable[[], pd.DataFrame]
    ) -> Optional[pd.DataFrame]:
        """单个接口带重试调用，失败返回 None"""
        for attempt in range(1, self.MAX_RETRIES + 1):
            self._throttle()
            try:
                result = fn()
                return result
            except Exception as e:
                if attempt >= self.MAX_RETRIES or not self._is_retryable(e):
                    logger.debug(f"{name} 放弃 (attempt {attempt}): {type(e).__name__}: {e}")
                    return None
                wait = self.RETRY_BASE * (2 ** (attempt - 1)) + random.random() * self.RETRY_JITTER
                logger.info(f"{name} 第{attempt}次失败，{wait:.1f}s 后重试: {e}")
                time.sleep(wait)
        return None

    def _try_sources(
        self, label: str, sources: list[tuple[str, Callable]]
    ) -> Optional[pd.DataFrame]:
        """依次尝试多个数据源，返回第一个成功的结果"""
        for src_name, fn in sources:
            df = self._call_with_retry(f"{label}[{src_name}]", fn)
            if df is not None and not df.empty:
                logger.debug(f"{label} 使用数据源: {src_name}")
                return df
            logger.debug(f"{label} 数据源 {src_name} 失败，尝试下一个")
        logger.warning(f"{label} 全部数据源失败")
        return None

    # ===== A股日K =====

    def fetch_stock_daily(
        self,
        symbol: str,
        start: date,
        end: date,
        adjust: str = "qfq",
    ) -> pd.DataFrame:
        """
        获取 A股日K线，东方财富→新浪→腾讯 三路回退。
        symbol: '000001.SZ' 或 '600000.SH'
        """
        ak_code = self._to_akshare_stock(symbol)
        exchange = symbol.split(".")[-1].lower()  # sh / sz
        adj_ef = {"qfq": "qfq", "hfq": "hfq", "none": ""}.get(adjust, "qfq")
        adj_sina = {"qfq": "qfq", "hfq": "hfq", "none": "01"}.get(adjust, "qfq")

        sources = [
            # 1. 东方财富（最全，但有时限流）
            (
                "eastmoney",
                lambda: ak.stock_zh_a_hist(
                    symbol=ak_code, period="daily",
                    start_date=start.strftime("%Y%m%d"),
                    end_date=end.strftime("%Y%m%d"),
                    adjust=adj_ef,
                ),
            ),
            # 2. 新浪财经（稳定性较好）
            (
                "sina",
                lambda: ak.stock_zh_a_daily(
                    symbol=f"{exchange}{ak_code}",
                    start_date=start.strftime("%Y%m%d"),
                    end_date=end.strftime("%Y%m%d"),
                    adjust=adj_sina,
                ),
            ),
        ]

        # 腾讯接口（老版 akshare 可能没有）
        if hasattr(ak, "stock_zh_a_hist_tx"):
            sources.append((
                "tencent",
                lambda: ak.stock_zh_a_hist_tx(
                    symbol=f"{exchange}{ak_code}",
                    start_date=start.strftime("%Y-%m-%d"),
                    end_date=end.strftime("%Y-%m-%d"),
                    adjust=adj_sina,
                ),
            ))

        raw = self._try_sources(f"fetch_stock_daily({symbol})", sources)
        if raw is None or raw.empty:
            return pd.DataFrame()

        return self._normalize_ohlcv(raw, symbol, adjust)

    # ===== 指数日K =====

    def fetch_index_daily(
        self,
        symbol: str,
        start: date,
        end: date,
    ) -> pd.DataFrame:
        """获取指数日K，东方财富→新浪两路回退"""
        ak_code = symbol.split(".")[0]

        sources = [
            (
                "eastmoney",
                lambda: ak.index_zh_a_hist(
                    symbol=ak_code, period="daily",
                    start_date=start.strftime("%Y%m%d"),
                    end_date=end.strftime("%Y%m%d"),
                ),
            ),
            (
                "sina",
                lambda: ak.index_zh_a_hist_min_em(
                    symbol=ak_code, period="day",
                    start_date=start.strftime("%Y-%m-%d"),
                    end_date=end.strftime("%Y-%m-%d"),
                ) if hasattr(ak, "index_zh_a_hist_min_em") else None,
            ),
        ]

        raw = self._try_sources(f"fetch_index_daily({symbol})", sources)
        if raw is None or raw.empty:
            return pd.DataFrame()

        df = raw.rename(columns={
            "日期": "datetime", "date": "datetime",
            "开盘": "open", "最高": "high", "最低": "low", "收盘": "close",
            "成交量": "volume", "成交额": "amount",
        })
        df["datetime"] = pd.to_datetime(df["datetime"])
        df["symbol"] = symbol
        df["freq"] = "1d"
        df["adjust"] = "none"
        cols = ["datetime", "symbol", "open", "high", "low", "close", "volume", "amount", "freq", "adjust"]
        return df[[c for c in cols if c in df.columns]].sort_values("datetime").reset_index(drop=True)

    # ===== 期货日K =====

    def fetch_futures_daily(
        self,
        symbol: str,
        start: date,
        end: date,
    ) -> pd.DataFrame:
        """获取期货主连日K"""
        ak_symbol = symbol.split(".")[0]
        sources = [
            ("sina", lambda: ak.futures_zh_daily_sina(symbol=ak_symbol)),
        ]
        raw = self._try_sources(f"fetch_futures_daily({symbol})", sources)
        if raw is None or raw.empty:
            return pd.DataFrame()

        df = raw.rename(columns={
            "date": "datetime", "hold": "open_interest",
        })
        df["datetime"] = pd.to_datetime(df["datetime"])
        df = df[(df["datetime"].dt.date >= start) & (df["datetime"].dt.date <= end)]
        df["symbol"] = symbol
        df["freq"] = "1d"
        df["adjust"] = "none"
        df["amount"] = df.get("amount", 0.0)
        cols = ["datetime", "symbol", "open", "high", "low", "close", "volume", "amount", "open_interest", "freq", "adjust"]
        return df[[c for c in cols if c in df.columns]].sort_values("datetime").reset_index(drop=True)

    # ===== 股票列表 =====

    def fetch_stock_list(self) -> pd.DataFrame:
        """获取全部 A股代码列表"""
        sources = [
            ("eastmoney", lambda: ak.stock_info_a_code_name()),
        ]
        df = self._try_sources("fetch_stock_list", sources)
        if df is None or df.empty:
            return pd.DataFrame()

        df = df.rename(columns={"code": "ak_code", "name": "name"})
        df["exchange"] = df["ak_code"].apply(lambda c: "SH" if c.startswith("6") else "SZ")
        df["symbol"] = df["ak_code"] + "." + df["exchange"]
        return df[["symbol", "name", "exchange"]].reset_index(drop=True)

    # ===== 沪深300成分股 =====

    _HS300_CODE_KEYS = ["成分券代码", "成份券代码", "代码", "成分股代码", "证券代码", "股票代码", "constituentCode", "code"]
    _HS300_NAME_KEYS = ["成分券名称", "成份券名称", "名称", "成分股名称", "证券名称", "股票名称", "constituentName", "name"]
    _HS300_WEIGHT_KEYS = ["权重(%)", "权重", "weight", "Weight"]

    def fetch_hs300_constituents(self) -> pd.DataFrame:
        """获取沪深300成分股，多接口回退 + 列名模糊匹配"""
        sources = [
            ("csindex_weight", lambda: ak.index_stock_cons_weight_csindex(symbol="000300")),
            ("csindex",        lambda: ak.index_stock_cons_csindex(symbol="000300")),
            ("eastmoney",      lambda: ak.index_stock_cons(symbol="000300")),
        ]
        df = self._try_sources("fetch_hs300_constituents", sources)
        if df is None or df.empty:
            return pd.DataFrame()

        code_col = self._find_col(df, self._HS300_CODE_KEYS)
        name_col = self._find_col(df, self._HS300_NAME_KEYS)
        weight_col = self._find_col(df, self._HS300_WEIGHT_KEYS)

        if code_col is None:
            logger.error(f"fetch_hs300_constituents: 找不到代码列，实际列名={list(df.columns)}")
            return pd.DataFrame()

        out = pd.DataFrame()
        out["ak_code"] = df[code_col].astype(str).str.zfill(6)
        out["name"] = df[name_col] if name_col else ""
        out["weight"] = pd.to_numeric(df[weight_col], errors="coerce") if weight_col else float("nan")
        out["exchange"] = out["ak_code"].apply(lambda c: "SH" if c.startswith("6") else "SZ")
        out["symbol"] = out["ak_code"] + "." + out["exchange"]
        return out[["symbol", "name", "weight"]].reset_index(drop=True)

    # ===== 内部工具 =====

    def _normalize_ohlcv(self, df: pd.DataFrame, symbol: str, adjust: str) -> pd.DataFrame:
        """统一不同数据源的列名到标准格式"""
        df = df.rename(columns={
            # 东方财富中文列名
            "日期": "datetime", "开盘": "open", "最高": "high",
            "最低": "low", "收盘": "close", "成交量": "volume", "成交额": "amount",
            "振幅": "amplitude", "涨跌幅": "pct_chg", "涨跌额": "price_chg", "换手率": "turnover",
            # 新浪/腾讯英文列名
            "date": "datetime", "open": "open", "high": "high",
            "low": "low", "close": "close", "volume": "volume",
        })
        df["datetime"] = pd.to_datetime(df["datetime"])
        df["symbol"] = symbol
        df["adjust"] = adjust
        df["freq"] = "1d"
        if "amount" not in df.columns:
            df["amount"] = 0.0
        cols = ["datetime", "symbol", "open", "high", "low", "close", "volume", "amount", "freq", "adjust"]
        return df[[c for c in cols if c in df.columns]].sort_values("datetime").reset_index(drop=True)

    @staticmethod
    def _to_akshare_stock(symbol: str) -> str:
        return symbol.split(".")[0]

    @staticmethod
    def _find_col(df: pd.DataFrame, candidates: list[str]) -> Optional[str]:
        cols = list(df.columns)
        for c in candidates:
            if c in cols:
                return c
        lower_cols = {col.lower(): col for col in cols}
        for c in candidates:
            for lc, orig in lower_cols.items():
                if c.lower() in lc or lc in c.lower():
                    return orig
        return None
