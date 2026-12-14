"""学习通网页适配。只导航站点展示的入口，读取与当前媒体对应的任务标记。"""
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from typing import Callable
from urllib.parse import parse_qsl, urlsplit

from playwright.sync_api import BrowserContext, Error, Frame

from src.core.auth import is_login_page
from src.video import dom
from src.video.models import Blocked, Chapter, Item, NeedsUser, VideoQuiz


@dataclass
class _Card:
    item: Item
    frame: Frame
    index: int


def _allowed(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    return parts.scheme == "https" and (host == "chaoxing.com" or host.endswith(".chaoxing.com"))


def _id(url, *names):
    return next((v for k, v in parse_qsl(urlsplit(url).query) if k.lower() in names), "")


class ChaoxingBrowser:
    """所有 Playwright 对象仅由持有它们的工作线程访问。"""

    def __init__(self, context: BrowserContext, course: dict, checkpoint: Callable[[], None],
                 *, timeout_ms: int = 15000, window_hidden: Callable[[], bool] = lambda: False):
        self.context = context
        self.course = course
        self.checkpoint = checkpoint
        self.window_hidden = window_hidden
        self.timeout = timeout_ms
        self.home = self.page = context.new_page()
        self.current = None
        self.tab = ""
        self._routes = {}
        self._zero_counts = set()
        self._media = None
        self._target = None

    def _guard(self):
        if self.page.is_closed():
            raise NeedsUser("学习通窗口已关闭，请重新打开课程。")
        if is_login_page(self.page.url):
            raise Blocked("登录已失效，请在学习通窗口重新登录。")
        if self.page.url != "about:blank" and not _allowed(self.page.url):
            raise Blocked("已离开学习通课程，请返回原页面。")
        for field, names in (("clazzid", ("clazzid", "classid")), ("course_id", ("courseid",))):
            observed = _id(self.page.url, *names)
            if observed and self.course.get(field) and observed != str(self.course[field]):
                raise Blocked("页面已切换课程或班级，请返回原课程。")
        for frame in self.page.frames:
            if is_login_page(frame.url) and not frame.is_detached():
                raise Blocked("学习通要求重新登录，请在原窗口处理。")
            try:
                reason = frame.evaluate(dom.INTERRUPTION)
            except Error:
                continue  # 页面可能刚好在换帧
            if reason:
                raise Blocked(reason)

    def _wait(self, probe, message):
        """等待动态页面。仅重试 Playwright 的换帧错误，控制信号原样传播。"""
        deadline = time.monotonic() + self.timeout / 1000
        while True:
            self.checkpoint()
            try:
                value = probe()
                if value:
                    self._guard()
                    return value
            except Error:
                pass
            self._guard()
            if time.monotonic() >= deadline:
                raise NeedsUser(message)
            self.page.wait_for_timeout(160)

    def _catalog(self):
        for frame in self.page.frames:
            rows = frame.locator(dom.CHAPTERS).evaluate_all(dom.READ_CHAPTERS)
            if rows:
                return frame, rows

    def chapters(self) -> list[Chapter]:
        href = self.course.get("href", "")
        if not _allowed(href):
            raise NeedsUser("没有可用的学习通课程入口，请重新同步课程。")
        self.checkpoint()
        if self.home.is_closed():
            self.home = self.context.new_page()
        self.page = self.home
        self.current = None
        try:
            self.page.goto(href, wait_until="domcontentloaded", timeout=self.timeout)
            self._guard()
            if not self._catalog():
                tab = self.page.locator('li[dataname="zj"], a[title="章节"]').first
                self._wait(tab.is_visible, "课程页中未找到「章节」入口。")
                tab.click(timeout=3000)
            _, rows = self._wait(self._catalog, "未识别章节目录，请检查课程是否开放。")
        except Error as exc:
            self._guard()
            raise NeedsUser("打开学习通章节目录失败，请重新同步课程。") from exc
        by_id = {}
        self._zero_counts = {row.get("key") for row in rows if row["zero"]}
        for row in rows:
            key = row.get("key")
            if not key:
                raise NeedsUser("部分小节缺少标识，暂时无法确认完整目录。")
            by_id.setdefault(key, Chapter(key, row["title"] or "未命名小节", row["locked"]))
        return list(by_id.values())

    def _find_chapter(self, key):
        catalog = self._catalog()
        if catalog:
            frame, rows = catalog
            for row in rows:
                if row.get("key") == key:
                    return frame, row

    def _active(self):
        # studentstudy 的右侧目录可能只更改选中状态，外层 URL 仍然是第一节。
        active = self.page.locator('.posCatalog_active[id^="cur"]')
        if active.count() == 1:
            return (active.first.get_attribute("id", timeout=1000) or "")[3:]
        return ""

    def _content(self):
        """学习详情通常在 #iframe 下，部分版本直接在本页面展示卡片。"""
        # 正文也可能嵌入文档、播放器或同名 iframe。优先定位当前学习卡片。
        cards = [f for f in self.page.frames if "/knowledge/cards" in urlsplit(f.url).path]
        if len(cards) == 1:
            return cards[0]
        if len(cards) > 1:
            visible = [f for f in cards if f == self.page.main_frame or f.frame_element().is_visible()]
            return visible[0] if len(visible) == 1 else None
        for parent in self.page.frames:
            iframe = parent.query_selector('iframe#iframe, iframe[name="iframe"], iframe[src*="/knowledge/cards"]')
            if iframe:
                target = iframe.content_frame()
                if not target or target.url == "about:blank":
                    return None
                return target
        for frame in self.page.frames:
            if frame.query_selector('.ans-attach-ct, .ans-job-icon, [data-jobid], .ans-cc, .ans-job-video'):
                return frame

    def _settle(self, chapter: Chapter, previous=None, pages=None):
        """等待新课件就绪。页面已经切换高亮但播放器仍是旧课件时不能沿用旧状态。"""
        def ready():
            if pages is not None:
                created = [p for p in self.context.pages if p not in pages and not p.is_closed()]
                if len(created) > 1:
                    raise NeedsUser("打开了多个页面，无法确认学习窗口。")
                if created:
                    self.page = created[0]
            content = self._content()
            if content is None:
                return
            if previous and (pages is None or self.page in pages):
                try:
                    if previous.evaluate("node => node.isConnected"):
                        return
                except Error:
                    pass
            kid = _id(content.url, "knowledgeid", "chapterid") if content != self.page.main_frame else ""
            active = self._active()
            if (kid and kid != chapter.key) or (active and active != chapter.key):
                return
            return content
        self._wait(ready, "小节内容未加载，无法核实视频任务点。")

    def _old_content(self):
        frame = self._content()
        if frame:
            return (frame.query_selector('.ans-attach-ct, .ans-job-icon, [data-jobid], .ans-job-video')
                    or frame.query_selector('.ans-cc'))

    def _enter(self, chapter: Chapter, *, refresh=False):
        if chapter.locked:
            raise NeedsUser("小节尚未开放。")
        self._guard()
        if self.current == chapter.key and not refresh and self._active() in ("", chapter.key) and self._content():
            return
        self.pause()
        self._media = None
        if self.current == chapter.key and refresh:
            self.current = None
            self.page.reload(wait_until="domcontentloaded", timeout=self.timeout)
            self._guard()
            active = self._active() or _id(self.page.url, "chapterid", "knowledgeid")
            if active == chapter.key:
                self._settle(chapter)
                self.current = chapter.key
                self.tab = ""
                return

        self.current = None
        self.tab = ""
        target = self._find_chapter(chapter.key)
        if not target:
            # 窗口内没有目录时返回原课程页，不拼装或缓存带签名的学习链接。
            if self.page != self.home:
                self.page.close()
                self.page = self.home
            if not self._find_chapter(chapter.key):
                self.chapters()
            target = self._find_chapter(chapter.key)
        if not target:
            raise NeedsUser("小节已变更，请重新同步课程。")
        frame, row = target
        if row["locked"]:
            raise NeedsUser("小节尚未开放。")
        if not (row["current"] and self._content()):
            node = frame.locator(dom.CHAPTERS).nth(row["index"])
            link = node.locator('.posCatalog_name, .chapter_name, a[title]').first
            if not node.is_visible():
                toggle = node.locator('xpath=ancestor::*[contains(@class,"chapter_unit")][1]').locator(
                    '.chapter_Thats_bnt, [aria-expanded="false"]').first
                if toggle.is_visible():
                    toggle.click(timeout=2500)
            old = self._old_content()
            before = list(self.context.pages)
            (link if link.is_visible() else node).click(timeout=3500)
            self._settle(chapter, old, before)
        self.current = chapter.key

    def _tabs(self):
        for frame in self.page.frames:
            tabs = frame.evaluate(dom.READ_TABS)
            if tabs:
                return frame, tabs
        return self.page.main_frame, []

    def _select_tab(self, chapter: Chapter, key: str) -> bool:
        if not key:
            return False
        frame, tabs = self._tabs()
        selected = next((t["id"] for t in tabs if t["selected"]), "")
        changed = key != (selected or self.tab or (tabs[0]["id"] if tabs else ""))
        if changed:
            self.pause()
            self._media = None
            old = self._old_content()
            frame.locator("#" + key).click(timeout=3000)
            self._settle(chapter, old)
        self.tab = key
        return changed

    def _cards(self, *, settle=True) -> list[_Card]:
        previous, changed = None, 0.0

        def sample():
            nonlocal previous, changed
            frame = self._content()
            if not frame:
                return
            rows = frame.evaluate(dom.READ_TASKS)
            if not rows and not frame.evaluate(dom.EMPTY_CONTENT, self.current in self._zero_counts):
                previous = None
                return
            if rows != previous:
                previous, changed = rows, time.monotonic()
            # 无任务的结论比有明确标记的结论多等一段时间，避免把延迟加载判空。
            stable = 0.45 if rows else (0.8 if self.current in self._zero_counts else 1.5)
            if settle and time.monotonic() - changed < stable:
                return
            return frame, rows

        result = self._wait(sample, "课件未加载完整，请稍后核实。") if settle else sample()
        if not result:
            return []
        frame, rows = result
        cards = []
        for ordinal, row in enumerate(rows, 1):
            kind = row["kind"]
            if row["multiple"] or (kind == "video" and (not row["key"] or row["index"] < 0)):
                kind = "unknown"
            identity = row["key"] or f"unknown:{ordinal}"
            digest = hashlib.sha256(identity.encode()).hexdigest()[:24]
            key = f"{self.tab}:{digest}"
            tag = {"video": "视频", "other": "其他任务", "unknown": "待核实任务"}[kind]
            name = row["name"] or f"{tag} {ordinal}"
            cards.append(_Card(Item(key, name[:160], kind, row["passed"]), frame, row["index"]))
        return cards

    def items(self, chapter: Chapter) -> list[Item]:
        self.checkpoint()
        try:
            self._enter(chapter)
            _, tabs = self._tabs()
            found = {}
            for tab in [t["id"] for t in tabs] or [""]:
                self.checkpoint()
                self._select_tab(chapter, tab)
                for card in self._cards():
                    item = card.item
                    if item.key in found:
                        raise NeedsUser("小节内存在重复任务标记，请人工核实。")
                    found[item.key] = item
                    self._routes[(chapter.key, item.key)] = tab
            return list(found.values())
        except Error as exc:
            self._guard()
            raise NeedsUser("小节无法正常打开，已保留待核实记录。") from exc

    def _find(self, chapter, item, refresh=False):
        route = self._routes.get((chapter.key, item.key))
        if route is None:
            raise NeedsUser("未找到当前视频所属卡片，请重新核对小节。")
        reenter = self.current != chapter.key
        self._enter(chapter, refresh=refresh)
        switched = self._select_tab(chapter, route)
        # 页签已选中时内容可能还在加载，不把旧页签的标记当作本视频的状态。
        matches = [card for card in self._cards(settle=refresh or reenter or switched)
                   if card.item.key == item.key]
        return matches[0] if len(matches) == 1 else None

    def passed(self, chapter: Chapter, item: Item, refresh=False):
        self.checkpoint()
        try:
            card = self._find(chapter, item, refresh)
            return card.item.passed if card and card.item.kind == "video" else None
        except Error:
            self._guard()
            return None

    def _player(self, card):
        # 其他卡片延迟插入可能改变 iframe 的序号。每次加载前都重新核对任务。
        matches = [c for c in self._cards(settle=False) if c.item.key == card.item.key]
        if len(matches) != 1 or matches[0].item.kind != "video":
            return
        card = matches[0]
        node = card.frame.locator("iframe, video").nth(card.index).element_handle(timeout=1500)
        if not node:
            return
        if node.evaluate('el => el.tagName === "VIDEO"'):
            return node
        node.scroll_into_view_if_needed(timeout=1500)
        child = node.content_frame()
        if child:
            videos = [media for f in (child, *child.child_frames) for media in f.query_selector_all("video")]
            if len(videos) == 1:
                return videos[0]

    def play(self, chapter: Chapter, item: Item):
        self.checkpoint()
        try:
            card = self._find(chapter, item)
            if not card or card.item.kind != "video":
                raise NeedsUser("视频位置已变更，无法确认当前任务。")
            self.pause()
            self._target = chapter, item
            self._media = self._wait(lambda: self._player(card), "播放器未加载，暂时无法播放。")
            self._click_play()
        except Error as exc:
            self._guard()
            raise NeedsUser("播放控件不可用，请在学习通中检查。") from exc

    def _click_play(self):
        media = self._media
        media.scroll_into_view_if_needed(timeout=3000)
        state = self._state()
        if not state["paused"] and not state["ended"]:
            return
        root = media.query_selector('xpath=ancestor::*[contains(concat(" ",normalize-space(@class)," ")," video-js ")][1]')
        target = media
        if root:
            root.hover(timeout=2000)
            for selector in ('.vjs-big-play-button', '.vjs-play-control', 'button[aria-label="播放"]'):
                button = root.query_selector(selector)
                if button and button.is_visible():
                    target = button
                    break
        target.click(timeout=3000)
        # 播放按钮可能异步展开播放器。只等首次启动，不擅自恢复用户暂停。
        for _ in range(10):
            if media.evaluate("v => !v.paused || v.ended || v.error !== null"):
                break
            self.page.wait_for_timeout(100)

    def _state(self):
        if self._media is None:
            raise NeedsUser("当前没有已定位的视频。")
        self._guard()
        try:
            state = self._media.evaluate(dom.VIDEO_STATE)
        except Error as exc:
            self._guard()
            raise NeedsUser("播放器已关闭，请重新进入本节。") from exc
        if state["quiz"]:
            raise VideoQuiz("视频出现弹题，请本人处理。")
        if state["error"]:
            raise NeedsUser("浏览器无法播放此视频，请检查网络或视频格式。")
        return state

    def poll(self):
        state = self._state()
        state["background"] = state["hidden"] or self.window_hidden()
        return state

    def pause(self):
        if self._media is not None:
            try:
                self._media.evaluate("v => v.pause()")
            except Error:
                pass

    def resume(self):
        if not self._target:
            return
        try:
            if self._media and self._media.evaluate("v => v.isConnected"):
                self._click_play()
                return
        except Error:
            self._guard()
        self.current = None
        self.play(*self._target)

    def show(self):
        if not self.page.is_closed():
            self.page.bring_to_front()
