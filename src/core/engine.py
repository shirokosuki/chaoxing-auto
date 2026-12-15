# -*- coding: utf-8 -*-
"""自动化引擎，分两阶段在各自的工作线程中运行。

prepare() 获取课程和所选课程的全部作业。start() 重新核对勾选范围，
按本次快照抓题、答题和暂存。默认不点击正式提交。
"""
from functools import partial
from threading import Condition

from PySide6.QtCore import QObject, Signal, QThread, Slot

from src.config.selection import SelectionStore, assignment_key
from src.config.semester import account_id, account_key
from src.core.auth import AuthManager
from src.core.course import CourseFinder
from src.core.task import TaskFinder, is_readonly_status
from src.core.drafts import DraftGuard
from src.core.fetcher import QuestionFetcher
from src.core.submitter import FillError, Submitter
from src.core.stealth import StealthPatch
from src.core.state import EngineState
from src.core.signals import signals
from src.utils.throttle import Throttle
from src.video.models import Blocked


class _Stopped(Exception):
    """协作停止，用于退出嵌套操作并执行所有 finally 清理。"""


class _JobThread(QThread):
    """单次任务直接在 run() 执行，退出时不留下 Qt 事件循环。"""

    def __init__(self, parent, work):
        super().__init__(parent)
        self.work = work

    def run(self):
        self.work()


class AutomationEngine(QObject):
    state_changed = Signal(str, dict)
    log = Signal(str, str)
    progress = Signal(int, int)
    error = Signal(str)
    job_finished = Signal()
    video_courses = Signal(list)
    video_update = Signal(dict)
    video_notice = Signal(str)

    def __init__(self, parent=None, throttle=None, stealth=None, plugin_manager=None,
                 course_finder=None, task_finder=None, fetcher=None, submitter=None,
                 reviewer=None, auth=None, store=None, confirm_submit=False):
        super().__init__(parent)
        self._state = EngineState.IDLE
        self._control = Condition()
        self._running = False
        self._paused = False
        self._stopping = False
        self._resume_state = EngineState.IDLE
        self.auth = auth or AuthManager(cancelled=lambda: self._stopping)
        self.course_finder = course_finder or CourseFinder()
        self.task_finder = task_finder or TaskFinder()
        self.fetcher = fetcher or QuestionFetcher()
        self.submitter = submitter or Submitter(strict=True)
        self.throttle = throttle or Throttle()
        self.stealth = stealth or StealthPatch()
        self.plugins = plugin_manager
        self._store = store                # SelectionStore（可选，用于课程/作业过滤）
        self.semester = store.semester if isinstance(store, SelectionStore) else None
        if self.semester is not None:
            store.semester_changed.connect(self._reset_course_scope)
        self._prepared_account = ""
        self._reviewer = reviewer          # AnswerReviewer（可选，懒加载）
        self._confirm_submit = confirm_submit
        self._db = None
        self._job_thread = None            # 当前后台 QThread
        self._prepared = []               # [(course, assignment), ...] prepare 阶段已就绪的作业
        self.video_active = False
        self._video_controls = {}
        self._before_video = EngineState.IDLE
        from src.video.plugin import VideoPlugin
        self.video = VideoPlugin(self)

    # ---------- 状态 / 限速 / 插件 ----------
    @property
    def state(self):
        return self._state

    @property
    def running(self):
        return self._running

    @property
    def paused(self):
        return self._paused

    @property
    def prepared_count(self):
        return len(self.prepared)

    @property
    def prepared(self):
        """获取到的全部可选作业，防止外部修改引擎的队列。"""
        return [(course.copy(), task.copy()) for course, task in self._prepared
                if self.semester is None or self.semester.accepts(course)]

    @Slot()
    def _reset_course_scope(self):
        self.video.scopes.clear()
        self._prepared = []
        self._prepared_account = ""
        signals.assignments_loaded.emit([])
        self.video_courses.emit([])
        if not self.running:
            self._publish(EngineState.IDLE)

    def find_current_courses(self, context):
        """作业、定时刷新、视频同步、开始和重播共用同一份教学班名单。"""
        rows = self.course_finder.find_courses(context)
        if self.semester is None or not self.semester.configured:
            return rows
        uid = account_id(context)
        changed = self.semester.bind(uid, rows)
        current = self.semester.filter(rows)
        if self.video_active:
            if changed:
                self.invalidate_video_login()
            signals.courses_loaded.emit(current)
        else:
            self._prepared_account = account_key(uid)
        return current

    def _selected_courses(self):
        return {name.strip() for name in self._store.selected_courses() if name.strip()}

    def preview(self):
        """返回此刻可以执行的作业。旧版仅含标题的勾选不会自动迁移。"""
        available = [(c, a) for c, a in self.prepared if not is_readonly_status(a.get("status"))]
        if self._store is None:
            return available
        courses = self._selected_courses()
        keys = set(self._store.selected_assignment_keys())
        return [(c, a) for c, a in available
                if c["name"].strip() in courses and assignment_key(c["name"], a) in keys]

    def _publish(self, state: EngineState, context: dict = None):
        self._state = state
        self.state_changed.emit(state.value, context or {})
        signals.state_changed.emit(state.value, context or {})

    def _checkpoint(self):
        """在网络调用之间、回填和保存前响应控制，保持浏览器的线程归属。"""
        with self._control:
            self._control.wait_for(lambda: not self._paused or self._stopping)
            if self._stopping:
                raise _Stopped

    def _set_state(self, state: EngineState, context: dict = None):
        with self._control:
            self._checkpoint()
            self._publish(state, context)

    def _report_progress(self, current, total):
        self.progress.emit(current, total)
        signals.progress.emit(current, total)

    def _delay(self):
        return self.throttle.sleep()

    def _hook(self, name, payload=None):
        if self.plugins is not None:
            self.plugins.trigger(name, payload)
        return payload

    def pre_login(self, context=None):
        return self._hook("pre_login", context)

    def post_fetch(self, context=None):
        return self._hook("post_fetch", context)

    def pre_submit(self, context=None):
        return self._hook("pre_submit", context)

    def post_submit(self, context=None):
        return self._hook("post_submit", context)

    def _get_reviewer(self):
        """懒加载 AnswerReviewer（从配置/ env 组装 provider + db）。"""
        if self._reviewer is None:
            from src.config.manager import load_llm_config
            from src.llm.factory import create_provider
            from src.llm.review_answer import AnswerReviewer
            cfg = load_llm_config()
            provider = create_provider(cfg)
            self._reviewer = AnswerReviewer(
                provider, db=self._get_db(), provider_name=cfg.provider, model=cfg.model)
        return self._reviewer

    def _get_db(self):
        """懒加载单一 Database 连接（课程/日志/答案落库共用，线程安全）。"""
        if self._db is None:
            from src.db.db import Database
            self._db = Database()
        return self._db

    def _log(self, level, message) -> None:
        """统一日志出口：实例信号 + 全局 signals（日志页实时刷新）+ 落库（历史可回填）。"""
        try:
            self.log.emit(level, message)
        except Exception:
            pass
        try:
            signals.log.emit(level, message)
        except Exception:
            pass
        try:
            self._get_db().add_log(level, message)
        except Exception:
            pass

    # ---------- 主流程 ----------
    def _ensure_login(self, interactive=True, force_login=False) -> bool:
        """定时刷新只能复用登录状态，不得自动打开登录窗口。"""
        self._checkpoint()
        if not force_login and self.auth._is_valid():
            return True
        if not interactive:
            self._log("WARN", "未登录，已跳过定时刷新。请先手动登录。")
            self._set_state(EngineState.IDLE)
            return False
        self._set_state(EngineState.LOGINNING)
        self.pre_login()
        self._log("INFO", "请在弹出的学习通窗口中登录。")
        signals.login_required.emit("请在弹出的学习通登录页完成登录。")
        self._checkpoint()
        try:
            ok = self.auth.login_interactive(headless=False)
        except Exception as e:
            raise RuntimeError(f"登录窗口启动失败：{e}") from e
        if not ok:
            raise RuntimeError("登录未完成，请重试。")
        self._log("INFO", "登录成功，已保存登录状态。")
        return True

    def _launch_browser(self):
        """启动 Playwright + 无头 Chromium + 已登录 context。"""
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        browser = None
        try:
            browser = pw.chromium.launch(headless=True, args=self.stealth.browser_args())
            ctx_kwargs = self.stealth.new_context_kwargs(storage_state=str(self.auth.storage_path))
            return pw, browser, browser.new_context(**ctx_kwargs)
        except Exception:
            self._close_browser(pw, browser, None)
            raise

    def _close_browser(self, pw, browser, context):
        for obj in (context, browser):
            try:
                if obj is not None:
                    obj.close()
            except Exception:
                pass
        try:
            if pw is not None:
                pw.stop()
        except Exception:
            pass

    def _discover(self, context, courses):
        """同课同 ID 去重。没有 ID 且标题不能唯一定位时，不允许自动操作。"""
        found = {}
        ambiguous = set()
        for course in courses:
            name = course.get("name", "").strip()
            self._set_state(EngineState.FETCHING_ASSIGNMENTS, {"course": name})
            self._log("INFO", f"正在获取「{name}」的作业。")
            self._checkpoint()
            tasks = self.task_finder.find_tasks(context, course)
            self._checkpoint()
            for task in tasks:
                task = dict(task, course_name=name)
                key = assignment_key(name, task)
                if not all(key):
                    self._log("WARN", "已跳过缺少课程或作业标识的记录。")
                    continue
                if key not in found:
                    found[key] = (course, task)
                    continue
                prev_course, prev_task = found[key]
                if (prev_course is not course or not task.get("work_id")
                        or not prev_task.get("work_id")):
                    ambiguous.add(key)
        for key in ambiguous:
            del found[key]
            self._log("WARN", f"「{key[0]}」多个班级或作业共用标识「{key[1]}」，已跳过。")
        if ambiguous and not found:
            raise RuntimeError("无法唯一确定作业所属班级或编号，已停止。")
        return list(found.values())

    def _prepare_impl(self, interactive=True, unique_names=False, force_login=False):
        """阶段 A：刷新目录；尚未选择课程时，只获取课程。"""
        if not self._ensure_login(interactive, force_login):
            return
        self._set_state(EngineState.FETCHING_COURSES)
        self._log("INFO", "正在获取课程列表。")
        self._checkpoint()
        pw, browser, context = self._launch_browser()
        try:
            self._checkpoint()
            courses = self.find_current_courses(context)
            self._checkpoint()
            signals.courses_loaded.emit(courses)
            if self.semester and self.semester.active and not courses:
                raise RuntimeError("本学期名单未匹配到教学班，请在「我的课程」检查范围并重新同步。")
            self._log("INFO", f"发现 {len(courses)} 门课程。")
            for c in courses:
                try:
                    self._get_db().save_course(c.get("name", ""), c.get("href", ""), c)
                except Exception as e:
                    self._log("WARN", f"缓存课程失败：{e}")

            if self._store is not None:
                selected = self._selected_courses()
                if not selected:
                    self._log("INFO", "请在「课程」页勾选课程，再刷新作业。")
                    self._set_state(EngineState.IDLE)
                    return
                courses = [c for c in courses if c.get("name", "").strip() in selected]
                if not courses:
                    raise RuntimeError("所选课程不在当前课程列表，请重新勾选。")
            # 网页可能重复列出同一班级。同名但不同班号的课程仍分别查询；
            # 只传入课程名与作业标题的脚本无法选择班级，必须拒绝这种情况。
            classes = {
                (c.get("name", "").strip(), c.get("clazzid") or c.get("href") or id(c)): c
                for c in courses
            }
            if unique_names and len({name for name, _ in classes}) != len(classes):
                raise RuntimeError("存在多个同名班级，无法仅按课程名和作业标题选择。")
            prepared = self._discover(context, classes.values())
        finally:
            self._close_browser(pw, browser, context)

        # 只有整个查询成功后才发布快照。失败或停止不允许执行半份列表。
        self._checkpoint()
        self._prepared = prepared
        signals.assignments_loaded.emit([a.copy() for _, a in prepared])
        self._log("INFO", f"已获取 {len(prepared)} 份作业。")
        self._set_state(EngineState.READY if prepared else EngineState.IDLE)

    def _run_impl(self, expected=None, assignment_title=None):
        """阶段 B：启动前核对勾选，运行中仅使用本次快照。"""
        if not self._prepared:
            raise RuntimeError("尚未获取作业，请先选择课程并刷新作业。")
        if assignment_title is not None:
            # 仅同步脚本可指定明确标题。在跨课程或同课重名时拒绝推断。
            queue = [(c, a) for c, a in self.prepared
                     if a.get("title", "").strip() == assignment_title.strip()]
            if not assignment_title.strip() or len(queue) != 1:
                raise RuntimeError("指定的作业标题不存在或不唯一。")
            if is_readonly_status(queue[0][1].get("status")):
                raise RuntimeError("指定作业为只读状态，已停止。")
        else:
            queue = self.preview()
        if not queue:
            raise RuntimeError("请先勾选课程及其作业。")
        if expected is not None and expected != queue:
            raise RuntimeError("作业选择已变化，请重新确认本次范围。")

        self._report_progress(0, len(queue))
        if not self._ensure_login():
            return
        self._checkpoint()
        pw, browser, context = self._launch_browser()
        # 自动创建的模型实例仅供本轮使用，下次运行重新载入配置。
        injected_reviewer = self._reviewer
        skipped = local = uncertain = 0
        try:
            if self.semester and self.semester.configured:
                if (not self._prepared_account or account_key(account_id(context)) != self._prepared_account
                        or any(not self.semester.accepts(c) for c, _ in queue)):
                    self._prepared = []
                    signals.assignments_loaded.emit([])
                    raise RuntimeError("账号或学期范围已变化，请重新同步课程与作业。")
            for index, (course, task) in enumerate(queue, 1):
                self._checkpoint()
                outcome = self._process_assignment(context, course, task)
                if outcome is False:
                    skipped += 1
                elif outcome == "local":
                    local += 1
                elif outcome in ("unconfirmed", "failed"):
                    uncertain += 1
                self._checkpoint()
                self._report_progress(index, len(queue))
        finally:
            self._reviewer = injected_reviewer
            self._close_browser(pw, browser, context)
        processed = len(queue) - skipped
        self._set_state(EngineState.FINISHED, {"processed": processed, "skipped": skipped,
                                               "local": local, "uncertain": uncertain})
        self._log("WARN" if skipped or local or uncertain else "INFO",
                  f"本次处理 {processed} 份，其中仅本地 {local} 份、暂存未确认 {uncertain} 份。跳过 {skipped} 份。")

    # ---------- 任务生命周期 ----------
    def _perform(self, action):
        try:
            if self.plugins is not None:
                self.plugins.start_all()
            self._checkpoint()
            action()
        except _Stopped:
            pass
        except Exception as e:
            with self._control:
                if self._stopping:
                    return
                self._paused = False
                self._publish(EngineState.ERROR)
            message = str(e) or type(e).__name__
            self._log("ERROR", message)
            self.error.emit(message)
            signals.error.emit(message)
        finally:
            if self.plugins is not None:
                self.plugins.stop_all()

    def _begin(self, *, refreshing=False, video=False):
        with self._control:
            if self._running:
                return False
            self._running = True
            self.video_active = video
            self._video_controls.clear()
            if video:
                self._before_video = self._state
            self._paused = self._stopping = False
            if refreshing:
                # 启动即清空，确保工作线程尚未开始就点停止时也不会遗留旧作业。
                self._prepared = []
                signals.assignments_loaded.emit([])
            return True

    def _launch(self, action, *, refreshing=False, video=False):
        if not self._begin(refreshing=refreshing, video=video):
            return False
        # 视频任务独立管理浏览器和进度，不触发作业扩展。
        work = partial(self._perform_video, action) if video else partial(self._perform, action)
        thread = _JobThread(self, work)
        self._job_thread = thread
        thread.finished.connect(self._on_job_finished)
        thread.finished.connect(thread.deleteLater)
        thread.start()
        return True

    @Slot()
    def _on_job_finished(self):
        with self._control:
            self._job_thread = None
            self._running = self._paused = False
            if self.video_active:
                self.video_active = False
                self._stopping = False
                self._publish(self._before_video)
            elif self._stopping:
                self._stopping = False
                self._publish(EngineState.STOPPED)
            elif self._state is EngineState.PAUSED:
                # 最后一条处理结束与暂停点击同时发生时，恢复任务的最终状态。
                self._publish(self._resume_state)
        self.job_finished.emit()

    def video_sync(self):
        return self._launch(self.video.sync, video=True)

    def invalidate_video_login(self):
        """重新登录可能换号，清除旧账号可执行的作业快照，用户勾选保持原样。"""
        self.video.scopes.clear()
        if self._prepared:
            self._prepared = []
            self._before_video = EngineState.IDLE
            signals.assignments_loaded.emit([])

    @staticmethod
    def video_ai_ready():
        from src.video.chapter_ai import configured
        return configured()

    def _chapter_store(self, course):
        from src.video.chapter_store import ChapterStore
        scope = course.get("scope")
        if scope in self.video.scopes and not self.running:
            return ChapterStore(self._get_db(), scope)

    def video_save_options(self, course, options):
        import sqlite3
        store = self._chapter_store(course)
        if not store:
            return False
        try:
            store.save_options(options)
        except sqlite3.Error:
            return False
        return True

    def video_task_detail(self, course, key):
        import sqlite3
        store = self._chapter_store(course)
        try:
            return store.detail(key) if store else {}
        except (ValueError, sqlite3.Error):
            return {}

    def video_task_action(self, course, key, action, answers=None, revision=""):
        import sqlite3
        from src.video.batch import prepare_task
        from src.video.chapter_store import settings
        from src.video.models import NeedsUser
        store = self._chapter_store(course)
        if not store:
            return False
        try:
            row = store.detail(key)
            options = settings(course.get("ai") or {})
            selection = prepare_task(dict(key=key, action=action, type=row.get("type"), state=row.get("state"),
                                          answers=answers, revision=revision), store, options)
        except (NeedsUser, sqlite3.Error, KeyError, ValueError, TypeError):
            return False
        task = dict(key=key, selection=selection)
        request = dict(course, ai=options)
        job = partial(self.video.start, request, hidden=False, muted=True, task=task)
        return self._launch(job, video=True)

    def video_batch(self, course, requests, *, muted=True):
        """一次任务只打开一个浏览器。开始前固定本次选择和每份测验的确认内容。"""
        import sqlite3
        from src.video.batch import prepare_batch
        from src.video.chapter_store import settings
        from src.video.models import NeedsUser
        from src.video.storage import VideoStore
        store = self._chapter_store(course)
        if not store or not requests:
            return False
        try:
            saved = VideoStore(store.db).load(store.scope)
            issues = {(r["section_id"], r["item_id"]): r for r in saved.get("pending", [])}
            stored = store.options()
            enabled = {k: v and stored[k] for k, v in settings(course.get("ai") or {}).items()}
            batch = prepare_batch(requests, issues, store, enabled)
        except (NeedsUser, sqlite3.Error, KeyError, ValueError, TypeError):
            return False
        selected = dict(course, ai=enabled)
        job = partial(self.video.start, selected, hidden=False, muted=muted, batch=batch)
        return self._launch(job, video=True)

    def video_start(self, course, *, hidden=True, muted=True):
        request = dict(course, ai=dict(course.get("ai", {})))
        action = partial(self.video.start, request, hidden=hidden, muted=muted)
        return self._launch(action, video=True)

    def video_retry(self, course, targets, *, muted=True):
        """重播清单独立于常规连播。先显示窗口，便于用户处理前台限制和弹题。"""
        keys = tuple(dict.fromkeys((section, item) for section, item in targets if section))
        if not keys:
            return False
        request = dict(course, ai=dict(course.get("ai", {})))
        action = partial(self.video.start, request, hidden=False, muted=muted, targets=keys)
        return self._launch(action, video=True)

    def _perform_video(self, action):
        try:
            self._set_state(EngineState.VIDEO)
            action()
        except _Stopped:
            self.video.stopped()
        except Exception as exc:
            self.video.failed(exc)
        finally:
            self.video.cleanup()

    def _request_video_control(self, key, value):
        # 同一开关只取最后一次操作，浏览器和窗口始终由播放线程控制。
        with self._control:
            if self.video_active and not self._stopping:
                self._video_controls[key] = bool(value)
                self._control.notify_all()

    def video_set_hidden(self, hidden):
        self._request_video_control("hidden", hidden)

    def video_show(self):
        self.video_set_hidden(False)

    def video_set_muted(self, muted):
        self._request_video_control("muted", muted)

    def video_checkpoint(self, plugin, reason=""):
        """暂停时仍响应查看窗口和退出。不要持有互斥锁调用 Playwright。"""
        held = False
        while True:
            with self._control:
                if self._stopping:
                    raise _Stopped
                if reason and not held:
                    self.pause()
                    self.video_notice.emit(reason)
                paused = self._paused
                commands, self._video_controls = self._video_controls, {}
                if not commands and paused and held:
                    self._control.wait(timeout=0.5)
                    continue
            if paused and not held:
                plugin.hold(reason)
                held = True
            if "muted" in commands:
                plugin.set_muted(commands["muted"])
            if "hidden" in commands:
                plugin.hide() if commands["hidden"] else plugin.show()
            if paused or commands:
                continue
            if held:
                try:
                    plugin.release()
                except Blocked as exc:
                    # 验证框还在时点了继续，保持同一窗口，再次等待本人处理。
                    held, reason = False, str(exc)
                    continue
            return

    def prepare(self, interactive=True, force_login=False):
        """重新获取课程与作业。非交互刷新不弹窗，手动重新登录跳过本地状态。"""
        action = partial(self._prepare_impl, interactive=interactive, force_login=force_login)
        return self._launch(action, refreshing=True)

    def start(self, expected=None):
        """开始执行。可传入已由用户确认的 preview() 结果做二次校验。"""
        return self._launch(partial(self._run_impl, expected=expected))

    def run(self, assignment_title=None):
        """同步接口，供脚本和测试使用。无 store 时保持完整流程。"""
        if not self._begin(refreshing=True):
            return

        def sequence():
            self._prepare_impl(unique_names=assignment_title is not None)
            if self._prepared:
                self._run_impl(assignment_title=assignment_title)

        try:
            self._perform(sequence)
        finally:
            self._on_job_finished()

    def _process_assignment(self, context, course, asg) -> bool | str:
        """False 表示跳过，local、unconfirmed 和 failed 均不能计作线上暂存成功。"""
        if is_readonly_status(asg.get("status")):
            self._log("WARN", "作业已转为只读，已跳过。")
            return False
        answer_url = asg.get("answer_url") or asg.get("data_url") or ""
        title = asg.get("title", "")
        if not answer_url:
            self._log("WARN", f"  未找到作答入口，跳过：{title or asg.get('relation_id', '')}")
            return False

        self._log("INFO", f"  处理作业：{title}")
        scope = {"course": course.get("name", ""), "title": title}
        self._set_state(EngineState.FETCHING_QUESTIONS, scope)
        page = context.new_page()
        try:
            self.stealth.apply_init_script(page)
            self._delay()
            self._checkpoint()
            page.goto(answer_url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(2000)   # 等 UEditor / 动态渲染

            self._checkpoint()
            questions = self.fetcher.parse(page)
            if not questions:
                self._log("WARN", f"  未解析到题目：{title}")
                return False
            ids = {str(q.id or "").strip() for q in questions}
            if "" in ids or len(ids) != len(questions):
                raise FillError("页面题号为空或重复，无法安全回填，请检查作业页面。")
            guard = None
            if not self._confirm_submit and isinstance(self.submitter, Submitter):
                guard = DraftGuard(page, timeout_ms=8000)
                mode = guard.detect()
                self._checkpoint()
                if mode == "readonly":
                    self._log("WARN", f"作业页为只读，跳过生成与回填：{title}")
                    return False
                if mode == "local":
                    self._log("WARN", "页面未提供明确的暂存方式，仅生成本地答案，不回填、不提交。")
                elif mode == "auto":
                    self._log("INFO", "页面启用了自动保存，将等待本次保存结果。")
            rows = [q.to_dict() for q in questions]
            signals.questions_loaded.emit(rows)
            self.post_fetch({"course": course, "assignment": asg, "questions": rows})
            self._log("INFO", f"  抓取到 {len(questions)} 道题")

            # 下载题目配图 -> base64 data URL，供 LLM 多模态识图
            for q in questions:
                if q.images:
                    self._checkpoint()
                    try:
                        n = self.fetcher.fetch_images(page, q)
                        if n:
                            self._log("INFO", f"  题目 {q.id} 下载 {n} 张配图")
                    except Exception as e:
                        self._log("WARN", f"  题目 {q.id} 配图下载失败：{e}")

            self._set_state(EngineState.ANSWERING, scope)
            reviewer = self._get_reviewer()
            answers = {}
            for q in questions:
                self._checkpoint()
                r, = reviewer.answer_and_cache([q])
                self._checkpoint()
                answers[q.id] = r.answer
                signals.answer_generated.emit({"question": q.to_dict(), "answer": r.answer})

            answered = sum(bool((a or "").strip()) for a in answers.values())
            if not answered:
                self._log("WARN", f"  没有生成答案，已跳过回填和保存：{title}")
                return False
            if answered != len(questions):
                raise FillError("部分题目的答案为空，已停止，未回填或保存。")
            # A long model request can outlive the editing window. Never upgrade a
            # local-only decision into a page write, or write after a mode change.
            if guard and (mode == "local" or mode != guard.detect()):
                self._log("INFO", f"答案已保存在「工作台 → 本地答案」，未操作网页：{title}")
                return "local"
            self._set_state(EngineState.SUBMITTING, scope)
            self._checkpoint()
            if guard:
                guard.arm()
                filled = self.submitter.fill(page, questions, answers, before_write=guard.before_write)
            else:
                filled = self.submitter.fill(page, questions, answers)
            self._log("INFO", f"  回填 {filled}/{answered} 题（共 {len(questions)} 题）")
            if filled != answered:
                raise FillError(
                    f"回填不完整：{answered} 题有答案但只回填 {filled} 题，"
                    f"已停止，请核对网页草稿。未点击提交。")

            self._checkpoint()
            if self._confirm_submit:
                self.pre_submit({"course": course, "assignment": asg})
                self._checkpoint()
                ok = self.submitter.submit(page, confirm=True)
                self.post_submit({"course": course, "assignment": asg, "ok": ok})
                signals.submitted.emit({"title": title, "ok": ok})
                if not ok:
                    raise FillError(f"提交失败：{title}")
                self._log("INFO", f"  已点击提交：{title}")
            elif guard:
                result = guard.finish()
                if result != "saved":
                    reason = {"failed": "页面提示保存失败", "local": "暂存按钮已不可用",
                              "unconfirmed": "未收到新的保存成功提示"}[result]
                    self._log("WARN", f"{reason}，请在学习通核对，或打开「本地答案」复制。未提交：{title}")
                    return "unconfirmed" if result == "local" else result
                self._log("INFO", f"页面提示暂存成功（未提交）：{title}")
            else:
                if self.submitter.save(page) is False:
                    raise RuntimeError(f"暂存失败：{title}")
                self._log("INFO", f"  已点击暂时保存（未提交）：{title}")
            return True
        finally:
            try:
                page.close()
            except Exception:
                pass

    # ---------- 控制 ----------
    def pause(self):
        with self._control:
            if self._paused or self._stopping:
                return
            self._resume_state = self._state
            self._paused = True
            self._publish(EngineState.PAUSED)

    def resume(self):
        with self._control:
            if not self._paused:
                return
            self._paused = False
            self._publish(self._resume_state)
            self._control.notify_all()

    def stop(self):
        with self._control:
            if not self._running or self._stopping:
                return
            self._stopping = True
            self._paused = False
            self._publish(EngineState.STOPPING)
            self._control.notify_all()

    @Slot()
    def shutdown(self):
        """应用退出的最后防护。正常退出应先 stop() 并异步等待 job_finished。"""
        self.stop()
        thread = self._job_thread
        if thread is not None and thread is not QThread.currentThread():
            thread.wait()
