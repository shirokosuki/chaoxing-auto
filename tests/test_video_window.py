"""不打开真实窗口。模拟 Chromium PID、Win32 句柄和窗口可见性。"""
import ctypes
from ctypes import wintypes
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.video.window import PlaybackWindow, _Win32


class PlaybackWindowTest(unittest.TestCase):
    def setUp(self):
        self.browser = Mock()
        self.browser.is_connected.return_value = True
        self.page = Mock(url="about:blank")
        self.browser.contexts = [Mock(pages=[self.page])]
        self.session = self.browser.new_browser_cdp_session.return_value
        self.session.send.return_value = {"processInfo": [
            {"id": 99, "type": "renderer"}, {"id": 11, "type": "browser"}]}
        self.windows = {1: 11, 2: 11, 3: 22, 4: 11}
        self.visible = {1, 2, 3}
        api = _Win32.__new__(_Win32)
        api.callback = lambda fn: fn
        api.enumerate = lambda cb, param: all(cb(h, param) for h in self.windows)
        api.owner = lambda *_: 0
        api.style = lambda *_: 0
        api.visible = self.visible.__contains__
        api.display = Mock(side_effect=self.display)
        api.process = self.process
        api.name = self.name
        self.api = api
        self.enterContext(patch("src.video.window._Win32", return_value=api))
        self.enterContext(patch("src.video.window.sys.platform", "win32"))
        self.controller = PlaybackWindow(self.browser)

    def display(self, handle, cmd):
        previous = handle in self.visible
        if cmd == 0:
            self.visible.discard(handle)
        elif cmd == 4:
            self.visible.add(handle)
        else:
            self.fail("不应激活或关闭其他窗口")
        return previous

    def process(self, handle, dest):
        ctypes.cast(dest, ctypes.POINTER(wintypes.DWORD))[0] = self.windows.get(handle, 0)
        return handle in self.windows

    def name(self, handle, buffer, size):
        buffer.value = "Chrome_WidgetWin_1" if handle != 5 else "Other"
        return len(buffer.value)

    def test_only_own_normal_windows_and_new_popup(self):
        self.windows.update({5: 11, 6: 11, 7: 11})
        self.visible.update([5, 6, 7])
        self.api.owner = lambda h, _: 1 if h == 6 else 0
        self.api.style = lambda h, _: 0x80 if h == 7 else 0
        self.assertTrue(self.controller.hide())
        self.assertEqual(self.visible, {3, 5, 6, 7})
        self.assertTrue(self.controller.hide())
        self.assertEqual(self.api.display.call_count, 2)
        self.windows[8] = 11
        self.visible.add(8)
        self.assertTrue(self.controller.hide())
        self.assertNotIn(8, self.visible)
        self.assertTrue(self.controller.show())
        self.assertEqual(self.visible, {1, 2, 3, 5, 6, 7, 8})
        self.assertFalse(self.controller.show())
        self.session.send.assert_called_once_with("SystemInfo.getProcessInfo")
        self.session.detach.assert_called_once()

    def test_login_stays_visible(self):
        self.assertTrue(self.controller.hide())
        self.page.url = "https://passport2.chaoxing.com/login"
        self.assertFalse(self.controller.hide())
        self.assertEqual(self.visible, {1, 2, 3})
        self.api.display.reset_mock()
        self.assertFalse(self.controller.hide())
        self.api.display.assert_not_called()

    def test_closed_or_reassigned_handles_not_touched(self):
        self.assertTrue(self.controller.hide())
        self.windows.pop(1)
        self.windows[2] = 22
        self.api.display.reset_mock()
        self.assertFalse(self.controller.show())
        self.assertFalse(self.controller.hide())
        self.api.display.assert_not_called()

    def test_errors_disconnection_and_ambiguous_process(self):
        self.session.send.side_effect = RuntimeError()
        self.assertFalse(self.controller.hide())
        self.session.detach.assert_called_once()
        self.session.send.side_effect = None
        self.session.send.return_value["processInfo"].append({"type": "browser", "id": 22})
        self.assertFalse(self.controller.hide())
        self.browser.is_connected.return_value = False
        self.assertFalse(self.controller.hide())
        self.api.display.assert_not_called()

    def test_retry_when_restore_did_not_take_effect(self):
        self.assertTrue(self.controller.hide())
        self.api.display.side_effect = None
        self.assertFalse(self.controller.show())
        self.api.display.side_effect = self.display
        self.assertTrue(self.controller.show())


if __name__ == "__main__":
    unittest.main()
