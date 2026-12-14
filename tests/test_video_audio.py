"""使用隔离的本地测试页面验证静音。所有网络请求均由测试夹具响应。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from playwright.sync_api import sync_playwright

from src.video.audio import PlaybackAudio


class PlaybackAudioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.addClassCleanup(cls.pw.stop)
        cls.browser = cls.pw.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.context = self.browser.new_context(offline=True, service_workers="block")
        self.addCleanup(self.context.close)
        self.context.route("**/*", self.serve)

    @staticmethod
    def serve(route):
        body = '<video></video><audio muted></audio>'
        if "course.test" in route.request.url:
            body += '<iframe src="https://player.test/video"></iframe>'
        route.fulfill(body=body, content_type="text/html")

    def check_frames(self, page, muted):
        self.assertEqual(len(page.frames), 2)
        for frame in page.frames:
            states = frame.evaluate("""() => Array.from(document.querySelectorAll('video,audio'), v => {
                v.dispatchEvent(new Event('play'));
                return v.muted;
            })""")
            self.assertEqual(states, [muted, True])

    def test_live_toggle_keeps_native_mute_and_survives_navigation(self):
        audio = PlaybackAudio(self.context, True)
        page = self.context.new_page()
        page.goto("https://course.test/one")
        self.check_frames(page, True)
        audio.set_muted(False)
        self.check_frames(page, False)
        page.goto("https://course.test/two")
        self.check_frames(page, False)
        audio.set_muted(True)
        self.check_frames(page, True)
        page.evaluate("""() => {
            const video = document.createElement('video');
            video.volume = 0.32;
            document.body.append(video);
            video.dispatchEvent(new Event('play'));
        }""")
        video = page.locator("video").last
        self.assertTrue(video.evaluate("v => v.muted"))
        audio.set_muted(False)
        self.assertEqual(video.evaluate("v => [v.muted,v.volume]"), [False, 0.32])

    def test_muting_after_start_follows_new_pages_without_affecting_other_contexts(self):
        audio = PlaybackAudio(self.context, False)
        page = self.context.new_page()
        page.goto("https://course.test/one")
        self.check_frames(page, False)
        audio.set_muted(True)
        self.check_frames(page, True)
        other = self.context.new_page()
        other.goto("https://course.test/two")
        self.check_frames(other, True)
        with self.browser.new_context(offline=True) as outside:
            outside.route("**/*", self.serve)
            independent = outside.new_page()
            independent.goto("https://course.test/outside")
            self.check_frames(independent, False)


if __name__ == "__main__":
    unittest.main()
