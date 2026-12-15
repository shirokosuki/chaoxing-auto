"""课程视频连播。选课和进度只来自本次核实过的账号，不读作业勾选。"""
from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QIcon
from PySide6.QtWidgets import (QAbstractItemView, QBoxLayout, QComboBox, QDialog, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QMessageBox, QProgressBar, QSizePolicy, QTabBar,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from src.ui.theme import icon
from src.video.batch import READ_ONLY, can_rescan, legacy_hint
from src.video.chapter_store import RECEIPTS
from src.ui.widgets.chapter_review import ChapterReview
from src.ui.widgets.common import Card, FlatButton, PageHeader, Toggle

AI_OPTIONS = {
    "popup": ("视频弹题", "开启后自动回答并提交视频弹题，不受「是否需要自动提交」影响。"),
    "quiz": ("章节测验", "生成章节测验答案。未启用自动提交时，在「待确认」中预览和修改。"),
    "discussion": ("章节讨论", "生成讨论回复，包括未标为任务点的话题。未启用自动提交时，在「待确认」中修改或发表。"),
    "auto_submit": ("是否需要自动提交", "按课程保存，仅影响已开启的章节测验与讨论。启用后处理任务时会自动交卷或公开发表，"
                    "包括最后一次提交机会和次数未知的测验。视频弹题仍按自己的开关执行。"),
}
AI_SAVE_ERROR = "本课 AI 设置保存失败，已恢复原设置。"
TASK_STATES = {
    "pending": "待处理", "confirm": "待确认", "unknown": "待核实", "off": "未开启",
    "submitted": "已提交", "graded": "已批阅", "passed": "已达标",
    "replied": "已发表", "closed": "已关闭",
}


def _ai_options(course):
    saved = (course or {}).get("ai") or {}
    return {key: isinstance(saved, dict) and saved.get(key) is True for key in AI_OPTIONS}


def _label(style, *, flexible=False):
    label = QLabel()
    label.setObjectName(style)
    label.setTextFormat(Qt.PlainText)
    if flexible:
        label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
    return label


def _time(seconds):
    minutes, seconds = divmod(max(0, int(seconds or 0)), 60)
    return f"{minutes:02d}:{seconds:02d}"


TASK_TYPES = {
    "quiz": "章节测验", "discussion": "章节讨论", "document": "文档",
    "audio": "音频", "reading": "阅读", "exam": "考试", "homework": "作业",
    "video": "视频任务", "ordinary": "普通视频", "unknown": "待识别", "other": "其他任务",
}
TASK_ACTIONS = {"pending": "retry", "off": "retry", "unknown": "verify", "confirm": "confirm"}


def _selection_key(row, options):
    """用操作及稳定标识跨栏去重。状态变化后，旧勾选不能变成新的提交许可。"""
    if row.get("type") in ("quiz", "discussion"):
        state, key, kind = row.get("state"), row.get("key"), row["type"]
        action = TASK_ACTIONS.get(state)
        if action == "confirm" and options["auto_submit"]:
            action = "retry"
        if (isinstance(key, str) and key.strip() and action and
                (action == "verify" or options[kind])):
            return action, key, kind, state
        return None
    if row.get("kind") == "other":
        kind = row.get("task_type")
        if kind in READ_ONLY or (kind in ("quiz", "discussion") and not options[kind]):
            return None
    ref = _retry_key(row)
    if ref:
        return ("legacy" if row["kind"] == "other" else "replay", *ref)
    return None


def _request(key):
    action = key[0]
    if action in ("legacy", "replay", "rescan"):
        return dict(action=action, section_id=key[1], item_id=key[2])
    return dict(action=action, key=key[1], type=key[2], state=key[3])


def _retry_key(row):
    """空任务编号只代表待核实的整节，缺少编号的旧记录不能按标题猜测。"""
    section, item = row.get("section_id"), row.get("item_id")
    if not isinstance(section, str) or not section.strip() or not isinstance(item, str):
        return None
    if row.get("kind") not in ("manual", "failed", "unknown", "other"):
        return None
    if item.strip() or (item == "" and row["kind"] == "unknown"):
        return section, item
    return None


class VideoTab(QWidget):
    """Playwright 操作均交给引擎，界面仅接收对应班级的快照。"""

    busy_changed = Signal(bool)
    navigate = Signal(str)
    GROUPS = ("待处理", "待核实", "非视频任务", "待确认", "提交记录")
    HISTORY = 4

    def __init__(self, engine=None, parent=None, *, db=None):
        super().__init__(parent)
        self.engine = engine
        self._external_busy = False
        self._job = ""
        self._stopping = False
        self._courses = []
        self._snapshot = {}
        self._groups = [[] for _ in self.GROUPS]
        self._checked = set()
        self._selectable = {}
        self._task_buttons = []
        self.setObjectName("page")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(12)
        self.header = PageHeader("视频连播")
        self.header.subtitle.setTextFormat(Qt.PlainText)
        layout.addWidget(self.header)

        picker = QHBoxLayout()
        picker.setSpacing(12)
        self.course_combo = QComboBox()
        self.course_combo.setAccessibleName("选择课程和班级")
        self.course_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.course_combo.setPlaceholderText("请先同步课程，再选择课程和班级")
        self.course_combo.currentIndexChanged.connect(self._select)
        picker.addWidget(self.course_combo, 1)
        self.btn_sync = FlatButton("同步课程")
        self.btn_sync.setIcon(icon("refresh"))
        self.btn_sync.setToolTip("仅同步课程和班级，不改变作业勾选")
        self.btn_sync.clicked.connect(self._sync)
        picker.addWidget(self.btn_sync)
        layout.addLayout(picker)

        options = QHBoxLayout()
        options.setSpacing(20)
        self.check_hidden = Toggle("隐藏播放窗口")
        self.check_muted = Toggle("视频静音")
        for option in (self.check_hidden, self.check_muted):
            option.setChecked(True)
            options.addWidget(option)
        self.check_hidden.toggled.connect(self._change_hidden)
        self.check_muted.toggled.connect(self._change_muted)
        options.addStretch()
        note = _label("muted")
        note.setText("课程要求前台观看时，隐藏窗口可能导致暂停。")
        options.addWidget(note)
        layout.addLayout(options)

        ai_row = QHBoxLayout()
        ai_row.setSpacing(12)
        label = _label("fieldLabel")
        label.setText("本课 AI")
        ai_row.addWidget(label)
        self.ai_checks = {}
        for key, (title, tip) in AI_OPTIONS.items():
            check = Toggle(title)
            check.setToolTip(tip)
            check.toggled.connect(self._save_ai)
            ai_row.addWidget(check)
            self.ai_checks[key] = check
        ai_row.addStretch()
        self.ai_note = _label("muted")
        self.ai_note.setToolTip(AI_OPTIONS["auto_submit"][1])
        ai_row.addWidget(self.ai_note)
        layout.addLayout(ai_row)

        hero = QFrame()
        hero.setObjectName("hero")
        info = QVBoxLayout(hero)
        info.setContentsMargins(22, 14, 22, 14)
        info.setSpacing(8)
        title = QHBoxLayout()
        self.status_label = _label("heroTitle", flexible=True)
        title.addWidget(self.status_label, 1)
        self.tally = _label("heroHint")
        title.addWidget(self.tally)
        info.addLayout(title)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("学习通已确认的视频进度")
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        info.addWidget(self.progress)

        current = QHBoxLayout()
        self.position = _label("heroHint", flexible=True)
        current.addWidget(self.position, 1)
        self.time_label = _label("heroHint")
        current.addWidget(self.time_label)
        info.addLayout(current)
        self.hint = _label("heroHint", flexible=True)
        self.hint.setWordWrap(True)
        self.hint.setMaximumHeight(44)
        info.addWidget(self.hint)
        controls = QHBoxLayout()
        controls.setSpacing(10)
        self.btn_start = FlatButton("开始连播", "primary")
        self.btn_start.clicked.connect(self._toggle)
        self.btn_stop = FlatButton("保存并停止连播")
        self.btn_stop.setIcon(icon("stop"))
        self.btn_stop.clicked.connect(self._stop)
        self.btn_show = FlatButton("查看播放窗口", "ghost")
        self.btn_show.setIcon(icon("eye", "#08776B"))
        self.btn_show.clicked.connect(self._show_window)
        controls.addWidget(self.btn_start)
        controls.addWidget(self.btn_stop)
        controls.addStretch()
        controls.addWidget(self.btn_show)
        info.addLayout(controls)
        layout.addWidget(hero)

        card = Card()
        card.layout().setContentsMargins(18, 12, 18, 16)
        self.tabs = QTabBar()
        self.tabs.setAccessibleName("任务清单")
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.setCursor(Qt.PointingHandCursor)
        self.tabs.setStyleSheet("""
            QTabBar::tab { background:transparent;color:#57716F;padding:8px 7px;
                           border-bottom:2px solid transparent; }
            QTabBar::tab:hover { background:#F0F8F5; }
            QTabBar::tab:selected { color:#067666;font-weight:600;border-bottom-color:#087F70; }
        """)
        for group in self.GROUPS:
            self.tabs.addTab(group)
        self.tabs.setTabToolTip(self.HISTORY, "学习通已确认提交或发表的章节任务。测验是否达标请查看每项状态。")
        self.tabs.currentChanged.connect(self._list_items)
        self._toolbar = QBoxLayout(QBoxLayout.LeftToRight)
        self._toolbar.setSpacing(6)
        headings = QHBoxLayout()
        headings.addWidget(self.tabs)
        headings.addStretch()
        self._toolbar.addLayout(headings)
        self._actions = actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_rescan = FlatButton("重新识别")
        self.btn_rescan.setStyleSheet("QPushButton { padding: 0 8px; }")
        self.btn_rescan.setToolTip("按任务编号重新核对旧记录和标为作业的条目。只查类型，不播放、交卷或发表。")
        self.btn_rescan.clicked.connect(self._rescan)
        actions.addWidget(self.btn_rescan)
        actions.addStretch()
        self.btn_quizzes = FlatButton("只选测验", "ghost")
        self.btn_quizzes.clicked.connect(self._select_quizzes)
        actions.addWidget(self.btn_quizzes)
        self.btn_all = FlatButton("全选", "ghost")
        self.btn_all.clicked.connect(self._toggle_all)
        actions.addWidget(self.btn_all)
        self.retry_tip = _label("muted")
        self.retry_tip.setText("将在前台打开")
        actions.addWidget(self.retry_tip)
        self.btn_retry = FlatButton("重播所选（0）", "primary")
        self.btn_retry.setStyleSheet("QPushButton { padding: 0 9px; }")
        self.btn_retry.clicked.connect(self._retry)
        actions.addWidget(self.btn_retry)
        self._toolbar.addLayout(actions)
        card.layout().addLayout(self._toolbar)
        self.items = QTreeWidget()
        self.items.setRootIsDecorated(False)
        self.items.setUniformRowHeights(True)
        self.items.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.items.setColumnCount(3)
        self.items.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.items.header().setStretchLastSection(False)
        self.items.header().resizeSection(1, 290)
        self.items.header().resizeSection(2, 94)
        self.items.setMinimumHeight(86)
        self.items.itemChanged.connect(self._check_item)
        card.layout().addWidget(self.items, 1)
        self.empty = _label("muted")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        card.layout().addWidget(self.empty, 1)
        layout.addWidget(card, 1)

        if engine is not None:
            engine.video_courses.connect(self.load_courses)
            engine.video_update.connect(self._update)
            engine.state_changed.connect(self._on_state)
            engine.job_finished.connect(self._finished)
        self.load_courses([])
        self._list_items()

    @property
    def selected_course(self):
        index = self.course_combo.currentIndex()
        return self._courses[index] if 0 <= index < len(self._courses) else None

    def set_external_busy(self, busy):
        self._external_busy = busy
        self._render()

    def load_courses(self, courses):
        semester = getattr(self.engine, "semester", None)
        if semester and semester.active:
            courses = semester.filter(courses)
            subtitle = f"{semester.label}  ·  与作业共用课程范围，可在「我的课程」调整。"
        else:
            subtitle = "视频任务以学习通达标为准，普通视频按本机播完记录去重。"
        self.header.subtitle.setText(subtitle)
        self.header.subtitle.show()
        self._courses = [dict(c) for c in courses]
        with QSignalBlocker(self.course_combo):
            self.course_combo.clear()
            for course in self._courses:
                if "ai" in course:
                    course["ai"] = _ai_options(course)
                saved = course.get("saved") or {}
                if saved.get("scope") and saved["scope"] != course.get("scope"):
                    course["saved"] = {}
                elif saved:
                    course["saved"] = dict(saved, status="上次连播记录", message="启动时将重新核对学习通的最新进度。")
                name = course["name"]
                if course.get("clazzid"):
                    name += f"    ·    班级 {course['clazzid']}"
                self.course_combo.addItem(name)
                self.course_combo.setItemData(self.course_combo.count()-1, name, Qt.ToolTipRole)
            self.course_combo.setPlaceholderText(
                f"选择课程和班级（共 {len(courses)} 项）" if courses else "请先同步课程，再选择课程和班级")
            self.course_combo.setCurrentIndex(-1)
        self.btn_sync.setProperty("variant", "default" if courses else "primary")
        self.btn_sync.setIcon(icon("refresh", "#526763" if courses else "#FFFFFF"))
        self.btn_sync.style().polish(self.btn_sync)
        self._select()

    def _select(self):
        self._clear_checks()
        course = self.selected_course or {}
        self._restore_ai()
        self._snapshot = dict(course.get("saved") or {})
        self._render()

    def _restore_ai(self):
        for key, enabled in _ai_options(self.selected_course).items():
            with QSignalBlocker(self.ai_checks[key]):
                self.ai_checks[key].setChecked(enabled)

    def _save_ai(self):
        course = self.selected_course
        options = {key: check.isChecked() for key, check in self.ai_checks.items()}
        if not course or not self.course_combo.isEnabled() or not hasattr(self.engine, "video_save_options"):
            self._restore_ai()
            return
        if self.engine.video_save_options(course, options):
            if options["auto_submit"] != _ai_options(course)["auto_submit"]:
                # 改变提交模式后重新勾选，防止把原本只打算暂存的选择带入自动提交。
                self._clear_checks()
            course["ai"] = options
            if self._snapshot.get("message") == AI_SAVE_ERROR:
                self._snapshot["message"] = ""
        else:
            self._restore_ai()
            self._snapshot["message"] = AI_SAVE_ERROR
        self._render()

    def _model_choice(self, *, playback):
        box = QMessageBox(self)
        box.setWindowTitle("需要配置 AI 模型")
        box.setText("本课启用了 AI，请先在「模型设置」中配置可用的模型。")
        settings = box.addButton("去模型设置", QMessageBox.ActionRole)
        skip = None
        if playback:
            box.setInformativeText("选择「本次仅连播」会临时关闭所有 AI 功能，已保存的设置不变。")
            skip = box.addButton("本次仅连播", QMessageBox.AcceptRole)
        cancel = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(cancel)
        box.exec()
        choice = box.clickedButton()
        box.deleteLater()
        if choice is settings:
            self.navigate.emit("llm")
        return playback and choice is skip

    def _play_course(self, *, retry=False):
        course = self.selected_course
        if not course or not self.course_combo.isEnabled():
            return None
        result = dict(course)
        if "ai" in course:
            options = _ai_options(course)
            if retry:
                # 重播仅处理勾选的视频，不能顺带交卷或发帖。
                options.update(quiz=False, discussion=False)
            if any(options[k] for k in ("popup", "quiz", "discussion")) and not self.engine.video_ai_ready():
                if not self._model_choice(playback=True):
                    return None
                options = _ai_options(None)
            result["ai"] = options
        if self.selected_course is course and self.course_combo.isEnabled():
            return result
        return None

    def _retry(self):
        if not self.btn_retry.isEnabled():
            return
        course = self.selected_course
        selected = {k: row for k, row in self._selectable.items() if k in self._checked}
        if not selected or not course:
            return
        if any(k[0] != "replay" for k in selected):
            self._batch(course, selected)
            return
        targets = [key[1:] for key in selected]
        course = self._play_course(retry=True)
        if course and self.engine.video_retry(course, targets, muted=self.check_muted.isChecked()):
            self._job = "play"
            self._sync_hidden(False)
            self._clear_checks()
            self._snapshot.update(status="正在核对所选任务", message="正在前台打开播放窗口，保留原连播断点。")
            self.busy_changed.emit(True)
            self._render()

    def _rescan_rows(self):
        return {("rescan", row["section_id"], row["item_id"]): row
                for row in self._snapshot.get("pending") or [] if can_rescan(row)}

    def _rescan(self):
        course = self.selected_course
        if course and self.tabs.currentIndex() == 2 and self.btn_rescan.isEnabled():
            # 独立发起只读核对。不能沿用其他栏勾选的视频或需要发送的任务。
            self._batch(course, self._rescan_rows())

    def _batch(self, course, selected):
        options = _ai_options(course)
        need_model = any(k[0] == "retry" or
                         (k[0] == "replay" and k[2] and options["popup"]) or
                         (k[0] == "legacy" and (options["quiz"] or options["discussion"]))
                         for k in selected)
        if need_model and not self.engine.video_ai_ready():
            self._model_choice(playback=False)
            return
        requests = []
        for key, row in selected.items():
            request = _request(key)
            if request["action"] == "confirm":
                kwargs = self._review_dialog(course, row, "confirm")
                if (self.selected_course is not course or not self.course_combo.isEnabled()
                        or options != _ai_options(course) or self._checked != set(selected)
                        or any(self._selectable.get(k) != v for k, v in selected.items())):
                    return
                if not kwargs:
                    continue
                request.update(kwargs)
            requests.append(request)
        if not requests:
            return
        if self.engine.video_batch(dict(course, ai=options), requests, muted=self.check_muted.isChecked()):
            self._job = "play" if any(r["action"] == "replay" for r in requests) else "task"
            self._sync_hidden(False)
            self._clear_checks()
            if requests[0]["action"] == "rescan":
                self._snapshot.update(status="正在重新识别", message=f"仅核对 {len(requests)} 项的类型，不播放或提交。")
            elif all(r["action"] == "verify" for r in requests):
                self._snapshot.update(status="正在核实提交记录", message=f"只读复查 {len(requests)} 项，不重复提交。")
            else:
                self._snapshot.update(status="正在处理所选任务",
                                      message=f"将在前台核对 {len(requests)} 项，保留原连播断点。")
            self.busy_changed.emit(True)
        else:
            self._snapshot["message"] = "任务未启动，请检查课程设置并重新同步。"
        self._render()

    def _sync(self):
        if not self._job and self.engine.video_sync():
            self._job = "sync"
            self.load_courses([])
            self.busy_changed.emit(True)

    def _toggle(self):
        if self._job == "play" or (self._job and self.engine.paused):
            (self.engine.resume if self.engine.paused else self.engine.pause)()
        elif self.selected_course and not self._job:
            course = self._play_course()
            if course and self.engine.video_start(course, hidden=self.check_hidden.isChecked(),
                                                  muted=self.check_muted.isChecked()):
                self._job = "play"
                self._snapshot.update(status="正在核对任务点", message="", finished=False)
                self.busy_changed.emit(True)
        self._render()

    def _change_hidden(self, hidden):
        if self._job == "play" and not self._stopping:
            self.engine.video_set_hidden(hidden)

    def _change_muted(self, muted):
        if self._job == "play" and not self._stopping:
            self.engine.video_set_muted(muted)

    def _sync_hidden(self, hidden):
        with QSignalBlocker(self.check_hidden):
            self.check_hidden.setChecked(hidden)

    def _show_window(self):
        self._sync_hidden(False)
        self.engine.video_show()

    def _stop(self):
        if self._job:
            self._stopping = True
            self.engine.stop()
            self._render()

    def _on_state(self, name, context):
        if name == "loginning" and not self._job:
            self.load_courses([])
        if self._job and name == "stopping":
            self._stopping = True
            self._snapshot.update(status="已停止", message="")
        self._render()

    def _update(self, update):
        course = self.selected_course
        if update.get("scope") and update["scope"] != (course or {}).get("scope"):
            return
        # 播放窗口状态仅在本次应用运行时保留，不写入班级快照或回发给引擎。
        if "window_hidden" in update:
            update = dict(update)
            self._sync_hidden(update.pop("window_hidden"))
            if not update:
                return
        self._snapshot.update(update)
        self._render()

    def _finished(self):
        if self._job:
            if self._job in ("play", "task") and self.selected_course:
                self.selected_course["saved"] = dict(self._snapshot)
            self._job = ""
            self._stopping = False
            self.busy_changed.emit(False)
        self._render()

    def _render(self):
        selected = self.selected_course is not None
        playing = self._job == "play"
        syncing = self._job == "sync"
        acting = self._job == "task"
        blocked = not self._job and (self._external_busy or bool(self.engine and self.engine.running))
        paused = bool(self._job and self.engine.paused)
        idle = self.engine is not None and not self._job and not blocked
        snap = self._snapshot
        status = snap.get("status") or ("准备开始" if selected else "请选择课程" if self._courses else "从同步课程开始")
        hint = snap.get("message") or ""
        if self._stopping:
            status, hint = "正在停止", "正在等待当前操作结束。"
        elif blocked:
            status, hint = "其他任务正在运行", "任务结束后即可使用视频连播。"
        elif paused:
            status = "已暂停"
            hint = hint or ("请完成登录并继续同步。" if syncing else "若要切换到作业，请先保存并停止连播。")
        elif syncing:
            status = snap.get("status") or "正在同步课程"
        elif not hint and not selected:
            hint = ("同名课程可通过班级编号区分，选择不会影响作业清单。" if self._courses
                    else "点击「同步课程」获取当前账号的课程列表，登录过期时请按提示重新登录。")
        elif not hint and idle:
            hint = "启动时会核对学习通进度，跳过已达标视频和本机已播完的普通视频。"
        self.status_label.setText(status)
        self.status_label.setToolTip(status)
        self.hint.setText(hint)
        self.hint.setToolTip(hint)
        self.hint.setVisible(bool(hint))
        self.course_combo.setEnabled(idle and bool(self._courses))
        self.btn_sync.setEnabled(idle)
        self.check_hidden.setEnabled(not self._stopping and not acting)
        self.check_muted.setEnabled(not self._stopping and not acting)
        for check in self.ai_checks.values():
            check.setEnabled(idle and selected and hasattr(self.engine, "video_save_options"))
        options = _ai_options(self.selected_course)
        if not (options["quiz"] or options["discussion"]):
            note = "仅弹题自动提交。" if options["popup"] else "按课程保存设置。"
        elif not options["auto_submit"]:
            note = "测验讨论待确认，弹题自动提交。" if options["popup"] else "测验和讨论先存草稿，等你确认。"
        elif options["quiz"]:
            note = "最后一次也交卷，讨论公开发表。" if options["discussion"] else "最后一次机会也会自动交卷。"
        else:
            note = "讨论回复将自动公开发表。"
        self.ai_note.setText(note)
        self.btn_stop.setVisible(bool(self._job))
        self.btn_stop.setEnabled(not self._stopping)
        self.btn_stop.setText("停止同步" if syncing else "停止处理" if acting else "保存并停止连播")
        self.btn_show.setVisible(playing or paused or acting)
        self.btn_show.setEnabled(not self._stopping)
        self.btn_start.setVisible(not (syncing or acting) or paused)
        self.btn_start.setEnabled((playing or paused or (idle and selected)) and not self._stopping)
        can_pause = playing and not paused
        continuing = paused or (snap.get("title") and not snap.get("finished"))
        label = "暂停连播" if can_pause else "继续播放" if continuing else "开始连播"
        self.btn_start.setText("继续同步" if syncing else "继续处理" if acting else label)
        color = "#FFFFFF" if self.btn_start.isEnabled() else "#869B99"
        self.btn_start.setIcon(icon("pause" if can_pause else "play", color))
        self._render_progress(snap)
        self._render_retry()

    def _render_progress(self, snap):
        done, total = int(snap.get("done") or 0), int(snap.get("total") or 0)
        complete = bool(snap.get("complete_scan"))
        if complete and total > 0:
            tally = f"视频任务达标 {done}/{total}  ·  {100*done//total}%"
        elif complete:
            tally = "未发现视频任务点"
        else:
            tally = f"已发现 {total} 个视频任务  ·  已达标 {done} 个" if total else ""
        ordinary = int(snap.get("ordinary_total") or 0)
        if ordinary:
            local = f"普通视频本机播完 {int(snap.get('ordinary_done') or 0)}/{ordinary}"
            tally = "    |    ".join(filter(None, (tally, local)))
        self.tally.setText(tally)
        # 章节按需读取，扫描完成之前不能用「已达标 / 已发现」推算全课百分比。
        duration = snap.get("duration") or 0
        position = snap.get("position") or 0
        if complete and total > 0:
            self.progress.setAccessibleName("学习通已确认的视频进度")
            self.progress.setRange(0, total)
            self.progress.setValue(done)
        elif duration > 0:
            self.progress.setAccessibleName("当前视频播放进度")
            self.progress.setRange(0, 1000)
            self.progress.setValue(min(1000, int(1000 * position / duration)))
        self.progress.setVisible((complete and total > 0) or duration > 0)
        current = "   ·   ".join(str(snap[key]) for key in ("chapter", "title") if snap.get(key))
        self.position.setText(current)
        self.position.setToolTip(current)
        self.position.setVisible(bool(current))
        self.time_label.setText(f"本段播放  {_time(position)} / {_time(duration)}" if duration else "")
        self.time_label.setVisible(bool(duration))
        groups = [[] for _ in self.GROUPS]
        for item in snap.get("pending") or []:
            group = {"unknown": 1, "other": 2}.get(item.get("kind"), 0)
            groups[group].append(item)
        for task in snap.get("tasks") or []:
            if task.get("state") in RECEIPTS:
                groups[self.HISTORY].append(task)
                continue
            groups[2].append(task)
            group = {"pending": 0, "unknown": 1, "confirm": 3}.get(task.get("state"))
            if group is not None:
                groups[group].append(task)
        options = _ai_options(self.selected_course)
        # 原清单只遍历一次，同一章节任务显示在两个页签也只会执行一次。
        rows = [*(snap.get("pending") or []), *(snap.get("tasks") or [])]
        selectable = {key: row for row in rows if (key := _selection_key(row, options))}
        if groups != self._groups or self._selectable != selectable:
            self._groups = groups
            self._selectable = selectable
            self._checked.intersection_update(selectable)
            self._list_items()

    def _check_item(self, item, column):
        key = item.data(0, Qt.UserRole)
        if column != 0 or not key or key not in self._selectable:
            return
        if not self.course_combo.isEnabled():
            with QSignalBlocker(self.items):
                item.setCheckState(0, Qt.Checked if key in self._checked else Qt.Unchecked)
            return
        if item.checkState(0) == Qt.Checked:
            self._checked.add(key)
        else:
            self._checked.discard(key)
        self._render_retry()

    def _clear_checks(self):
        if self._checked:
            self._checked.clear()
            self._list_items()

    def _page_keys(self):
        options = _ai_options(self.selected_course)
        return {key for row in self._groups[self.tabs.currentIndex()]
                if (key := _selection_key(row, options))}

    def _quiz_keys(self):
        # 待核实只读复查。仅自动提交模式会将待确认草稿标记为可重试。
        return {key for key, row in self._selectable.items()
                if (key[0] == "retry" and row["type"] == "quiz")
                or (key[0] == "legacy" and row.get("task_type") == "quiz")}

    def _select_quizzes(self):
        if self.tabs.currentIndex() == 2 and self.btn_quizzes.isEnabled():
            self._checked = self._quiz_keys()
            self._list_items()

    def _toggle_all(self):
        keys = self._page_keys()
        if not keys or not self.btn_all.isEnabled():
            return
        checked = not keys.issubset(self._checked)
        if checked:
            self._checked.update(keys)
        else:
            self._checked.difference_update(keys)
        with QSignalBlocker(self.items):
            for i in range(self.items.topLevelItemCount()):
                item = self.items.topLevelItem(i)
                if item.data(0, Qt.UserRole) in keys:
                    item.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
        self._render_retry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange_toolbar()

    def _arrange_toolbar(self):
        # 按实际按钮、提示和页签宽度换行，避免小窗口中挤掉核实结果或操作。
        card = self.tabs.parentWidget()
        margins = self.layout().contentsMargins() + card.layout().contentsMargins()
        space = self.contentsRect().marginsRemoved(margins).width() - 2 * card.frameWidth()
        stacked = self.tabs.sizeHint().width() + self._toolbar.spacing() + self._actions.sizeHint().width() > space
        self._toolbar.setDirection(QBoxLayout.TopToBottom if stacked else QBoxLayout.LeftToRight)

    def _render_retry(self):
        keys = self._page_keys()
        group = self.tabs.currentIndex()
        idle = self.course_combo.isEnabled() and self.selected_course is not None
        options = _ai_options(self.selected_course)
        history = group == self.HISTORY
        rescans = len(self._rescan_rows()) if group == 2 else 0
        self.btn_rescan.setVisible(bool(rescans))
        self.btn_rescan.setEnabled(idle and bool(rescans))
        self.btn_rescan.setText(f"重新识别（{rescans}）")
        quizzes = self._quiz_keys() if group == 2 else set()
        self.btn_quizzes.setVisible(group == 2)
        self.btn_quizzes.setEnabled(idle and bool(quizzes))
        tip = "暂无可补答的测验。"
        if not options["quiz"]:
            tip = "请开启本课的「章节测验」。"
        elif quizzes:
            tip = f"清除所有栏目的勾选，只选中 {len(quizzes)} 份可处理的章节测验。"
            if options["auto_submit"]:
                tip += "包含待确认的测验，点击「处理所选」后自动交卷。"
        elif rescans:
            tip = "旧记录可先点「重新识别」。"
        self.btn_quizzes.setToolTip(tip)
        toggle = "取消全选" if keys and keys.issubset(self._checked) else "全选"
        self.btn_all.setText(toggle)
        self.btn_all.setVisible(not history)
        self.btn_all.setAccessibleName(f"{toggle}{self.GROUPS[group]}")
        self.btn_all.setToolTip(f"仅对「{self.GROUPS[group]}」的 {len(keys)} 个可操作项生效，跨栏相同任务自动去重。")
        self.btn_all.setEnabled(idle and bool(keys))
        count = len(self._checked)
        actions = {k[0] for k in self._checked}
        tooltip = "仅处理勾选项，保留原连播断点。"
        hint = "将在前台打开"
        if actions == {"replay"} or (not count and group in (0, 1) and
                                      all(k[0] == "replay" for k in keys)):
            action = "核实所选" if count and all(not k[2] for k in self._checked) else "重播所选"
            tooltip += "整节条目只核实任务，不播放整节。"
        elif actions == {"verify"} or (not count and keys and all(k[0] == "verify" for k in keys)):
            action, hint = "核实所选", "只读核实"
            tooltip = "仅核实所选任务的提交结果，不会再次交卷或发表。"
        elif actions == {"confirm"} or (not count and group == 3 and not options["auto_submit"]):
            action, hint = "逐份确认", "逐项预览后提交"
        elif (actions == {"legacy"} or (not count and group == 2)) and not (
                options["quiz"] or options["discussion"]):
            action, hint = "识别所选", "本次仅识别"
            tooltip += "开启章节测验或章节讨论后，才能生成答案或回复。"
        else:
            action = "处理所选"
            auto = {k[2] for k in self._checked if k[0] == "retry"}
            for key in self._checked:
                if key[0] == "legacy":
                    kind = self._selectable[key].get("task_type")
                    if kind in ("quiz", "discussion"):
                        auto.add(kind)
                    else:
                        auto.update(k for k in ("quiz", "discussion") if options[k])
            if auto and options["auto_submit"]:
                hint = "可能交卷或发表" if len(auto) == 2 else "可能正式交卷" if "quiz" in auto else "可能公开发表"
                tooltip += hint + "。"
                if "quiz" in auto:
                    tooltip += "测验剩余一次或次数未知时也会交卷。"
            elif auto:
                hint = "先存草稿"
                tooltip += "测验和讨论将保留草稿，在「待确认」中逐项核对后提交。"
            if "confirm" in actions:
                hint = "含逐项确认"
                tooltip += "待确认项需逐项预览并确认。"
        if "replay" in actions and options["popup"]:
            tooltip += "播放时遇到支持的弹题将自动提交。"
        outside = len(self._checked - keys)
        if outside:
            tooltip += f"本次含其他栏的 {outside} 项。"
        self.retry_tip.setText(hint)
        self.retry_tip.setToolTip(tooltip)
        self.retry_tip.setVisible(bool(count) and idle and not history)
        self.btn_retry.setText(f"{action}（{count}）")
        self.btn_retry.setToolTip(tooltip)
        self.btn_retry.setVisible(not history)
        enabled = bool(count and idle and not history)
        self.btn_retry.setEnabled(enabled)
        self.btn_retry.setIcon(icon("refresh", "#FFFFFF" if enabled else "#869B99")
                               if action == "重播所选" else QIcon())
        for btn in self._task_buttons:
            btn.setEnabled(idle)
        self._arrange_toolbar()

    def _review_dialog(self, course, row, action):
        detail = self.engine.video_task_detail(course, row["key"])
        if not detail or any(detail.get(k) != row.get(k) for k in ("key", "state", "type")):
            self._snapshot["message"] = "任务记录已变更，请重新同步课程。"
            self._render()
            return None
        dialog = ChapterReview(self.course_combo.currentText(), detail, action, parent=self,
                               auto_submit=_ai_options(course)["auto_submit"])
        accepted = dialog.exec() == QDialog.Accepted
        answers = dialog.answers
        dialog.deleteLater()
        if not accepted or not action:
            return None
        if action == "confirm":
            if not answers or not detail.get("revision"):
                return None
            return dict(answers=answers, revision=detail["revision"])
        return {}

    def _review(self, row):
        course = self.selected_course
        if not course or not self.course_combo.isEnabled():
            return
        key = row["key"]
        options = _ai_options(course)
        selection = _selection_key(row, options)
        action = selection[0] if selection else None
        # 自动提交的已有草稿通过本行的「交卷 / 发表」按钮显式启动。
        kwargs = ({} if action == "retry" and row["state"] == "confirm" else
                  self._review_dialog(course, row, action))
        if kwargs is None:
            return

        if action == "retry" and not self.engine.video_ai_ready():
            self._model_choice(playback=False)
            return
        # 对话框运行时仍可能收到账号切换、同步或其他作业的信号。
        if (self.selected_course is not course or not self.course_combo.isEnabled()
                or row not in self._snapshot.get("tasks", [])):
            return
        if options != _ai_options(course):
            return
        if self.engine.video_task_action(dict(course), key, action, **kwargs):
            self._job = "task"
            self._snapshot.update(status="正在核实任务" if action == "verify" else "正在处理任务",
                                  message="正在前台打开学习通，仅处理这一个任务。")
            self.busy_changed.emit(True)
        else:
            self._snapshot["message"] = "任务未启动，请检查课程设置并重新同步。"
        self._render()

    def _list_items(self):
        for i, label in enumerate(self.GROUPS):
            self.tabs.setTabText(i, f"{label}  {len(self._groups[i])}")
        group = self.tabs.currentIndex()
        rows = self._groups[group]
        self._task_buttons.clear()
        self.items.clear()
        self.items.setAccessibleName(self.GROUPS[group])
        self.items.setHeaderLabels(["章节与任务", "状态与说明", "操作"])
        self.items.headerItem().setTextAlignment(2, Qt.AlignCenter)
        self.items.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        if group in (1, 2) and self._groups[self.HISTORY]:
            empty = "暂无待核实任务。" if group == 1 else "暂无其他非视频任务。"
            self.empty.setText(empty + "已提交的测验和已发表的讨论可在「提交记录」查看。")
        else:
            self.empty.setText(("需要重播的视频、待补答的测验和讨论会显示在这里。",
                                "暂时无法确认进度的任务会显示在这里。",
                                "章节测验、讨论和其他非视频任务会显示在这里。",
                                "待确认的章节测验和讨论回复会显示在这里。",
                                "学习通确认提交或发表后，测验和讨论会显示在这里。")[group])
        options = _ai_options(self.selected_course)
        for row in rows:
            label = "   ·   ".join(str(row[key]) for key in ("chapter", "title") if row.get(key))
            task = row.get("type") in ("quiz", "discussion") and "state" in row
            reason = row.get("reason") or ""
            key = _selection_key(row, options)
            if task:
                category = TASK_TYPES[row["type"]]
                if row.get("bbs_optional") and row["type"] == "discussion":
                    category += "（选做）"
                state = TASK_STATES.get(row["state"], "待识别")
                if row["state"] == "off":
                    state = "可处理" if key else "未开启"
                    if key and row.get("bbs_optional"):
                        state = "按需参与"
                    reason = "" if key else "请开启本课对应 AI"
                elif row["state"] in ("pending", "confirm") and not key:
                    reason = "请开启本课对应 AI"
                elif row["state"] == "confirm" and key[0] == "retry" and "不同答案" not in reason:
                    state = "待交卷" if row["type"] == "quiz" else "待发表"
                    reason = "处理时自动提交"
                if not reason.startswith(state):
                    reason = "  ·  ".join(filter(None, (state, reason)))
            elif row.get("kind") == "other":
                kind = row.get("task_type")
                category = TASK_TYPES.get(kind) or legacy_hint(row)
                if kind == "homework" and can_rescan(row) and reason == "请在学习通中处理。":
                    reason = "可点「重新识别」核对是否为测验"
                elif kind in ("quiz", "discussion") and not options[kind]:
                    reason = f"请开启本课的「{category}」"
                elif not reason or reason.startswith("非视频任务"):
                    reason = ("需在学习通中处理" if kind in READ_ONLY else
                              "勾选后核对类型" if key else "请重新扫描章节")
            elif row.get("ordinary"):
                category = "普通视频"
            elif key and not key[2]:
                category = "仅核实本节"
            elif row.get("task_type"):
                category = TASK_TYPES.get(row["task_type"], "待识别")
            elif row.get("kind") == "unknown" and not row.get("counted"):
                category = "待核实"
            else:
                category = "视频任务"
            if not reason.startswith(category):
                reason = "  ·  ".join(filter(None, (category, reason)))
            item = QTreeWidgetItem([label, reason])
            if key:
                item.setData(0, Qt.UserRole, key)
                item.setCheckState(0, Qt.Checked if key in self._checked else Qt.Unchecked)
            else:
                item.setFlags(item.flags() & ~Qt.ItemIsUserCheckable)
            for i in range(2):
                item.setToolTip(i, item.text(i))
            color = "#996116" if group != 2 else "#526763"
            if task and row["state"] in RECEIPTS:
                color = "#08776B"
            item.setForeground(1, QColor(color))
            self.items.addTopLevelItem(item)
            if task and row.get("key"):
                text = {"unknown": "核实", "confirm": "预览确认", "pending": "查看处理",
                        "off": "查看处理"}.get(row["state"], "详情") if key else "详情"
                if row["state"] == "confirm" and key and key[0] == "retry":
                    text = "正式交卷" if row["type"] == "quiz" else "公开发表"
                button = FlatButton(text, "ghost")
                # 表格每行已有上下内边距，避免默认 36px 按钮覆盖下一行。
                button.setStyleSheet("QPushButton { min-height:20px; padding:0 2px; }")
                button.setAccessibleName(f"{text} {label}")
                button.clicked.connect(lambda checked=False, r=row: self._review(r))
                self.items.setItemWidget(item, 2, button)
                self._task_buttons.append(button)
        self.items.setColumnHidden(2, not self._task_buttons)
        self._render_retry()
