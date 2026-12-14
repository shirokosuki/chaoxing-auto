# -*- coding: utf-8 -*-
"""统一日志：loguru 输出到文件 + 控制台，并转发到 Qt 信号供 UI 实时显示。"""
from __future__ import annotations

import sys
from pathlib import Path

from loguru import logger

from src.core.signals import signals
from src.utils.paths import LOG_DIR

logger.remove()

LOG_DIR.mkdir(parents=True, exist_ok=True)

logger.add(
    LOG_DIR / "app_{time:YYYY-MM-DD}.log",
    rotation="10 MB",
    retention="7 days",
    encoding="utf-8",
    level="DEBUG",
    enqueue=True,
)
logger.add(sys.stderr, level="INFO", enqueue=True)


def _ui_sink(message) -> None:
    rec = message.record
    signals.log.emit(rec["level"].name, str(message).rstrip("\n"))


logger.add(_ui_sink, level="INFO")


def get_logger():
    return logger
