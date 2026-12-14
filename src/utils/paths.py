# -*- coding: utf-8 -*-
"""路径解析：区分「随 exe 走的数据目录」与「只读资源目录」（Phase 9 打包）。

约定：
- app_dir()：打包后 = exe 所在目录；开发环境 = 项目根目录。
  可写数据（config.json / chaoxing.db / auth.json / logs / plugins / .env /
  selection.json / courses.json）一律放 app_dir() 下，跟随 exe，
  不依赖 sys._MEIPASS 临时目录，防止关闭程序后数据丢失。
- resource_dir()：打包后 = sys._MEIPASS（只读资源解压目录）；开发环境 = 项目根目录。
  .qss / 图标等静态资源从 resource_dir() 读取。
"""
from __future__ import annotations

import sys
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_dir() -> Path:
    """可写数据根目录：打包后 = exe 所在绝对目录；开发 = 项目根目录。"""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return _PROJECT_ROOT


def resource_dir() -> Path:
    """只读资源根目录：打包后 = sys._MEIPASS；开发 = 项目根目录。"""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return _PROJECT_ROOT


def resource_path(*parts: str) -> Path:
    return resource_dir().joinpath(*parts)


# ---- 可写数据（随 exe 走）----
DATA_DIR: Path = app_dir() / "data"
LOG_DIR: Path = app_dir() / "logs"
PLUGIN_DIR: Path = app_dir() / "plugins"
ENV_PATH: Path = app_dir() / ".env"
AUTH_PATH: Path = DATA_DIR / "auth.json"
DB_PATH: Path = DATA_DIR / "chaoxing.db"
CONFIG_PATH: Path = DATA_DIR / "config.json"
SELECTION_PATH: Path = DATA_DIR / "selection.json"
COURSES_PATH: Path = DATA_DIR / "courses.json"
TMP_DIR: Path = app_dir() / "tmp"


def ensure_data_dirs() -> None:
    for d in (DATA_DIR, LOG_DIR, PLUGIN_DIR, TMP_DIR):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass


def setup_runtime_env() -> None:
    """把 Playwright/Chromium 临时目录重定向到 app_dir()/tmp（Phase 9 修复）。

    冻结成 exe 后，若 exe 位于低完整性（Low Mandatory Level）目录（例如 DSH 沙盒
    工作区），进程会以 Low 完整性运行，无法在 Medium 完整性的 %TEMP% 里 mkdtemp，
    Playwright Node 驱动（coreBundle.js 的 os.tmpdir()）会在启动登录窗口时抛
    EPERM。把 TMP/TEMP 指到跟随 exe 的 TMP_DIR（低完整性进程可写）即可规避，
    且不污染系统临时目录。
    """
    import os

    try:
        TMP_DIR.mkdir(parents=True, exist_ok=True)
    except OSError:
        return
    os.environ["TMP"] = os.environ["TEMP"] = str(TMP_DIR)
