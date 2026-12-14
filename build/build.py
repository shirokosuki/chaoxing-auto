"""Build a clean onedir distribution without replacing a user's working directory."""
import argparse
from datetime import datetime
import os
from pathlib import Path
import shutil
import subprocess
import sys
from zipfile import ZipFile, ZIP_DEFLATED

BUILD = Path(__file__).resolve().parent
ROOT = BUILD.parent
BROWSERS = BUILD / "pw_browsers"


def prepare_browsers():
    source = Path(os.environ["LOCALAPPDATA"]) / "ms-playwright"
    BROWSERS.mkdir(exist_ok=True)
    for pattern in ("chromium-*", "chromium_headless_shell-*", "ffmpeg-*"):
        for folder in source.glob(pattern):
            dest = BROWSERS / folder.name
            if folder.is_dir() and not dest.exists():
                shutil.copytree(folder, dest)


def portable_zip(folder, output):
    """Package the launcher, bundled dependencies and a clean first-run guide."""
    files = [folder / "chaoxing_auto_gui.exe"]
    files.extend(sorted(path for path in (folder / "_internal").rglob("*")
                        if path.is_file() and path.suffix.lower() != ".log"))
    private = {".env", "auth.json", "config.json", "courses.json", "selection.json"}
    if len(files) < 2 or any(p.name.lower() in private or p.suffix.lower() in {".db", ".sqlite", ".sqlite3"}
                             or not p.resolve().is_relative_to(folder.resolve()) for p in files):
        raise ValueError("发行包中存在异常文件，已停止压缩。")
    guide = (ROOT / "docs" / "使用说明.txt").read_text(encoding="utf-8")
    with ZipFile(output, "x", compression=ZIP_DEFLATED, compresslevel=5) as z:
        z.writestr("chaoxing_auto_gui/使用说明.txt", guide.replace("\n", "\r\n").encode("utf-8-sig"))
        for file in files:
            z.write(file, "chaoxing_auto_gui/" + file.relative_to(folder).as_posix())
    with ZipFile(output) as z:
        if z.testzip() is not None:
            raise ValueError("压缩包完整性校验失败。")


def main():
    parser = argparse.ArgumentParser(description="生成独立的 Windows 发行目录")
    parser.add_argument("--prepare-browsers", action="store_true",
                        help="从本机 Playwright 缓存中复制浏览器后打包")
    parser.add_argument("--zip", action="store_true", help="同时生成不含用户数据的便携包")
    args = parser.parse_args()
    if args.prepare_browsers:
        prepare_browsers()
    for pattern in ("chromium-*/**/chrome.exe", "chromium_headless_shell-*/**/*shell.exe"):
        if not any(BROWSERS.glob(pattern)):
            raise SystemExit("浏览器不完整。请先运行 python -m playwright install chromium，再用 --prepare-browsers 打包。")
    # Never point COLLECT --noconfirm at the active app. .env and data/ live there.
    destination = ROOT / "dist" / datetime.now().strftime("release-%Y%m%d-%H%M%S-%f")
    destination.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ, PYINSTALLER_CONFIG_DIR=str(BUILD / "pyinstaller-cache"))
    subprocess.run([sys.executable, "-m", "PyInstaller", str(BUILD / "chaoxing_auto.spec"),
                    "--distpath", str(destination), "--workpath", str(BUILD / "work")],
                   cwd=ROOT, check=True, env=env)
    print(destination / "chaoxing_auto_gui" / "chaoxing_auto_gui.exe")
    if args.zip:
        portable_zip(destination / "chaoxing_auto_gui", destination / "chaoxing_auto_gui.zip")


if __name__ == "__main__":
    main()
