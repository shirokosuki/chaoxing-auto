"""Windows 手动集成验收。运行此脚本会短暂显示一个完全离线的播放窗口。"""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from playwright.sync_api import sync_playwright
from src.core.engine import AutomationEngine
from src.video.browser import ChaoxingBrowser
from test_video_media import RECORD, PAGE


@unittest.skipUnless(sys.platform == "win32", "需要 Windows 桌面")
class PlaybackDesktopTest(unittest.TestCase):
    def test_hide_play_show_mute_and_new_window(self):
        with sync_playwright() as pw:
            with pw.chromium.launch(headless=True) as recorder:
                source = recorder.new_context(offline=True).new_page()
                clip = source.evaluate(RECORD, "video/mp4;codecs=avc1.42E01E")
        auth = Mock()
        auth.get_context.side_effect = lambda browser: browser.new_context(
            offline=True, service_workers="block")
        engine = AutomationEngine(auth=auth)
        plugin = engine.video
        engine._begin(video=True)
        self.addCleanup(engine._on_job_finished)
        self.addCleanup(plugin.cleanup)
        plugin._open(visible=True, hidden=True, muted=True)
        window = plugin.window
        # 对齐实际流程，选课后释放首个窗口，再创建学习详情页。
        catalog = plugin.context.new_page()
        catalog.wait_for_timeout(400)
        plugin.checkpoint()
        self.assertTrue(window._hidden)
        catalog.close()
        plugin.web = ChaoxingBrowser(plugin.context, {}, plugin.checkpoint)
        page = plugin.web.page
        page.goto("data:text/html;charset=utf-8," + quote(PAGE))
        page.set_default_timeout(8000)
        page.evaluate("src => { player.src = src; }", clip)
        page.wait_for_function("player.readyState >= 2")
        page.click("#play")
        page.wait_for_function("player.currentTime > 0.2")
        plugin.checkpoint()
        handles = set(window._hidden)
        self.assertTrue(handles)
        self.assertTrue(all(not window._api.visible(h) for h in handles))
        self.assertTrue(page.evaluate("player.muted && !player.paused"))
        engine.video_show()
        plugin.checkpoint()
        page.wait_for_timeout(250)
        self.assertTrue(any(window._api.visible(h) for h in handles))
        self.assertTrue(page.evaluate("player.muted"))
        engine.video_set_muted(False)
        engine.video_set_hidden(True)
        plugin.checkpoint()
        self.assertFalse(page.evaluate("player.muted"))
        self.assertTrue(all(not window._api.visible(h) for h in handles))
        engine.video_set_muted(True)
        plugin.checkpoint()
        page.wait_for_function("player.ended")
        self.assertTrue(page.evaluate("player.muted"))


if __name__ == "__main__":
    unittest.main()
