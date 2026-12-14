# -*- mode: python ; coding: utf-8 -*-
"""Use build/build.py to create a fresh distribution under dist/release-*/."""
import os

import playwright

from PyInstaller.building.build_main import Analysis, PYZ, EXE, COLLECT
from PyInstaller.utils.hooks import collect_all

BUILD_DIR = os.path.dirname(os.path.abspath(SPEC))
PROJ_ROOT = os.path.dirname(BUILD_DIR)

# 只读资源（.qss / 图标）：经 sys._MEIPASS/src/resources 读取
datas = [(os.path.join(PROJ_ROOT, "src", "resources"), "src/resources")]
binaries = []

# Playwright 驱动：node.exe（二进制）+ JS driver 包（数据），二者必须整体打进
_playwright_dir = os.path.dirname(playwright.__file__)
_driver = os.path.join(_playwright_dir, "driver")
binaries.append((os.path.join(_driver, "node.exe"), "playwright/driver"))
datas.append((os.path.join(_driver, "package"), "playwright/driver/package"))

hiddenimports = [
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtSvg",
    "PySide6.QtWidgets",
    "colorama",
    "greenlet",
]

# 第三方包自动收集（pydantic v2 二进制、loguru、dotenv、playwright Python 侧等）
for pkg in ("pydantic", "pydantic_core", "annotated_types",
            "loguru", "dotenv", "playwright", "greenlet"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

# Playwright 浏览器内核（chromium + headless shell + ffmpeg），随 dist 一起分发，换机免重装
_pw_browsers = os.path.join(BUILD_DIR, "pw_browsers")
if os.path.isdir(_pw_browsers):
    datas.append((_pw_browsers, "pw_browsers"))
else:
    print("!! 未找到 build/pw_browsers，本次不包含浏览器内核。请先运行 python build/build.py --prepare-browsers")

a = Analysis(
    [os.path.join(PROJ_ROOT, "main.py")],
    pathex=[PROJ_ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[os.path.join(BUILD_DIR, "rthook_playwright.py")],
    excludes=["tkinter"],
    noarchive=False,
)

# Chromium 可在浏览器二进制旁生成 debug.log。不要将本机运行日志随发行包带走。
a.datas = [entry for entry in a.datas if not entry[0].lower().endswith(".log")]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="chaoxing_auto_gui",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,          # 隐藏控制台黑框
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(PROJ_ROOT, "src", "resources", "icons", "app.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name="chaoxing_auto_gui",
)
