"""DuckDB 本地存储 - 列存储时序数据库，高效支持日期范围查询"""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Optional

import duckdb
import pandas as pd
from loguru import logger


# 建表 DDL
SCHEMA_SQL = """
-- K线主表（所有频率、所有资产类型通用）
CREATE TABLE IF NOT EXISTS bars (
    datetime    TIMESTAMP NOT NULL,
    symbol      VARCHAR   NOT NULL,
    open        DOUBLE    NOT NULL,
    high        DOUBLE    NOT NULL,
    low         DOUBLE    NOT NULL,
    close       DOUBLE    NOT NULL,
    volume      DOUBLE    NOT NULL,
    amount      DOUBLE    DEFAULT 0.0,
    freq        VARCHAR   NOT NULL DEFAULT '1d',
    adjust      VARCHAR   NOT NULL DEFAULT 'qfq',
    PRIMARY KEY (datetime, symbol, freq, adjust)
);

-- 股票基本信息
CREATE TABLE IF NOT EXISTS stock_info (
    symbol      VARCHAR PRIMARY KEY,
    name        VARCHAR,
    exchange    VARCHAR,
    updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 数据下载进度记录（增量更新使用）
CREATE TABLE IF NOT EXISTS download_log (
    symbol      VARCHAR   NOT NULL,
    freq        VARCHAR   NOT NULL,
    adjust      VARCHAR   NOT NULL,
    last_date   DATE      NOT NULL,
    updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (symbol, freq, adjust)
);
"""


class DuckDBStore:
    """
    DuckDB 本地数据存储。
    支持增量 upsert、日期范围查询、批量写入。
    """

    def __init__(self, db_path: Path):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self._conn = duckdb.connect(str(db_path))
        self._init_schema()
        logger.info(f"DuckDB store opened: {db_path}")

    def _init_schema(self) -> None:
        self._conn.execute(SCHEMA_SQL)

    # ===== 写入 =====

    def write_bars(self, df: pd.DataFrame) -> int:
        """
        增量写入 K线。重复主键（datetime+symbol+freq+adjust）自动跳过。
        返回实际写入行数。
        """
        if df.empty:
            return 0

        required = {"datetime", "symbol", "open", "high", "low", "close", "volume"}
        missing = required - set(df.columns)
        if missing:
            raise ValueError(f"write_bars: 缺少列 {missing}")

        # 补充可选列
        if "amount" not in df.columns:
            df = df.copy()
            df["amount"] = 0.0
        if "freq" not in df.columns:
            df = df.copy()
            df["freq"] = "1d"
        if "adjust" not in df.columns:
            df = df.copy()
            df["adjust"] = "qfq"

        cols = ["datetime", "symbol", "open", "high", "low", "close", "volume", "amount", "freq", "adjust"]
        df_to_write = df[cols].copy()
        df_to_write["datetime"] = pd.to_datetime(df_to_write["datetime"])

        # 使用 INSERT OR IGNORE 语义：已存在的主键跳过
        self._conn.register("_tmp_bars", df_to_write)
        result = self._conn.execute("""
            INSERT OR IGNORE INTO bars
            SELECT datetime, symbol, open, high, low, close, volume, amount, freq, adjust
            FROM _tmp_bars
        """)
        self._conn.unregister("_tmp_bars")

        count = df_to_write.shape[0]
        logger.debug(f"write_bars: attempted {count} rows for {df_to_write['symbol'].iloc[0] if count else 'N/A'}")
        return count

    def update_download_log(self, symbol: str, freq: str, adjust: str, last_date: date) -> None:
        """记录该 symbol 最新已下载到的日期"""
        self._conn.execute("""
            INSERT OR REPLACE INTO download_log (symbol, freq, adjust, last_date, updated_at)
            VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
        """, [symbol, freq, adjust, last_date])

    def write_stock_info(self, df: pd.DataFrame) -> None:
        if df.empty:
            return
        self._conn.register("_tmp_info", df)
        self._conn.execute("""
            INSERT OR REPLACE INTO stock_info (symbol, name, exchange, updated_at)
            SELECT symbol, name, exchange, CURRENT_TIMESTAMP FROM _tmp_info
        """)
        self._conn.unregister("_tmp_info")

    # ===== 读取 =====

    def read_bars(
        self,
        symbol: str,
        start: date,
        end: date,
        freq: str = "1d",
        adjust: str = "qfq",
    ) -> pd.DataFrame:
        """读取单个标的的 K线"""
        df = self._conn.execute("""
            SELECT datetime, symbol, open, high, low, close, volume, amount
            FROM bars
            WHERE symbol = ?
              AND freq = ?
              AND adjust = ?
              AND datetime >= ?
              AND datetime <= ?
            ORDER BY datetime
        """, [symbol, freq, adjust, datetime.combine(start, datetime.min.time()),
              datetime.combine(end, datetime.max.time())]).df()
        return df

    def read_bars_batch(
        self,
        symbols: list[str],
        start: date,
        end: date,
        freq: str = "1d",
        adjust: str = "qfq",
    ) -> pd.DataFrame:
        """批量读取多个标的 K线，返回 long 格式 DataFrame"""
        placeholders = ",".join(["?" for _ in symbols])
        df = self._conn.execute(f"""
            SELECT datetime, symbol, open, high, low, close, volume, amount
            FROM bars
            WHERE symbol IN ({placeholders})
              AND freq = ?
              AND adjust = ?
              AND datetime >= ?
              AND datetime <= ?
            ORDER BY symbol, datetime
        """, symbols + [freq, adjust,
                        datetime.combine(start, datetime.min.time()),
                        datetime.combine(end, datetime.max.time())]).df()
        return df

    def get_last_date(self, symbol: str, freq: str = "1d", adjust: str = "qfq") -> Optional[date]:
        """查询 download_log 中该 symbol 的最新下载日期"""
        row = self._conn.execute("""
            SELECT last_date FROM download_log
            WHERE symbol = ? AND freq = ? AND adjust = ?
        """, [symbol, freq, adjust]).fetchone()
        return row[0] if row else None

    def get_available_symbols(self) -> list[str]:
        """返回 bars 表中所有已有数据的 symbol"""
        rows = self._conn.execute("SELECT DISTINCT symbol FROM bars ORDER BY symbol").fetchall()
        return [r[0] for r in rows]

    def close(self) -> None:
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
