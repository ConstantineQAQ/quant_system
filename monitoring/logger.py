"""
结构化日志配置
- 控制台彩色输出 + 文件 JSON 日志（便于后续 ELK / Loki 接入）
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

from loguru import logger


def setup_logger(
    log_dir: Optional[Path] = None,
    console_level: str = "INFO",
    file_level: str = "DEBUG",
    rotation: str = "100 MB",
    retention: str = "30 days",
) -> None:
    """
    配置全局 logger：
      - 控制台彩色输出
      - 文件 JSON 格式日志（便于 grep / 解析）
    """
    logger.remove()  # 清除默认 handler

    # 控制台
    logger.add(
        sys.stderr,
        level=console_level,
        format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
               "<level>{level: <8}</level> | "
               "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> | "
               "<level>{message}</level>",
        colorize=True,
    )

    # 文件日志
    if log_dir is not None:
        log_dir = Path(log_dir)
        log_dir.mkdir(parents=True, exist_ok=True)

        # 普通文本日志
        logger.add(
            log_dir / "app.log",
            level=file_level,
            rotation=rotation,
            retention=retention,
            encoding="utf-8",
            enqueue=True,  # 多线程安全
        )

        # 结构化 JSON 日志（用于聚合分析）
        logger.add(
            log_dir / "structured.jsonl",
            level=file_level,
            rotation=rotation,
            retention=retention,
            serialize=True,
            enqueue=True,
        )
