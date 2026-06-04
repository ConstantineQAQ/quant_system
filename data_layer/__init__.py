"""Data Layer 统一入口"""
from .provider import DataProvider
from .store.duckdb_store import DuckDBStore
from .fetchers.akshare_fetcher import AKShareFetcher

__all__ = ["DataProvider", "DuckDBStore", "AKShareFetcher"]
