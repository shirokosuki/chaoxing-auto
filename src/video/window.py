"""仅在播放任务自己的浏览器进程内隐藏或恢复原生窗口。"""
from __future__ import annotations

import ctypes
import sys
from contextlib import suppress
from ctypes import wintypes

from playwright.sync_api import Error

from src.core.auth import is_login_page


_GW_OWNER = 4
_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x80
_SW_HIDE = 0
_SW_SHOWNOACTIVATE = 4
_ERRORS = (Error, OSError, RuntimeError, ValueError, TypeError, AttributeError, ctypes.ArgumentError)


class _Win32:
    def __init__(self):
        user = ctypes.WinDLL("user32", use_last_error=True)
        self.callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def bind(name, result, *args):
            fn = getattr(user, name)
            fn.argtypes, fn.restype = args, result
            return fn

        # HWND 在 64 位系统中不能用默认的 c_int 传递。
        self.enumerate = bind("EnumWindows", wintypes.BOOL, self.callback, wintypes.LPARAM)
        self.owner = bind("GetWindow", wintypes.HWND, wintypes.HWND, wintypes.UINT)
        self.style = bind("GetWindowLongW", wintypes.LONG, wintypes.HWND, ctypes.c_int)
        self.process = bind("GetWindowThreadProcessId", wintypes.DWORD, wintypes.HWND,
                            ctypes.POINTER(wintypes.DWORD))
        self.name = bind("GetClassNameW", ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
        self.visible = bind("IsWindowVisible", wintypes.BOOL, wintypes.HWND)
        self.display = bind("ShowWindow", wintypes.BOOL, wintypes.HWND, ctypes.c_int)

    def matches(self, hwnd, pid):
        actual = wintypes.DWORD()
        if not self.process(hwnd, ctypes.byref(actual)) or actual.value != pid:
            return False
        if self.owner(hwnd, _GW_OWNER) or self.style(hwnd, _GWL_EXSTYLE) & _WS_EX_TOOLWINDOW:
            return False
        name = ctypes.create_unicode_buffer(64)
        return bool(self.name(hwnd, name, len(name))) and name.value == "Chrome_WidgetWin_1"

    def windows(self, pid):
        handles = []

        @self.callback
        def collect(hwnd, _):
            handles.append(hwnd)
            return True

        if not self.enumerate(collect, 0):
            return []
        return [hwnd for hwnd in handles if self.matches(hwnd, pid) and self.visible(hwnd)]


class PlaybackWindow:
    """在创建 Playwright 的工作线程调用。无法确认唯一归属时保持窗口原样。"""

    def __init__(self, browser):
        self._browser = browser
        self._api = None
        self._pid = None
        self._hidden = set()

    def _connect(self):
        if sys.platform != "win32" or not self._browser.is_connected():
            return False
        if self._api is None:
            self._api = _Win32()
        if self._pid is None:
            session = self._browser.new_browser_cdp_session()
            try:
                rows = session.send("SystemInfo.getProcessInfo").get("processInfo", [])
                pids = [row.get("id") for row in rows if row.get("type") == "browser"]
                if len(pids) != 1 or type(pids[0]) is not int or pids[0] <= 0:
                    return False
                self._pid = pids[0]
            finally:
                with suppress(*_ERRORS):
                    session.detach()
        return True

    def hide(self) -> bool:
        try:
            if not self._connect():
                return False
            contexts = self._browser.contexts
            if len(contexts) != 1 or not contexts[0].pages:
                return False
            if any(is_login_page(p.url) for p in contexts[0].pages):
                # 播放页跳转到了登录页时，把原先由本对象隐藏的窗口还给用户。
                self.show()
                return False
            api = self._api
            self._hidden = {h for h in self._hidden if api.matches(h, self._pid) and not api.visible(h)}
            # 目录和学习详情可能位于不同的顶级窗口。只记录确实由本对象隐藏的句柄。
            ok = True
            for hwnd in api.windows(self._pid):
                if not api.matches(hwnd, self._pid) or not api.visible(hwnd):
                    continue
                if api.display(hwnd, _SW_HIDE):
                    self._hidden.add(hwnd)
                if api.visible(hwnd):
                    ok = False
            return ok and bool(self._hidden)
        except _ERRORS:
            return False

    def show(self) -> bool:
        try:
            if not self._hidden or not self._connect():
                return False
            restored = False
            for hwnd in tuple(self._hidden):
                if not self._api.matches(hwnd, self._pid):
                    self._hidden.discard(hwnd)
                    continue
                # ShowWindow 返回操作之前的可见状态，恢复后需另行核实。
                if not self._api.visible(hwnd):
                    self._api.display(hwnd, _SW_SHOWNOACTIVATE)
                if self._api.visible(hwnd):
                    self._hidden.discard(hwnd)
                    restored = True
            return restored and not self._hidden
        except _ERRORS:
            return False
