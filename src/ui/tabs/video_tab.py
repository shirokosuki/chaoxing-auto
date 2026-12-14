"""课程视频连播。选课和进度只来自本次核实过的账号，不读作业勾选。"""
from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QHBoxLayout,
                               QHeaderView, QLabel, QProgressBar, QSizePolicy, QTabBar,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from src.ui.theme import icon
from src.ui.widgets.common import Card, FlatButton, PageHeader, Toggle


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


def _retry_key(row):
    """空任务编号只代表待核实的整节，缺少编号的旧记录不能按标题猜测。"""
    section, item = row.get("section_id"), row.get("item_id")
    if not isinstance(section, str) or not section.strip() or not isinstance(item, str):
        return None
    if row.get("kind") not in ("manual", "failed", "unknown"):
        return None
    if item.strip() or (item == "" and row["kind"] == "unknown"):
        return section, item
    return None


class VideoTab(QWidget):
    """Playwright 操作均交给引擎，界面仅接收对应班级的快照。"""

    busy_changed = Signal(bool)
    GROUPS = ("待处理视频", "待核实", "非视频任务")

    def __init__(self, engine=None, parent=None, *, db=None):
        super().__init__(parent)
        self.engine = engine
        self._external_busy = False
        self._job = ""
        self._stopping = False
        self._courses = []
        self._snapshot = {}
        self._groups = [[], [], []]
        self._checked = set()
        self.setObjectName("page")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(16)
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

        hero = QFrame()
        hero.setObjectName("hero")
        info = QVBoxLayout(hero)
        info.setContentsMargins(23, 18, 23, 18)
        info.setSpacing(10)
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
            QTabBar::tab { background:transparent;color:#57716F;padding:8px 14px;
                           border-bottom:2px solid transparent; }
            QTabBar::tab:hover { background:#F0F8F5; }
            QTabBar::tab:selected { color:#067666;font-weight:600;border-bottom-color:#087F70; }
        """)
        for group in self.GROUPS:
            self.tabs.addTab(group)
        self.tabs.currentChanged.connect(self._list_items)
        actions = QHBoxLayout()
        actions.addWidget(self.tabs)
        actions.addStretch()
        self.retry_tip = _label("muted")
        self.retry_tip.setText("将在前台打开播放窗口")
        actions.addWidget(self.retry_tip)
        self.btn_retry = FlatButton("重播所选（0）", "primary")
        self.btn_retry.setToolTip("仅处理勾选项，保留连播断点和静音设置。整节条目只核实任务，不播放整节。")
        self.btn_retry.clicked.connect(self._retry)
        actions.addWidget(self.btn_retry)
        card.layout().addLayout(actions)
        self.items = QTreeWidget()
        self.items.setRootIsDecorated(False)
        self.items.setUniformRowHeights(True)
        self.items.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.items.setColumnCount(2)
        self.items.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.items.header().setStretchLastSection(False)
        self.items.header().resizeSection(1, 224)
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
            subtitle = "按章节顺序播放未达标的视频，进度以学习通确认为准。"
        self.header.subtitle.setText(subtitle)
        self.header.subtitle.show()
        self._courses = [dict(c) for c in courses]
        with QSignalBlocker(self.course_combo):
            self.course_combo.clear()
            for course in self._courses:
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
        self._snapshot = dict(course.get("saved") or {})
        self._render()

    def _retry(self):
        if not self.btn_retry.isEnabled():
            return
        # 按待处理清单的原始顺序提交，不受勾选次序和当前页签影响。
        keys = map(_retry_key, self._snapshot.get("pending") or [])
        targets = list(dict.fromkeys(key for key in keys if key in self._checked))
        if targets and self.engine.video_retry(dict(self.selected_course), targets,
                                               muted=self.check_muted.isChecked()):
            self._job = "play"
            self._sync_hidden(False)
            self._clear_checks()
            self._snapshot.update(status="正在核对所选任务", message="正在前台打开播放窗口，保留原连播断点。")
            self.busy_changed.emit(True)
            self._render()

    def _sync(self):
        if not self._job and self.engine.video_sync():
            self._job = "sync"
            self.load_courses([])
            self.busy_changed.emit(True)

    def _toggle(self):
        if self._job == "play" or (self._job == "sync" and self.engine.paused):
            (self.engine.resume if self.engine.paused else self.engine.pause)()
        elif self.selected_course and not self._job:
            if self.engine.video_start(dict(self.selected_course), hidden=self.check_hidden.isChecked(),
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
            if self._job == "play" and self.selected_course:
                self.selected_course["saved"] = dict(self._snapshot)
            self._job = ""
            self._stopping = False
            self.busy_changed.emit(False)
        self._render()

    def _render(self):
        selected = self.selected_course is not None
        playing = self._job == "play"
        syncing = self._job == "sync"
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
        elif not hint and not playing:
            hint = "启动时会核对学习通进度，自动跳过已达标视频。"
        self.status_label.setText(status)
        self.status_label.setToolTip(status)
        self.hint.setText(hint)
        self.hint.setToolTip(hint)
        self.hint.setVisible(bool(hint))
        self.course_combo.setEnabled(idle and bool(self._courses))
        self.btn_sync.setEnabled(idle)
        self.check_hidden.setEnabled(not self._stopping)
        self.check_muted.setEnabled(not self._stopping)
        self.btn_stop.setVisible(bool(self._job))
        self.btn_stop.setEnabled(not self._stopping)
        self.btn_stop.setText("停止同步" if syncing else "保存并停止连播")
        self.btn_show.setVisible(playing or paused)
        self.btn_show.setEnabled(not self._stopping)
        self.btn_start.setVisible(not syncing or paused)
        self.btn_start.setEnabled((playing or paused or (idle and selected)) and not self._stopping)
        can_pause = playing and not paused
        continuing = paused or (snap.get("title") and not snap.get("finished"))
        label = "暂停连播" if can_pause else "继续播放" if continuing else "开始连播"
        self.btn_start.setText("继续同步" if syncing else label)
        color = "#FFFFFF" if self.btn_start.isEnabled() else "#869B99"
        self.btn_start.setIcon(icon("pause" if can_pause else "play", color))
        self._render_progress(snap)
        self._render_retry()

    def _render_progress(self, snap):
        done, total = int(snap.get("done") or 0), int(snap.get("total") or 0)
        complete = bool(snap.get("complete_scan"))
        if complete and total > 0:
            self.tally.setText(f"已达标 {done} / {total} 个视频    ·    {100*done//total}%")
        elif complete:
            self.tally.setText("未发现视频任务点")
        else:
            self.tally.setText(f"已发现 {total} 个视频    ·    已达标 {done} 个" if total else "")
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
        groups = [[], [], []]
        for item in snap.get("pending") or []:
            group = {"unknown": 1, "other": 2}.get(item.get("kind"), 0)
            groups[group].append(item)
        if groups != self._groups:
            self._groups = groups
            self._checked.intersection_update(map(_retry_key, snap.get("pending") or []))
            self._list_items()

    def _check_item(self, item, column):
        key = item.data(0, Qt.UserRole)
        if column != 0 or not key:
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

    def _render_retry(self):
        count = len(self._checked)
        action = "核实所选" if count and all(not item for _, item in self._checked) else "重播所选"
        enabled = bool(count and self.selected_course and self.course_combo.isEnabled())
        self.btn_retry.setText(f"{action}（{count}）")
        self.btn_retry.setEnabled(enabled)
        self.btn_retry.setIcon(icon("refresh", "#FFFFFF" if enabled else "#869B99"))
        self.retry_tip.setVisible(enabled)

    def _list_items(self):
        for i, label in enumerate(self.GROUPS):
            self.tabs.setTabText(i, f"{label}  {len(self._groups[i])}")
        group = self.tabs.currentIndex()
        rows = self._groups[group]
        self.items.clear()
        self.items.setAccessibleName(self.GROUPS[group])
        self.items.setHeaderLabels(["章节与任务", "原因" if group != 2 else "任务说明"])
        self.items.setVisible(bool(rows))
        self.empty.setVisible(not rows)
        self.empty.setText(("需要本人操作或补播后仍未达标的视频会显示在这里。", "暂时无法确认进度的任务会显示在这里。",
                            "文档、测验等非视频任务会在这里单独列出。")[group])
        for row in rows:
            label = "   ·   ".join(str(row[key]) for key in ("chapter", "title") if row.get(key))
            key = _retry_key(row)
            if key and not key[1]:
                label = f"仅核实本节   ·   {label}"
            item = QTreeWidgetItem([label, row.get("reason") or ""])
            if key:
                item.setData(0, Qt.UserRole, key)
                item.setCheckState(0, Qt.Checked if key in self._checked else Qt.Unchecked)
            else:
                item.setFlags(item.flags() & ~Qt.ItemIsUserCheckable)
            for i in range(2):
                item.setToolTip(i, item.text(i))
            item.setForeground(1, QColor("#996116" if group != 2 else "#526763"))
            self.items.addTopLevelItem(item)
