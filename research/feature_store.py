"""
FeatureStore - 因子特征缓存
============================================================
功能：
  - 把计算好的因子存到 DuckDB
  - 训练时一次性读取，避免重复计算
  - 支持版本号（不同模型可能用不同因子集）
"""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Optional

import duckdb
import pandas as pd
from loguru import logger


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS features (
    datetime    TIMESTAMP NOT NULL,
    symbol      VARCHAR   NOT NULL,
    factor_name VARCHAR   NOT NULL,
    value       DOUBLE,
    version     VARCHAR   NOT NULL DEFAULT 'v1',
    PRIMARY KEY (datetime, symbol, factor_name, version)
);
CREATE INDEX IF NOT EXISTS idx_feat_dt ON features(datetime);
CREATE INDEX IF NOT EXISTS idx_feat_sym ON features(symbol);

-- 标签表（用于监督学习）
CREATE TABLE IF NOT EXISTS labels (
    datetime    TIMESTAMP NOT NULL,
    symbol      VARCHAR   NOT NULL,
    label_name  VARCHAR   NOT NULL,
    value       DOUBLE,
    horizon     INTEGER   NOT NULL DEFAULT 1,
    PRIMARY KEY (datetime, symbol, label_name, horizon)
);
"""


class FeatureStore:
    """因子和标签的本地缓存"""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = duckdb.connect(str(db_path))
        self._conn.execute(SCHEMA_SQL)
        logger.info(f"FeatureStore opened: {db_path}")

    # ===== 因子 =====

    def write_factors(self, df: pd.DataFrame, version: str = "v1") -> None:
        """
        写入因子，df 列: datetime, symbol, factor_name, value
        相同 PK 自动跳过（upsert by ignore）
        """
        if df.empty:
            return
        df = df.copy()
        df["datetime"] = pd.to_datetime(df["datetime"])
        df["version"] = version
        cols = ["datetime", "symbol", "factor_name", "value", "version"]
        self._conn.register("_tmp_feat", df[cols])
        self._conn.execute("""
            INSERT OR REPLACE INTO features
            SELECT datetime, symbol, factor_name, value, version FROM _tmp_feat
        """)
        self._conn.unregister("_tmp_feat")
        logger.debug(f"FeatureStore write {len(df)} 条 (version={version})")

    def read_factors(
        self,
        start: date,
        end: date,
        factor_names: Optional[list[str]] = None,
        symbols: Optional[list[str]] = None,
        version: str = "v1",
        pivot: bool = True,
    ) -> pd.DataFrame:
        """
        读取因子。
        pivot=True 返回宽格式（每列一个因子），便于喂给 ML 模型。
        """
        params = [
            datetime.combine(start, datetime.min.time()),
            datetime.combine(end, datetime.max.time()),
            version,
        ]
        sql = """
            SELECT datetime, symbol, factor_name, value
            FROM features
            WHERE datetime >= ? AND datetime <= ? AND version = ?
        """
        if factor_names:
            sql += f" AND factor_name IN ({','.join('?' for _ in factor_names)})"
            params += factor_names
        if symbols:
            sql += f" AND symbol IN ({','.join('?' for _ in symbols)})"
            params += symbols

        df = self._conn.execute(sql, params).df()
        if pivot and not df.empty:
            df = df.pivot_table(
                index=["datetime", "symbol"],
                columns="factor_name",
                values="value",
            ).reset_index()
        return df

    # ===== 标签 =====

    def write_labels(
        self,
        df: pd.DataFrame,
        label_name: str,
        horizon: int = 1,
    ) -> None:
        """df 列: datetime, symbol, value"""
        if df.empty:
            return
        df = df.copy()
        df["datetime"] = pd.to_datetime(df["datetime"])
        df["label_name"] = label_name
        df["horizon"] = horizon
        self._conn.register("_tmp_lbl", df[["datetime", "symbol", "label_name", "value", "horizon"]])
        self._conn.execute("""
            INSERT OR REPLACE INTO labels
            SELECT datetime, symbol, label_name, value, horizon FROM _tmp_lbl
        """)
        self._conn.unregister("_tmp_lbl")

    def read_labels(
        self,
        start: date,
        end: date,
        label_name: str,
        horizon: int = 1,
    ) -> pd.DataFrame:
        return self._conn.execute("""
            SELECT datetime, symbol, value AS label
            FROM labels
            WHERE datetime >= ? AND datetime <= ? AND label_name = ? AND horizon = ?
            ORDER BY datetime, symbol
        """, [
            datetime.combine(start, datetime.min.time()),
            datetime.combine(end, datetime.max.time()),
            label_name, horizon,
        ]).df()

    def close(self):
        self._conn.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
