"""只用临时目录测试分享包，避免读取本机登录状态。"""
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "build"))
from build import portable_zip


class PortableZipTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "app"
        self.lib = self.folder / "_internal"
        self.lib.mkdir(parents=True)
        (self.folder / "chaoxing_auto_gui.exe").write_bytes(b"launcher")
        (self.lib / "runtime.dll").write_bytes(b"runtime")
        self.output = Path(temp.name) / "share.zip"

    def test_only_launcher_runtime_and_guide(self):
        for name in (".env", "data/auth.json", "data/chaoxing.db", "plugins/local.py",
                     "_internal/pw_browsers/debug.log", "使用说明.txt"):
            file = self.folder / name
            file.parent.mkdir(exist_ok=True)
            file.write_bytes(b"local-only")
        portable_zip(self.folder, self.output)
        with ZipFile(self.output) as archive:
            self.assertEqual(sorted(archive.namelist()), [
                "chaoxing_auto_gui/_internal/runtime.dll",
                "chaoxing_auto_gui/chaoxing_auto_gui.exe",
                "chaoxing_auto_gui/使用说明.txt",
            ])
            guide = archive.read("chaoxing_auto_gui/使用说明.txt").decode("utf-8-sig")
            self.assertIn("首次使用", guide)
            self.assertIn("chaoxing_auto_gui.exe", guide)
            self.assertNotIn("local-only", guide)

    def test_rejects_private_files_in_runtime(self):
        for name in (".env", "auth.json", "Config.JSON", "selection.json", "courses.json", "local.sqlite3"):
            with self.subTest(name=name):
                path = self.lib / name
                path.write_bytes(b"private")
                with self.assertRaises(ValueError):
                    portable_zip(self.folder, self.output)
                self.assertFalse(self.output.exists())
                path.unlink()


if __name__ == "__main__":
    unittest.main()
