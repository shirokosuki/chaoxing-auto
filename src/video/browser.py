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
from src.video.bbs import bbs_resource, chapter_card
from src.video.models import Blocked, Chapter, Item, NeedsUser, VideoQuiz, task_resource
from src.video.video_quiz import answer_popup


_TASK_NAMES = {
    "video": "视频", "ordinary": "普通视频", "quiz": "章节测验", "discussion": "章节讨论",
    "document": "文档", "reading": "阅读", "audio": "音频", "homework": "作业",
    "exam": "考试", "other": "其他任务", "unknown": "待核实任务",
}


def _item_key(tab, identity):
    return f"{tab}:" + hashlib.sha256(identity.encode()).hexdigest()[:24]


@dataclass
class _Card:
    item: Item
    frame: Frame
    index: int
    route: str
    quiz_frame: Frame | None = None
    bbs_frame: Frame | None = None


def _frames(frame):
    """只从已定位的附件向下展开，避免误操作相邻卡片和第三方页面。"""
    if frame and not frame.is_detached() and (_allowed(frame.url) or frame.url == "about:srcdoc"):
        yield frame
        for child in frame.child_frames:
            yield from _frames(child)


def _allowed(url):
    parts = urlsplit(url)
    host = parts.hostname or ""
    return parts.scheme == "https" and (host == "chaoxing.com" or host.endswith(".chaoxing.com"))


def _id(url, *names):
    return next((v for k, v in parse_qsl(urlsplit(url).query) if k.lower() in names), "")


def _visible_frames(frame):
    visible = set()
    for child in _frames(frame):
        if (child == frame or child.parent_frame in visible) and child.frame_element().is_visible():
            visible.add(child)
            yield child


def _inspect_bbs(frame, row, course, section):
    """沿当前附件核实唯一讨论卡，锁定教学班、小节、附件及实际详情地址。"""
    if not row["bbsMid"] or not row["workTitle"] or row["fixed"] in ("exam", "homework"):
        return
    target = frame.query_selector(row["route"])
    root = target.content_frame() if target else None
    if not root or not urlsplit(root.url).path.endswith("/ananas/modules/insertbbs/index.html"):
        return
    matches = []
    for child in _visible_frames(root):
        params = chapter_card(child.url, course, section, row["bbsMid"])
        if not params:
            continue
        card = child.evaluate("""() => {
            const cards = [...document.querySelectorAll('#topicMainDiv.PublicCardBox')].filter(
                el => el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden');
            if (cards.length !== 1) return null;
            const titles = cards[0].querySelectorAll('.cardRightTit');
            if (titles.length !== 1 || !titles[0].getClientRects().length) return null;
            return {title:titles[0].innerText.trim(), url:cards[0].getAttribute('data') || ''};
        }""")
        if card and card["title"] == row["workTitle"]:
            matches.append((child, bbs_resource(card["url"], course), params.get("isjob")))
    if len(matches) != 1 or not matches[0][1]:
        return
    child, resource, job = matches[0]
    row.update(kind="discussion", fixed="", name=row["workTitle"], bbsFrame=child,
               bbsResource=resource, bbsOptional=job in ("false", "0"))


def _inspect_attachment(frame, row, quiz_tab=False):
    """学习通的章节测验也可能使用 doHomeWorkNew。沿当前附件核对入口和题目。"""
    target = frame.query_selector(row["route"])
    if not target:
        return False
    data = {f: f.evaluate(dom.READ_ATTACHMENT) for f in _visible_frames(target.content_frame())}
    blocked = {row["hints"]["veto"], *(h["veto"] for h in data.values())}
    blocked.discard("")
    if blocked:
        row["kind"], row["fixed"] = "other", "exam" if "exam" in blocked else "homework"
        return row["marked"]

    # 某个兄弟 iframe 中的「章节测验」标题不能证明当前作答区域也属于测验。
    questions = [f for f, h in data.items() if h["questions"]]
    # 交卷后题目区可能消失。只接受当前测验自己的明确回执和双重核实的卷号。
    forms = questions or [f for f, h in data.items() if h["receipt"] and h["quiz"] and h["verifiedId"]]
    form = forms[0] if len(forms) == 1 else None
    reviews = [f for f, h in data.items() if h["review"]]
    if reviews:
        if (reviews != [form] or not data[form]["quiz"] or not data[form]["verifiedId"]
                or not data[form]["reviewAttempt"]):
            row.update(kind="other", fixed="", loadingWork=True)
            return row["marked"]
        row["review"] = True
    hints = [row["hints"]]
    if form:
        child = form
        while child in data:
            hints.append(data[child])
            child = child.parent_frame
    else:
        hints.extend(data.values())
    anchored = any(h.get("workModule") for h in hints)
    module = row["workModule"] or anchored
    shared = any(h.get("shared") for h in hints)
    weak = any(h["weak"] for h in hints)
    explicit = any(h["quiz"] for h in hints)
    exercise = any(h["exercise"] for h in hints)
    quiz = explicit or (module and len(questions) == 1 and (quiz_tab or exercise))
    found = {h["media"] for h in data.values()}
    ids = set(row["workIds"])
    for h in hints:
        ids.update(h.get("workIds", ()))
    # 工作模块外层 data.workid 可能是 32 位课件标识，内层页面使用另一套数字卷号。
    # 仅接受作答页地址和隐藏字段一致的数字编号，其他冲突不替用户选择。
    if (form and anchored and data[form]["shared"] and data[form]["quiz"]
            and data[form]["verifiedId"] in ids):
        ids.discard(row["workToken"])
    if quiz and len(forms) <= 1 and len(ids) <= 1 and (not shared or anchored):
        row["kind"], row["fixed"] = "quiz", ""
        row["name"] = row["workTitle"] or row["name"]
        # 课件 objectid 不能用作测验 ID。只接收当前作答区域及其父框架中一致的编号。
        row["resource"] = next(iter(ids), "")
        if module and form:
            row["quizFrame"] = form
    elif quiz and anchored:
        row["kind"], row["fixed"] = "other", ""
    elif shared or weak:
        row["kind"], row["fixed"] = "other", "homework"
    elif "discussion" in found:
        row["kind"], row["resource"] = "discussion", ""
    elif row["kind"] == "unknown" and "video" in found:
        row["kind"] = "video" if row["marked"] else "ordinary"
    elif "audio" in found:
        row["kind"], row["fixed"] = "other", "audio"
    elif row["kind"] == "quiz":
        row["kind"] = "other"
    if module and not forms and not explicit:
        row["loadingWork"] = True
    if row["kind"] in ("other", "unknown") and not row["marked"]:
        return False
    return True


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
        self.quiz_handler = self.before_quiz_submit = None
        self.popup_history = set()
        self._answering_quiz = False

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
            if frame.query_selector('.ans-attach-ct, .ans-job-icon, [data-jobid], .ans-cc, .ans-job-video, '
                                    '.ans-discussion, .ans-discuss, .ans-topic, .ans-quiz, .ans-work, '
                                    '[data-work-id], [data-quiz-id], iframe[module], .video-js, video'):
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
                    if previous.owner_frame() == content and previous.is_visible():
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
            return (frame.query_selector(':is(.ans-attach-ct, .ans-job-icon, [data-jobid], .ans-job-video, '
                                         '.ans-discussion, .ans-discuss, .ans-topic, .ans-quiz, .ans-work, '
                                         '[data-work-id], [data-quiz-id], iframe[module], video):visible')
                    or frame.query_selector('.ans-cc:visible'))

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
            frame.locator(f'[id="{key}"]').click(timeout=3000)
            self._settle(chapter, old)
        self.tab = key
        return changed

    def _cards(self, *, settle=True) -> list[_Card]:
        previous, changed = None, 0.0
        quiz_tab = self.tab and any(t["id"] == self.tab and t["quiz"] for t in self._tabs()[1])
        scrolled = set()

        def sample():
            nonlocal previous, changed
            frame = self._content()
            if not frame:
                return
            rows = []
            for row in frame.evaluate(dom.READ_TASKS):
                if row["bbs"]:
                    _inspect_bbs(frame, row, self.course, self.current)
                    if not row.get("bbsFrame"):
                        row["loadingWork"] = True
                        if settle and row["route"] not in scrolled:
                            scrolled.add(row["route"])
                            frame.locator(row["route"]).scroll_into_view_if_needed(timeout=1000)
                if row["inspect"]:
                    include = _inspect_attachment(frame, row, quiz_tab)
                    if settle and row.get("loadingWork") and row["route"] not in scrolled:
                        # 同节多份测验时，末尾的题目可能要进入可视区才开始加载。
                        scrolled.add(row["route"])
                        frame.locator(row["route"]).scroll_into_view_if_needed(timeout=1000)
                    if not include:
                        continue
                rows.append(row)
            if not rows and not frame.evaluate(dom.EMPTY_CONTENT, self.current in self._zero_counts):
                previous = None
                return
            if rows != previous:
                previous, changed = rows, time.monotonic()
            # 无任务的结论比有明确标记的结论多等一段时间，避免把延迟加载判空。
            stable = 0.45 if rows else (1.2 if self.current in self._zero_counts else 1.5)
            if any(r["kind"] in ("ordinary", "unknown") or r["inspect"] for r in rows):
                stable = 0.95
            if any(r.get("loadingWork") for r in rows):
                stable = max(stable, min(3.0, self.timeout / 1000 * 0.75))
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
            if row["multiple"] or (kind in ("video", "ordinary") and (not row["key"] or row["index"] < 0)):
                kind = "unknown"
            identity = row["key"] or f"unknown:{ordinal}"
            if kind in ("ordinary", "quiz", "discussion") and sum(e["key"] == identity for e in rows) > 1:
                identity += ":" + row["route"]
            key = _item_key(self.tab, identity)
            subtype = (row["fixed"] or "other") if kind == "other" else kind
            name = row["name"] or f"{_TASK_NAMES[subtype]} {ordinal}"
            resource = task_resource(kind, row["resource"]) if kind in ("ordinary", "quiz", "discussion") else ""
            bbs = bool(row.get("bbsFrame") and kind == "discussion")
            aliases = ()
            if bbs:
                resource = row["bbsResource"]
                if row["bbsLegacy"] and row.get("bbsOptional"):
                    # 这两个编号仅供识别一对旧提示，不能作为点击或发表的目标。
                    aliases = (_item_key(self.tab, f"unknown:{ordinal}"),
                               _item_key(self.tab, "unknown:" + row["route"]))
            # 1.2.3 仅有附件 objectid 时曾直接使用它生成键。只允许唯一编号
            # 对应旧记录，不用 iframe 序号、DOM 路径或同名标题猜测。
            legacy = row["legacy"]
            alias = ""
            if (not row["bbs"] and legacy and legacy != identity and not row["multiple"]
                    and sum(legacy in (r["key"], r["legacy"]) for r in rows) == 1):
                alias = _item_key(self.tab, legacy)
            item = Item(key, name[:160], kind, row["passed"], resource, subtype, alias,
                        review=bool(row.get("review") and kind == "quiz"), bbs=bbs,
                        bbs_optional=bool(row.get("bbsOptional")), bbs_aliases=aliases)
            cards.append(_Card(item, frame, row["index"], row["route"], row.get("quizFrame"), row.get("bbsFrame")))
        return cards

    def items(self, chapter: Chapter, *, tabs_for: set[str] | None = None) -> list[Item]:
        """有旧任务页签编号时只读取指定页签，不按顺序推测缺失的入口。"""
        self.checkpoint()
        try:
            self._enter(chapter)
            _, tabs = self._tabs()
            found = {}
            targets = [t["id"] for t in tabs] or [""]
            if tabs_for is not None:
                targets = [tab for tab in targets if tab and tab in tabs_for]
            for tab in targets:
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

    def guard_task(self, chapter: Chapter, item: Item):
        """核对已经打开的章节入口，不重新点击会触发写入的页面。"""
        self.checkpoint()
        self._guard()
        route = self._routes.get((chapter.key, item.key))
        content = self._content()
        kid = _id(content.url, "chapterid", "knowledgeid") if content and content != self.page.main_frame else ""
        active = self._active() or kid or _id(self.page.url, "chapterid", "knowledgeid")
        if (route is None or self.current != chapter.key or self.tab != route
                or active not in ("", chapter.key)):
            raise NeedsUser("所在章节或任务已变化，请重新核对。")
        if route:
            _, tabs = self._tabs()
            if any(t["selected"] and t["id"] != route for t in tabs):
                raise NeedsUser("当前页签已变化，已停止处理原任务。")
        if content and content != self.page.main_frame:
            if content.url != "about:srcdoc" and not _allowed(content.url):
                raise NeedsUser("章节内容已离开学习通，已停止操作。")
            if kid and kid != chapter.key:
                raise NeedsUser("章节内容已切换，已停止处理原任务。")

    def is_chapter_quiz(self, chapter: Chapter, item: Item, frame: Frame) -> bool:
        """复核共享作答页面的归属。只读当前页，不切换页签或重新打开任务。"""
        if (item.kind != "quiz" or self.current != chapter.key or frame.is_detached()
                or self._routes.get((chapter.key, item.key)) != self.tab):
            return False
        cards = [card for card in self._cards(settle=False) if card.item.key == item.key]
        return len(cards) == 1 and cards[0].quiz_frame == frame and cards[0].item.resource == item.resource

    def task_root(self, chapter: Chapter, item: Item):
        """重新定位内联入口或独立的测验/话题 Frame，绝不退回整页查找。"""
        if item.kind not in ("quiz", "discussion"):
            raise NeedsUser("当前项目不是章节测验或讨论。")
        card = self._find(chapter, item)
        if not card or card.item.kind != item.kind or card.item.resource != item.resource:
            raise NeedsUser("任务入口已变化，请重新核对。")
        self.guard_task(chapter, item)
        if item.bbs:
            if (not card.bbs_frame or card.bbs_frame.is_detached() or card.item.title != item.title
                    or card.item.bbs_optional != item.bbs_optional):
                raise NeedsUser("内嵌讨论入口已变化，请重新核对。")
            return card.bbs_frame
        locator = card.frame.locator(card.route)
        if not locator.evaluate("el => el.tagName === 'IFRAME'", timeout=1500):
            return locator
        locator.scroll_into_view_if_needed(timeout=1500)

        def content():
            target = locator.element_handle(timeout=1000)
            frames = list(_visible_frames(target.content_frame())) if target else []
            if not frames:
                return
            selector = (dom.QUESTIONS
                        if item.kind == "quiz" else ".ans-topic, .ans-discuss, .ans-discussion, [data-topic-id]")
            preferred = [f for f in frames if f.query_selector(f":is({selector}):visible")]
            if len(preferred) > 1:
                raise NeedsUser("附件中存在多个作答区域，请本人核对。")
            if not preferred and item.kind == "quiz" and card.quiz_frame in frames:
                preferred = [card.quiz_frame]
            if not preferred and len(frames) != 1:
                return
            chosen = preferred[0] if preferred else frames[0]
            if chosen.evaluate("!!document.body && document.readyState !== 'loading' && "
                               "(!!document.body.innerText.trim() || !!document.querySelector('textarea, input'))"):
                return chosen
        return self._wait(content, "未能读取章节测验或讨论内容。")

    def _player(self, item):
        # 其他卡片延迟插入可能改变 iframe 的序号。每次加载前都重新核对任务。
        matches = [c for c in self._cards(settle=False) if c.item.key == item.key]
        if (len(matches) != 1 or matches[0].item.kind != item.kind
                or matches[0].item.resource != item.resource):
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
            videos = [media for f in _frames(child) for media in f.query_selector_all("video")]
            if len(videos) == 1:
                return videos[0]

    def play(self, chapter: Chapter, item: Item):
        self.checkpoint()
        try:
            card = self._find(chapter, item)
            if (not card or card.item.kind not in ("video", "ordinary")
                    or item.kind != card.item.kind or item.resource != card.item.resource):
                raise NeedsUser("视频位置已变更，无法确认当前任务。")
            self.pause()
            self._target = chapter, item
            self._media = self._wait(lambda: self._player(item), "播放器未加载，暂时无法播放。")
            self._click_play()
        except Error as exc:
            self._guard()
            raise NeedsUser("播放控件不可用，请在学习通中检查。") from exc

    def resume_after_quiz(self):
        """仅恢复暂停前的原播放器，不重新进入章节或再次触发弹题作答。"""
        if not self._target or self._media is None:
            raise NeedsUser("原播放器已关闭，请重新选择视频。")
        chapter, item = self._target
        try:
            self.guard_task(chapter, item)
            current = self._player(item)
            if not current or not self._media.evaluate("(v, other) => v.isConnected && v === other", current):
                raise NeedsUser("原播放器已变化，请重新选择视频。")
            self._click_play(after_quiz=True)
        except Error as exc:
            self._guard()
            raise NeedsUser("无法恢复原播放器，请重新选择视频。") from exc

    def _click_play(self, *, after_quiz=False):
        media = self._media
        media.scroll_into_view_if_needed(timeout=3000)
        if after_quiz:
            state = media.evaluate(dom.VIDEO_STATE)
            if state["quiz"]:
                raise VideoQuiz("弹题或答题结果仍在显示，请在播放窗口处理。")
            if state["error"]:
                raise NeedsUser("浏览器无法播放此视频，请检查网络或视频格式。")
            if state["ended"]:
                return
        else:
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
            if self.quiz_handler is None:
                raise VideoQuiz("视频出现弹题，请本人处理。")
            chapter, item = self._target

            def verify():
                if self.before_quiz_submit is not None:
                    self.before_quiz_submit()
                self.guard_task(chapter, item)
                current = self._player(item)
                if not current or not self._media.evaluate("(video, other) => video === other", current):
                    raise VideoQuiz("弹题所属视频已变化，未提交。")

            self._answering_quiz = True
            try:
                self.guard_task(chapter, item)
                state = answer_popup(self._media, self.quiz_handler, verify, self.checkpoint,
                                     self.popup_history, (chapter.key, item.key))
            finally:
                self._answering_quiz = False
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
        if not self._target or self._answering_quiz:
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
