# -*- coding: utf-8 -*-
"""PyInstaller 运行时钩子：把 Playwright 浏览器内核指向打包后的 pw_browsers 目录。

打包后无需在目标机执行 playwright install 即可启动 Chromium。
"""
import os
import sys


def _apply():
    base = getattr(sys, "_MEIPASS", None)
    if not base:
        return
    pw_browsers = os.path.join(base, "pw_browsers")
    if os.path.isdir(pw_browsers):
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", pw_browsers)


_apply()
