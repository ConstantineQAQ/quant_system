"""
报警系统
============================================================
规则：
  - AlertChannel：不同的报警通道（控制台/文件/企业微信/邮件等）
  - AlertManager：根据级别分发到不同通道
  - 防抖：相同 key 的报警在 cooldown 时间内只发一次

预留扩展：
  - WechatWorkChannel（企业微信机器人）
  - EmailChannel（SMTP）
  - SmsChannel（短信）
"""
from __future__ import annotations

import json
import time
from abc import ABC, abstractmethod
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Optional


class AlertLevel(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class AlertChannel(ABC):
    """报警通道基类"""

    @abstractmethod
    def send(self, level: AlertLevel, title: str, message: str, **kwargs) -> None:
        ...


class ConsoleChannel(AlertChannel):
    """控制台输出（带颜色）"""

    COLORS = {
        AlertLevel.INFO: "\033[32m",      # 绿
        AlertLevel.WARNING: "\033[33m",   # 黄
        AlertLevel.ERROR: "\033[31m",     # 红
        AlertLevel.CRITICAL: "\033[35m",  # 紫
    }
    RESET = "\033[0m"

    def send(self, level, title, message, **kwargs):
        color = self.COLORS.get(level, "")
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        print(f"{color}[{ts}] [{level.value.upper()}] {title}{self.RESET}")
        print(f"  {message}")


class FileChannel(AlertChannel):
    """写入 JSONL 文件，便于后续聚合"""

    def __init__(self, file_path: Path):
        self.file_path = Path(file_path)
        self.file_path.parent.mkdir(parents=True, exist_ok=True)

    def send(self, level, title, message, **kwargs):
        record = {
            "datetime": datetime.now().isoformat(),
            "level": level.value,
            "title": title,
            "message": message,
            **kwargs,
        }
        with open(self.file_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")


class WechatWorkChannel(AlertChannel):
    """
    企业微信群机器人（预留实现）。
    实盘前需要配置 webhook URL：
        https://work.weixin.qq.com/help?doc_id=13376
    """

    def __init__(self, webhook_url: str):
        self.webhook_url = webhook_url

    def send(self, level, title, message, **kwargs):
        try:
            import urllib.request
            payload = json.dumps({
                "msgtype": "markdown",
                "markdown": {
                    "content": f"### {title}\n> 级别: **{level.value}**\n\n{message}"
                }
            }).encode("utf-8")
            req = urllib.request.Request(
                self.webhook_url,
                data=payload,
                headers={"Content-Type": "application/json"},
            )
            urllib.request.urlopen(req, timeout=5)
        except Exception as e:
            # 报警失败本身不该再炸
            print(f"[WechatWorkChannel] 发送失败: {e}")


class AlertManager:
    """
    报警管理器：
    - 按级别分发到不同通道
    - 同一 key 的报警在 cooldown 内只发一次（防风暴）
    """

    def __init__(self, default_cooldown_sec: float = 60.0):
        self._channels: dict[AlertLevel, list[AlertChannel]] = {
            level: [] for level in AlertLevel
        }
        self._last_sent: dict[str, float] = {}
        self.default_cooldown = default_cooldown_sec

    def add_channel(self, level: AlertLevel, channel: AlertChannel) -> None:
        self._channels[level].append(channel)

    def add_channel_for_levels(self, levels: list[AlertLevel], channel: AlertChannel) -> None:
        for lv in levels:
            self.add_channel(lv, channel)

    def send(
        self,
        level: AlertLevel,
        title: str,
        message: str,
        dedup_key: Optional[str] = None,
        cooldown: Optional[float] = None,
        **kwargs,
    ) -> bool:
        """
        发送报警。
        dedup_key: 同 key 在 cooldown 内只发一次。默认用 (level, title) 作为 key。
        返回是否真正发送（False 表示被防抖抑制）。
        """
        key = dedup_key or f"{level.value}:{title}"
        now = time.time()
        cd = cooldown if cooldown is not None else self.default_cooldown
        last = self._last_sent.get(key, 0.0)
        if now - last < cd:
            return False
        self._last_sent[key] = now

        # 触发该级别的所有通道
        for ch in self._channels.get(level, []):
            try:
                ch.send(level, title, message, **kwargs)
            except Exception as e:
                print(f"[AlertManager] 通道 {type(ch).__name__} 异常: {e}")
        return True
