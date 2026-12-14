# -*- coding: utf-8 -*-
import json
import time
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from src.utils.paths import AUTH_PATH


def launch_window(playwright, **options):
    """首选随包浏览器。某些 Windows 目录禁止其创建配置锁，改用全新 Edge/Chrome 会话。"""
    from playwright.sync_api import Error
    for channel in (None, "msedge", "chrome"):
        try:
            return playwright.chromium.launch(headless=False, channel=channel, **options)
        except Error:
            if channel == "chrome":
                raise


def is_login_page(url: str) -> bool:
    parts = urlsplit(url)
    host = parts.hostname or ""
    return (host.startswith("passport") or host.startswith("login.")
            or "login" in parts.path.lower())


def _is_landing_page(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    return (host == "chaoxing.com" or host.endswith(".chaoxing.com")) and not is_login_page(url)


def _has_live_cookie(data) -> bool:
    """本地只排除明显过期的状态。是否仍然有效由课程页面确认。"""
    cookies = data.get("cookies") if isinstance(data, dict) else None
    if not isinstance(cookies, list):
        return False
    now = time.time()
    for cookie in cookies:
        if not isinstance(cookie, dict):
            continue
        try:
            expires = float(cookie.get("expires", -1))
        except (TypeError, ValueError):
            continue
        if expires == -1 or expires > now:
            return True
    return False


class AuthManager:
    def __init__(self, storage_path: str = str(AUTH_PATH), cancelled=None):
        self.storage_path = Path(storage_path)
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        self.cancelled = cancelled

    def _is_valid(self) -> bool:
        if not self.storage_path.exists():
            return False
        try:
            data = json.loads(self.storage_path.read_text(encoding="utf-8"))
            return _has_live_cookie(data)
        except (ValueError, OSError):
            return False

    def login_interactive(self, headless: bool = False, timeout: int = 120000) -> bool:
        """使用全新浏览器上下文，只有完成登录后才替换原登录文件。"""
        from playwright.sync_api import Error, sync_playwright
        from src.core.stealth import StealthPatch

        print(f"[Auth] 正在打开学习通登录页面 (headless={headless})...")

        stealth = StealthPatch()
        with sync_playwright() as p:
            browser = (p.chromium.launch(headless=True, args=stealth.browser_args())
                       if headless else launch_window(p, args=stealth.browser_args()))
            try:
                context = browser.new_context(**stealth.new_context_kwargs())
                page = context.new_page()
                stealth.apply_init_script(page)
                login_url = "https://passport2.chaoxing.com/login?fid=&refer=https://i.mooc.chaoxing.com"
                page.goto(login_url, wait_until="domcontentloaded", timeout=timeout)
                page.wait_for_url(_is_landing_page, wait_until="domcontentloaded", timeout=timeout)
                if not _is_landing_page(page.url):
                    return False
                state = context.storage_state()
            except Error:
                return False
            finally:
                browser.close()

        if not _has_live_cookie(state):
            return False
        with NamedTemporaryFile(dir=self.storage_path.parent, delete=False) as tmp:
            temporary = Path(tmp.name)
        try:
            temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
            if self.cancelled and self.cancelled():
                return False
            temporary.replace(self.storage_path)
            return True
        finally:
            temporary.unlink(missing_ok=True)

    def get_context(self, browser):
        """Create a new browser context from saved storage state."""
        if not self._is_valid():
            raise RuntimeError("No valid login state. Please login first.")
        return browser.new_context(storage_state=str(self.storage_path))
