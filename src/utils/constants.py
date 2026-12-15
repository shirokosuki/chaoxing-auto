# -*- coding: utf-8 -*-
"""全局常量。路径类常量由 src.utils.paths 解析（打包后随 exe 走）。"""
from src.utils.paths import (
    CONFIG_PATH, COURSES_PATH, DATA_DIR, DB_PATH, LOG_DIR,
    PLUGIN_DIR, SELECTION_PATH,
)

APP_NAME = "学习通自动作业助手"
APP_VERSION = "1.3.6"
ORG_NAME = "ChaoxingAuto"

DATA_DIR = str(DATA_DIR)
LOG_DIR = str(LOG_DIR)
PLUGIN_DIR = str(PLUGIN_DIR)
CONFIG_PATH = str(CONFIG_PATH)
DB_PATH = str(DB_PATH)
SELECTION_PATH = str(SELECTION_PATH)
COURSES_PATH = str(COURSES_PATH)

PROVIDERS = ("deepseek", "openai", "local", "ollama", "custom")

CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
