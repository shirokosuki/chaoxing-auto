"""离线实播测试。仅使用浏览器录制的短视频，不读取登录状态或课程。

python tests/test_video_media.py
python tests/test_video_media.py --browsers-path build/pw_browsers --mp4
python tests/test_video_media.py --browsers-path build/pw_browsers --full-browser
"""
import argparse
import os
import sys
import unittest
from pathlib import Path
from urllib.parse import quote

from playwright.sync_api import sync_playwright


RECORD = """async mimeType => {
    const canvas = document.createElement("canvas");
    canvas.width = 160;
    canvas.height = 90;
    const paint = canvas.getContext("2d");
    const stream = canvas.captureStream(20);
    const recorder = new MediaRecorder(stream, {mimeType});
    const chunks = [];
    let interval, timeout;
    try {
        return await new Promise((resolve, reject) => {
            recorder.ondataavailable = e => { if (e.data.size) chunks.push(e.data); };
            recorder.onerror = e => reject(e.error);
            recorder.onstop = () => {
                const reader = new FileReader();
                reader.onload = () => resolve(reader.result);
                reader.onerror = () => reject(reader.error);
                reader.readAsDataURL(new Blob(chunks, {type: mimeType.split(";")[0]}));
            };
            recorder.start();
            let frame = 0;
            interval = setInterval(() => {
                paint.fillStyle = "#143249";
                paint.fillRect(0, 0, 160, 90);
                paint.fillStyle = "#64cabc";
                paint.fillRect(4 * frame++, 20, 12, 50);
                if (frame === 36) {
                    clearInterval(interval);
                    recorder.stop();
                }
            }, 50);
            timeout = setTimeout(() => reject(Error("录制测试短片超时")), 8000);
        });
    } finally {
        clearInterval(interval);
        clearTimeout(timeout);
        stream.getTracks().forEach(track => track.stop());
    }
}"""

PAGE = """<!doctype html><meta charset="utf-8">
<video controls playsinline></video>
<button id="play" onclick="player.play()">播放</button>
<button id="pause" onclick="player.pause()">暂停</button>
<script>
const player = document.querySelector("video");
const events = [];
for (const name of ["playing", "pause", "ended"]) {
    player.addEventListener(name, () => events.push(name));
}
</script>"""


class LocalMediaTest(unittest.TestCase):
    full_browser = False
    mime_type = "video/webm;codecs=vp8"

    def test_play_pause_resume_end_and_next_page(self):
        with sync_playwright() as pw:
            # Windows 上完整 Chromium 可能声明能录制 H.264，实际输出空片段。
            # 统一由 headless shell 准备样本，单独验证目标浏览器的解码与播放。
            with pw.chromium.launch(headless=True) as recorder:
                source = recorder.new_context(offline=True, service_workers="block").new_page()
                print(f"MediaRecorder {self.mime_type}", flush=True)
                clip = source.evaluate(RECORD, self.mime_type)
                prefix = "data:" + self.mime_type.split(";")[0] + ";base64,"
                self.assertTrue(clip.startswith(prefix) and len(clip) > len(prefix), "录制样本为空或类型错误")
            channel = "chromium" if self.full_browser else None
            with pw.chromium.launch(headless=True, channel=channel) as browser:
                context = browser.new_context(offline=True, service_workers="block")
                context.route("**/*", lambda route: route.abort())
                page = context.new_page()
                page.set_default_timeout(8000)
                h264 = page.evaluate("""() => document.createElement("video").canPlayType(
                    'video/mp4; codecs="avc1.42E01E"')""")
                print(f"{channel or 'headless_shell'} {browser.version}, "
                      f"MP4/H.264 canPlayType={h264!r}", flush=True)
                for number in (1, 2):
                    with self.subTest(page=number):
                        # 完整导航至另一个文档，确保播放状态不会残留到下一页。
                        page.goto("data:text/html;charset=utf-8," + quote(PAGE + f"<title>{number}</title>"))
                        self.assertEqual(page.title(), str(number))
                        page.evaluate("src => { player.src = src; }", clip)
                        page.wait_for_function("player.readyState >= 2 || player.error !== null")
                        self.assertIsNone(page.evaluate("player.error?.message"))
                        self.assertTrue(page.evaluate(
                            "player.paused && !player.ended && player.currentTime === 0 && !events.length"))
                        page.click("#play")
                        page.wait_for_function(
                            "events.includes('playing') && !player.paused && player.currentTime >= 0.15")
                        if number == 1:
                            page.click("#pause")
                            page.wait_for_function("player.paused && !player.ended && events.includes('pause')")
                            position = page.evaluate("player.currentTime")
                            page.wait_for_timeout(250)
                            self.assertAlmostEqual(position, page.evaluate("player.currentTime"), delta=0.02)
                            page.click("#play")
                            page.wait_for_function(
                                "pos => !player.paused && player.currentTime > pos + 0.15", arg=position)
                            self.assertGreaterEqual(page.evaluate(
                                "events.filter(e => e === 'playing').length"), 2)
                        page.wait_for_function("player.ended && events.includes('ended')")
                        self.assertTrue(page.evaluate(
                            "player.paused && !player.error && player.videoWidth === 160"))
                        seconds = page.evaluate("player.currentTime")
                        self.assertGreater(seconds, 1)
                        print(f"page {number}: {seconds:.2f}s, {page.evaluate('events')}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--browsers-path", type=Path, help="指定 Playwright 浏览器所在目录")
    parser.add_argument("--full-browser", action="store_true", help="使用完整 Chromium 的无头模式")
    parser.add_argument("--mp4", action="store_true", help="录制并实播 MP4/H.264，默认 WebM/VP8")
    options, rest = parser.parse_known_args()
    if options.browsers_path:
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(options.browsers_path.resolve(strict=True))
    LocalMediaTest.full_browser = options.full_browser
    if options.mp4:
        LocalMediaTest.mime_type = "video/mp4;codecs=avc1.42E01E"
    unittest.main(argv=[sys.argv[0], *rest])
