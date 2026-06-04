"""
MetricsRegistry - 简易指标采集
============================================================
轻量级 metrics（仿 Prometheus 风格）：
  - Counter（单调递增计数器）
  - Gauge（瞬时值）
  - Histogram（分位数）

后续可对接 Prometheus client_python，把 collect_text() 暴露成 /metrics endpoint。
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

import numpy as np


@dataclass
class Counter:
    name: str
    value: float = 0.0
    labels: dict = field(default_factory=dict)

    def inc(self, n: float = 1.0):
        self.value += n


@dataclass
class Gauge:
    name: str
    value: float = 0.0
    labels: dict = field(default_factory=dict)
    updated_at: float = 0.0

    def set(self, v: float):
        self.value = v
        self.updated_at = time.time()


class Histogram:
    """简化版直方图，记录所有观察值，按需输出分位数"""
    def __init__(self, name: str, labels: Optional[dict] = None, max_samples: int = 10000):
        self.name = name
        self.labels = labels or {}
        self._samples: list[float] = []
        self.max_samples = max_samples

    def observe(self, v: float):
        self._samples.append(v)
        if len(self._samples) > self.max_samples:
            # 简单丢弃旧样本
            self._samples = self._samples[-self.max_samples:]

    def quantile(self, q: float) -> float:
        if not self._samples:
            return 0.0
        return float(np.quantile(self._samples, q))

    def stats(self) -> dict:
        if not self._samples:
            return {"count": 0}
        arr = np.array(self._samples)
        return {
            "count": len(arr),
            "mean": float(arr.mean()),
            "p50": float(np.quantile(arr, 0.5)),
            "p95": float(np.quantile(arr, 0.95)),
            "p99": float(np.quantile(arr, 0.99)),
            "max": float(arr.max()),
        }


class MetricsRegistry:
    """全局指标注册表"""

    def __init__(self):
        self._counters: dict[str, Counter] = {}
        self._gauges: dict[str, Gauge] = {}
        self._histograms: dict[str, Histogram] = {}
        self._lock = threading.Lock()

    def counter(self, name: str, labels: Optional[dict] = None) -> Counter:
        key = self._key(name, labels)
        with self._lock:
            if key not in self._counters:
                self._counters[key] = Counter(name=name, labels=labels or {})
            return self._counters[key]

    def gauge(self, name: str, labels: Optional[dict] = None) -> Gauge:
        key = self._key(name, labels)
        with self._lock:
            if key not in self._gauges:
                self._gauges[key] = Gauge(name=name, labels=labels or {})
            return self._gauges[key]

    def histogram(self, name: str, labels: Optional[dict] = None) -> Histogram:
        key = self._key(name, labels)
        with self._lock:
            if key not in self._histograms:
                self._histograms[key] = Histogram(name=name, labels=labels)
            return self._histograms[key]

    @staticmethod
    def _key(name: str, labels: Optional[dict]) -> str:
        if not labels:
            return name
        kv = ",".join(f"{k}={v}" for k, v in sorted(labels.items()))
        return f"{name}{{{kv}}}"

    # ===== 输出 =====

    def snapshot(self) -> dict:
        """导出当前所有 metrics 的快照"""
        return {
            "counters": {k: c.value for k, c in self._counters.items()},
            "gauges": {k: g.value for k, g in self._gauges.items()},
            "histograms": {k: h.stats() for k, h in self._histograms.items()},
        }

    def collect_text(self) -> str:
        """Prometheus 格式文本（便于后续暴露 /metrics）"""
        lines = []
        for k, c in self._counters.items():
            lines.append(f"{k} {c.value}")
        for k, g in self._gauges.items():
            lines.append(f"{k} {g.value}")
        for k, h in self._histograms.items():
            stats = h.stats()
            for stat_name, v in stats.items():
                lines.append(f"{k}_{stat_name} {v}")
        return "\n".join(lines)


# 全局单例
metrics = MetricsRegistry()
