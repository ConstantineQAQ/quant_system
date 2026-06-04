"""
LightGBM Ranker - 选股排序模型
============================================================
任务定义：
  - 每个截面（一天）作为一个 query group
  - 同一截面内股票按未来 N 日收益排序
  - 模型学习：根据当前因子，预测股票排名

为什么用 Ranker 而不是回归：
  - 截面相对强弱比绝对收益更稳定
  - 选股本质就是排序，不关心精确预测值
"""
from __future__ import annotations

import pickle
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
from loguru import logger


class LGBMRanker:
    """
    包装 LightGBM 的 LambdaRank。
    懒加载，避免没装 lightgbm 时 import 失败。
    """

    def __init__(
        self,
        num_leaves: int = 31,
        learning_rate: float = 0.05,
        n_estimators: int = 200,
        min_data_in_leaf: int = 30,
        feature_fraction: float = 0.8,
        bagging_fraction: float = 0.8,
        bagging_freq: int = 5,
        random_state: int = 42,
    ):
        self.params = {
            "objective": "lambdarank",
            "metric": "ndcg",
            "num_leaves": num_leaves,
            "learning_rate": learning_rate,
            "n_estimators": n_estimators,
            "min_data_in_leaf": min_data_in_leaf,
            "feature_fraction": feature_fraction,
            "bagging_fraction": bagging_fraction,
            "bagging_freq": bagging_freq,
            "random_state": random_state,
            "verbose": -1,
        }
        self.model = None
        self.feature_names: list[str] = []
        self.feature_importance_: Optional[pd.DataFrame] = None

    def fit(
        self,
        features: pd.DataFrame,
        labels: pd.Series,
        groups: pd.Series,
        val_features: Optional[pd.DataFrame] = None,
        val_labels: Optional[pd.Series] = None,
        val_groups: Optional[pd.Series] = None,
        n_label_bins: int = 10,
    ) -> "LGBMRanker":
        """
        训练。
        features: 二维 DataFrame，每行一个 (date, symbol)
        labels: 连续值（如未来收益率）
        groups: 每个截面（datetime）的样本数（已按截面分组，每组连续排列）
        n_label_bins: 把连续标签离散化为 N 档（LambdaRank 要求 int 标签）

        groups 的格式：sklearn-LightGBM 要求 group sizes 列表
        例如 [10, 12, 10, ...] 表示每个截面分别有 10/12/10 个样本
        """
        import lightgbm as lgb

        # 把连续 label 离散化为 0~n_label_bins-1
        label_int = pd.qcut(labels, n_label_bins, labels=False, duplicates="drop")
        label_int = label_int.fillna(0).astype(int)

        self.feature_names = list(features.columns)

        callbacks = [lgb.log_evaluation(0)]
        eval_set = None
        if val_features is not None and val_labels is not None and val_groups is not None:
            val_label_int = pd.qcut(val_labels, n_label_bins, labels=False, duplicates="drop")
            val_label_int = val_label_int.fillna(0).astype(int)
            eval_set = [(val_features, val_label_int)]
            callbacks.append(lgb.early_stopping(stopping_rounds=20, verbose=False))

        self.model = lgb.LGBMRanker(**self.params)
        fit_kwargs = dict(
            X=features,
            y=label_int,
            group=groups,
            callbacks=callbacks,
        )
        if eval_set is not None:
            fit_kwargs["eval_set"] = eval_set
            fit_kwargs["eval_group"] = [val_groups]

        logger.info(f"LGBMRanker 训练: {len(features)} 样本, {len(groups)} 截面, {len(self.feature_names)} 因子")
        self.model.fit(**fit_kwargs)

        # 记录特征重要性
        self.feature_importance_ = pd.DataFrame({
            "feature": self.feature_names,
            "importance": self.model.feature_importances_,
        }).sort_values("importance", ascending=False).reset_index(drop=True)

        return self

    def predict(self, features: pd.DataFrame) -> np.ndarray:
        """返回每个样本的排名分数（越大越靠前）"""
        if self.model is None:
            raise RuntimeError("模型未训练")
        return self.model.predict(features[self.feature_names])

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            pickle.dump(self, f)
        logger.info(f"模型已保存: {path}")

    @classmethod
    def load(cls, path: Path) -> "LGBMRanker":
        with open(path, "rb") as f:
            return pickle.load(f)


# ============================================================
# 训练辅助
# ============================================================

def prepare_training_data(
    features_wide: pd.DataFrame,
    labels: pd.DataFrame,
    factor_cols: list[str],
) -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    """
    把 FeatureStore 的因子 + 标签合并成训练用三元组：
    (X, y, group_sizes)

    features_wide: 列 [datetime, symbol, factor1, factor2, ...]
    labels: 列 [datetime, symbol, label]

    返回:
      X: DataFrame, 每行一个样本
      y: Series, 连续 label
      group_sizes: Series, 每个截面的样本数（按 datetime 升序排列）
    """
    merged = features_wide.merge(labels, on=["datetime", "symbol"], how="inner")
    merged = merged.dropna(subset=factor_cols + ["label"])
    merged = merged.sort_values(["datetime", "symbol"]).reset_index(drop=True)

    X = merged[factor_cols]
    y = merged["label"]
    group_sizes = merged.groupby("datetime").size().reset_index(name="size")["size"]

    logger.info(f"训练集就绪: {len(X)} 样本, {len(group_sizes)} 截面")
    return X, y, group_sizes


def time_series_split(
    features_wide: pd.DataFrame,
    train_end: pd.Timestamp,
    val_end: pd.Timestamp,
):
    """
    时序切分：训练集到 train_end，验证集 train_end ~ val_end，测试集 > val_end
    防止数据泄露：不能用未来数据训练
    """
    features_wide["datetime"] = pd.to_datetime(features_wide["datetime"])
    train = features_wide[features_wide["datetime"] <= train_end]
    val = features_wide[(features_wide["datetime"] > train_end) & (features_wide["datetime"] <= val_end)]
    test = features_wide[features_wide["datetime"] > val_end]
    return train, val, test
