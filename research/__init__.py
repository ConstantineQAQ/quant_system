"""Research 模块"""
from .factor_engine import FactorEngine, Factor

# FeatureStore 依赖 duckdb，按需懒加载
try:
    from .feature_store import FeatureStore
    __all__ = ["FactorEngine", "Factor", "FeatureStore"]
except ImportError:
    __all__ = ["FactorEngine", "Factor"]
