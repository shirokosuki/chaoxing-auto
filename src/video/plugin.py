"""内置视频插件。浏览器、播放器和恢复记录全部由当前任务线程拥有。"""
from __future__ import annotations

from contextlib import suppress
from time import monotonic
import sqlite3

from playwright.sync_api import Error, sync_playwright

from src.config.semester import account_id
from src.core.auth import launch_window
from src.plugins.base import BasePlugin
from src.utils.constants import APP_VERSION
from src.utils.log_privacy import redact_log_text
from src.video.audio import PlaybackAudio
from src.video.batch import pending_without_duplicates
from src.video.browser import ChaoxingBrowser
from src.video.chapter_ai import ChapterAI
from src.video.chapter_store import ChapterStore, PopupHistory, settings
from src.video.chapters import ChapterTasks
from src.video.models import AccountChanged, Blocked, NeedsUser, SessionChanged, VideoQuiz
from src.video.runner import VideoRun
from src.video.storage import VideoStore, make_scope, normalize_courses
from src.video.window import PlaybackWindow


def open_browser(pw, visible, *, hidden=False):
    if not visible:
        return pw.chromium.launch(headless=True)
    try:
        return launch_window(pw, args=["--start-minimized"] if hidden else [])
    except Error as exc:
        raise NeedsUser("无法打开播放窗口，请检查随包浏览器或本机 Edge、Chrome。") from exc


class VideoPlugin(BasePlugin):
    name = "视频连播"
    version = APP_VERSION

    def __init__(self, engine):
        self.engine = engine
        self.scopes = set()
        self.pw = self.browser = self.context = self.web = self.run = None
        self.syncing = False
        self.course = None
        self._check_identity_at = 0
        self.window = self.audio = None
        self.hidden = False
        self._check_window_at = 0

    def _log(self, level, message):
        # 日志故障不能打断发送和回读，也不能触发重试。
        with suppress(Exception):
            name = (self.course or {}).get("name", "")
            prefix = f"「{name}」 " if name else ""
            text = redact_log_text(" ".join((prefix + message).split()))
            self.engine._log(level, "视频连播 · " + text[:500])

    def _open(self, visible, *, hidden=False, muted=False):
        self.pw = sync_playwright().start()
        self.browser = open_browser(self.pw, visible, hidden=hidden)
        self.context = self.engine.auth.get_context(self.browser)
        if visible:
            self.hidden = hidden
            self.window = PlaybackWindow(self.browser)
            self.context.on("page", self._new_window)
            self.audio = PlaybackAudio(self.context, muted)

    def _new_window(self, page):
        if self.hidden:
            # 第一帧尽快隐藏。窗口创建可能比 page 事件晚，下一次检查再确认。
            self.window.hide()
            self._check_window_at = monotonic() + 0.3

    def _check_window(self):
        if (not self.hidden or not self.window or monotonic() < self._check_window_at
                or not self.context.pages):
            return
        self._check_window_at = monotonic() + 1
        if not self.window.hide():
            self.hidden = False
            self.window.show()
            self._log("WARN", "无法隐藏播放窗口，已改为显示。")
            self.engine.video_update.emit(dict(window_hidden=False, message="无法隐藏播放窗口，已改为显示。"))

    def _list(self):
        self.checkpoint()
        rows = self.engine.find_current_courses(self.context)
        self.checkpoint()
        uid = account_id(self.context)
        if not uid:
            raise NeedsUser("无法核实登录账号，请重新登录并同步课程。")
        result = []
        for course in normalize_courses(rows):
            scope = make_scope(uid, course)
            if scope:
                result.append(dict(course, scope=scope))
        return result

    def sync(self):
        self.syncing = True
        self._log("INFO", f"开始同步课程（{self.version}）。")
        self.scopes.clear()
        if not self.engine.auth._is_valid():
            self.engine.invalidate_video_login()
        self.engine._ensure_login()
        self._open(visible=False)
        try:
            courses = self._list()
        except RuntimeError as exc:
            if "登录" not in str(exc):
                raise
            # 本地会话尚未到期，服务器却已要求登录。先完全关闭原驱动。
            self.engine._close_browser(self.pw, self.browser, self.context)
            self.pw = self.browser = self.context = None
            self.engine.invalidate_video_login()
            self.engine._ensure_login(force_login=True)
            self._open(visible=False)
            courses = self._list()
        if not courses:
            raise NeedsUser("没有可选的教学班，请核对登录和课程列表。")
        store = VideoStore(self.engine._get_db())
        for course in courses:
            saved = store.load(course["scope"])
            chapters = ChapterStore(store.db, course["scope"])
            course["ai"] = chapters.options()
            chapters.migrate_quiz_drafts()
            chapters.migrate_unsent_discussions()
            rows = chapters.summaries()
            if rows:
                if saved.get("pending"):
                    saved["pending"] = pending_without_duplicates(saved["pending"], rows)
                saved["tasks"] = rows
            if saved and not saved.get("finished"):
                saved.update(status="可继续播放", message="启动后将核对学习通的最新进度。", paused=False)
            course["saved"] = {k: v for k, v in saved.items() if k not in
                               ("cursor", "records", "ordinary_seen", "ordinary_completed")}
        self.scopes = {c["scope"] for c in courses}
        self.engine.video_courses.emit(courses)
        self._log("INFO", f"已同步 {len(courses)} 门课程，已读取本地进度。")

    def start(self, selected, *, hidden=True, muted=True, targets=None, task=None, batch=None):
        mode = (f"批量处理 {len(batch)} 项" if batch is not None else "处理单个章节任务" if task is not None
                else f"重播所选 {len(targets)} 项" if targets is not None else "课程连播")
        self._log("INFO", f"开始{mode}（{self.version}），正在核对课程和账号。")
        self.engine.video_update.emit(dict(status="核对课程和账号", message="正在打开播放窗口。"))
        if not self.engine.auth._is_valid():
            raise AccountChanged("登录已失效，请重新同步课程。")
        self._open(visible=True, hidden=hidden, muted=muted)
        # 重新读取服务器提供的入口，不能用上次运行的临时链接直接导航。
        course = next((c for c in self._list() if c["scope"] == selected.get("scope")), None)
        if not course:
            raise AccountChanged("账号或教学班已变化，请重新同步并选择课程。")
        self.course = course
        self._check_identity_at = 0
        self.web = ChaoxingBrowser(self.context, course, self.checkpoint,
                                    window_hidden=lambda: self.hidden)
        db = self.engine._get_db()
        store = ChapterStore(db, course["scope"])
        stored = store.options()
        enabled = {k: v and stored[k] for k, v in settings(selected.get("ai") or {}).items()}
        if targets is not None:
            enabled.update(quiz=False, discussion=False)
        if batch and all(entry.action == "rescan" for entry in batch):
            enabled = dict.fromkeys(enabled, False)
        if task is not None or (batch is not None and not any(entry.action == "replay" for entry in batch)):
            enabled["popup"] = False
        options = (("popup", "视频弹题"), ("quiz", "章节测验"), ("discussion", "章节讨论"))
        switches = "、".join(label for key, label in options if enabled[key])
        submit = "自动提交" if enabled["auto_submit"] else "逐项确认"
        self._log("INFO", f"{mode}，{'隐藏窗口' if hidden else '显示窗口'}，{'静音' if muted else '有声'}。"
                  f"本次启用 {switches or '无 AI 功能'}。测验和讨论按课程设置{submit}。")
        ai = ChapterAI(self.checkpoint, log=self._log)
        tasks = ChapterTasks(self.web, store, enabled, ai, self.check_identity, log=self._log)
        if enabled["popup"]:
            def check_popup():
                self.check_identity()
                if not store.options()["popup"]:
                    raise VideoQuiz("本课程的弹题功能已关闭。")

            def answer_popup(question):
                check_popup()
                self.run.log_video("INFO", f"检测到视频弹题（{question.type_name}），正在生成答案。")
                self.run.publish("处理视频弹题", "正在核对当前播放器中的题目。", save=False)
                try:
                    answer = ai.answer(question)
                except NeedsUser as exc:
                    raise VideoQuiz(f"视频弹题未能作答。{exc}") from exc
                check_popup()
                return answer

            self.web.quiz_handler = answer_popup
            self.web.before_quiz_submit = check_popup
            self.web.popup_history = PopupHistory(store)
        self.run = VideoRun(self.web, course["scope"], VideoStore(db),
                            self.engine.video_update.emit, self.checkpoint, self.interrupt,
                            tasks=tasks, popup_enabled=enabled["popup"], log=self._log)
        tasks.progress = lambda message: self.run.publish("处理章节任务", message, save=False)
        if batch is not None:
            self.run.batch(batch)
        elif task is not None:
            self.run.task_action(**task)
        elif targets is None:
            self.run.run()
        else:
            self.run.retry(targets)
        snapshot = self.run.snapshot
        self._log("INFO", f"{snapshot['status']}。{snapshot['message']}")

    def check_identity(self):
        self.checkpoint()
        uid = account_id(self.context)
        if not uid or make_scope(uid, self.course) != self.course["scope"]:
            raise AccountChanged("无法核实原登录账号，请重新同步课程。")

    def checkpoint(self):
        if self.web is not None and self.web.page.is_closed():
            raise SessionChanged("学习通播放窗口已关闭，请重新启动连播。")
        self.engine.video_checkpoint(self)
        self._check_window()
        if self.course and monotonic() >= self._check_identity_at:
            self._check_identity_at = monotonic() + 5
            uid = account_id(self.context)
            if uid and make_scope(uid, self.course) != self.course["scope"]:
                raise AccountChanged("登录账号已变化，请重新同步课程。")
            if not uid:
                self.interrupt("登录失效，请在播放窗口完成登录后继续。")

    def interrupt(self, reason):
        self.engine.video_checkpoint(self, reason)

    def hold(self, reason):
        if self.run:
            self.run.report_pause(reason)

    def release(self):
        if not self.run:
            return
        if self.web.page.is_closed():
            raise SessionChanged("学习通播放窗口已关闭，请重新启动连播。")
        uid = account_id(self.context)
        if not uid:
            raise Blocked("尚未确认登录账号，请在播放窗口登录原账号后继续。")
        if make_scope(uid, self.course) != self.course["scope"]:
            raise AccountChanged("登录账号已变化，请重新同步课程。")
        try:
            self.run.report_resume()
        except VideoQuiz as exc:
            raise Blocked("弹题尚未处理，请在播放窗口作答后继续。") from exc

    def set_muted(self, muted):
        if self.audio:
            self.audio.set_muted(muted)

    def hide(self):
        if self.window:
            self.hidden = True
            self._check_window_at = 0
            self._check_window()

    def show(self):
        self.hidden = False
        if self.window:
            self.window.show()
        self.engine.video_update.emit({"window_hidden": False})
        if self.web:
            with suppress(Error):
                self.web.show()

    def _end(self, status, message):
        if self.syncing:
            self.engine.video_courses.emit([])
        if self.run:
            try:
                if self.run.tasks:
                    self.run.tasks.rows = self.run.tasks.store.summaries()
                self.run.publish(status, message, paused=False)
                return
            except Exception:
                status, message = "进度未能保存", "请检查数据目录写入权限和磁盘空间。"
                self._log("ERROR", f"{status}。{message}")
        self.engine.video_update.emit(dict(status=status, message=message))

    def stopped(self):
        self._log("INFO", "已按要求停止同步。" if self.syncing else "已按要求停止本轮任务。")
        self._end("已停止", "下次启动会重新核对进度。" if self.run else "")

    def failed(self, exc):
        # Playwright 原始异常可能包含带登录参数的 URL，不写入历史日志。
        if isinstance(exc, (NeedsUser, Blocked, SessionChanged)):
            reason = str(exc)
        elif isinstance(exc, sqlite3.Error):
            reason = "本地记录读写失败，已停止本轮操作。请检查磁盘空间和程序目录权限。"
            self.engine.video_notice.emit(reason)
        elif isinstance(exc, Error):
            reason = "浏览器或网络连接中断，请确认播放窗口和登录状态后重试。"
        elif "登录" in str(exc):
            reason = "请先在工作台重新登录学习通，然后同步课程。"
        else:
            reason = f"视频任务中断（{type(exc).__name__}），请重试。"
        self._end("同步失败" if self.syncing else "连播中断", reason)
        if isinstance(exc, AccountChanged):
            self.scopes.clear()
            self.engine.video_courses.emit([])
            self.engine.video_update.emit(dict(status="连播中断", message=reason))
        level = "WARN" if isinstance(exc, (NeedsUser, Blocked, SessionChanged)) else "ERROR"
        stage = "同步失败" if self.syncing else "连播中断"
        location = ""
        if level == "ERROR":
            # 只记录程序内部调用位置，不采集文件路径、局部变量或原始异常。
            trace = exc.__traceback__
            while trace:
                module = trace.tb_frame.f_globals.get("__name__", "")
                if module.startswith("src."):
                    location = f" @ {module}.{trace.tb_frame.f_code.co_name} L{trace.tb_lineno}"
                trace = trace.tb_next
        self._log(level, f"{stage}（{type(exc).__name__}{location}） · {reason}")

    def cleanup(self):
        self.engine._close_browser(self.pw, self.browser, self.context)
        self.pw = self.browser = self.context = self.web = self.run = None
        self.window = self.audio = None
        self.hidden = False
        self._check_window_at = 0
        self.syncing = False
        self.course = None
