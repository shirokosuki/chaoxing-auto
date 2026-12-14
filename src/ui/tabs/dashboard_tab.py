"""Task overview, scope preview and explicit draft confirmation."""
from __future__ import annotations

from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel,
                               QListWidget, QProgressBar, QSizePolicy, QVBoxLayout, QWidget)

from src.core.signals import signals
from src.core.task import is_readonly_status
from src.ui.widgets.answer_history import AnswerHistoryDialog
from src.ui.theme import icon
from src.ui.widgets.common import Card, FlatButton, PageHeader
from src.utils.paths import resource_path

STATE_LABELS = {
    "video": "视频连播",
    "idle": "空闲", "loginning": "等待登录", "fetching_courses": "同步课程",
    "fetching_assignments": "同步作业", "fetching_questions": "读取题目",
    "answering": "生成答案", "reviewing": "复核中", "submitting": "回填与暂存",
    "paused": "已暂停", "stopping": "正在停止", "stopped": "已停止",
    "error": "运行异常", "finished": "已结束", "ready": "已同步",
}


def _image(name, color, size):
    label = QLabel()
    label.setPixmap(icon(name, color, size).pixmap(size, size))
    label.setAlignment(Qt.AlignCenter)
    return label


class _Artwork(QWidget):
    def __init__(self):
        super().__init__()
        self.svg = QSvgRenderer(str(resource_path("src", "resources", "icons", "study.svg")), self)
        self.svg.setAspectRatioMode(Qt.KeepAspectRatio)
        self.setMinimumWidth(200)

    def paintEvent(self, event):
        painter = QPainter(self)
        self.svg.render(painter)
        painter.end()


class _Link(QFrame):
    """Clickable keyboard-focusable row with label and secondary text."""
    def __init__(self, title, symbol, colors, action, metric=False):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.action = action
        self.title = title
        row = QHBoxLayout(self)
        row.setSpacing(13)
        badge = _image(symbol, colors[0], 23 if metric else 18)
        badge.setStyleSheet(f"background:{colors[1]};border-radius:10px;")
        side = 46 if metric else 34
        badge.setFixedSize(side, side)
        row.addWidget(badge)
        self.value = QLabel()
        self.value.setTextFormat(Qt.PlainText)
        self.value.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        label = QLabel(title)
        if metric:
            self.setObjectName("metric")
            self.setMinimumHeight(86)
            self.setMaximumHeight(108)
            row.setContentsMargins(18, 11, 16, 11)
            block = QVBoxLayout()
            block.setSpacing(1)
            label.setObjectName("muted")
            self.value.setObjectName("number")
            block.addWidget(label)
            block.addWidget(self.value)
            row.addLayout(block, 1)
        else:
            self.setObjectName("shortcut")
            self.setStyleSheet("QFrame#shortcut:hover, QFrame#shortcut:focus {background:#F4F9F8;border-radius:8px;}")
            row.setContentsMargins(3, 4, 2, 4)
            self.value.setObjectName("muted")
            self.value.setAlignment(Qt.AlignVCenter | Qt.AlignRight)
            row.addWidget(label)
            row.addWidget(self.value, 1)
        row.addWidget(_image("chevron", "#829A98", 16))

    def set_value(self, text):
        self.value.setText(str(text))
        self.setAccessibleName(f"{self.title} {text}")

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.action()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter):
            self.action()
        else:
            super().keyPressEvent(event)


class ScopeDialog(QDialog):
    def __init__(self, scope, model, parent=None):
        super().__init__(parent)
        self.setWindowTitle("确认本次任务")
        self.resize(540, 430)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 22, 22, 22)
        lay.setSpacing(14)
        lay.addWidget(PageHeader(f"确认处理 {len(scope)} 份作业", f"使用模型  ·  {model}"))
        self.items = QListWidget()
        for course, task in scope:
            suffix = f"  ·  {task['work_id']}" if task.get("work_id") else ""
            self.items.addItem(f"{course['name']}   /   {task.get('title', '')}{suffix}")
        lay.addWidget(self.items, 1)
        note = QLabel("题目和配图将发送给所选模型。可暂存的作业将回填，可能覆盖原草稿。若网页只有提交按钮，则仅生成本地答案，不修改网页。请在学习通自行核对和提交。")
        note.setWordWrap(True)
        lay.addWidget(note)
        row = QHBoxLayout()
        row.addStretch()
        cancel = FlatButton("取消")
        cancel.clicked.connect(self.reject)
        cancel.setDefault(True)
        row.addWidget(cancel)
        accept = FlatButton("确认开始", "primary")
        accept.setAutoDefault(False)
        accept.clicked.connect(self.accept)
        row.addWidget(accept)
        lay.addLayout(row)


class DashboardTab(QWidget):
    navigate = Signal(str)
    busy_changed = Signal(bool)

    def __init__(self, engine=None, parent=None, *, store=None, db=None, config_manager=None):
        super().__init__(parent)
        self.engine, self.store, self.cm = engine, store, config_manager
        self.db = db
        semester = getattr(store, "semester", None)
        if semester and semester.configured:
            self._has_courses = semester.active and bool(semester.allowed)
        else:
            self._has_courses = bool(db and db.list_courses())
        self._confirming = False
        self._context = {}
        self._last_error = ""
        self._model = ""
        self._model_ready = False
        self.setObjectName("page")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(18)
        self.header = PageHeader("工作台", " ")
        self.update_date()
        self.btn_history = self.header.add(FlatButton("本地答案"))
        self.btn_history.setIcon(icon("logs"))
        self.btn_history.setEnabled(db is not None)
        self.btn_history.clicked.connect(self._show_history)
        self.btn_login = self.header.add(FlatButton("重新登录", "ghost"))
        self.btn_login.setToolTip("登录状态失效时，重新打开学习通登录窗口")
        self.btn_login.clicked.connect(lambda: self.prepare(force_login=True))
        self.state_label = self.header.add(QLabel())
        self.state_label.setObjectName("stateBadge")
        lay.addWidget(self.header)

        hero = QFrame()
        hero.setObjectName("hero")
        hero.setMinimumHeight(178)
        hero.setMaximumHeight(225)
        row = QHBoxLayout(hero)
        row.setContentsMargins(30, 6, 12, 6)
        info = QVBoxLayout()
        info.setSpacing(9)
        info.addStretch()
        self.headline = QLabel()
        self.headline.setObjectName("heroTitle")
        info.addWidget(self.headline)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setTextFormat(Qt.PlainText)
        self.hint.setObjectName("heroHint")
        self.hint.setMaximumHeight(46)
        info.addWidget(self.hint)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.hide()
        info.addWidget(self.progress)
        info.addSpacing(5)
        actions = QHBoxLayout()
        actions.setSpacing(10)
        self.btn_prepare = FlatButton("登录并同步", "primary")
        self.btn_prepare.clicked.connect(lambda: self.prepare())
        self.btn_next = FlatButton("", "primary")
        self.btn_next.clicked.connect(lambda: self.navigate.emit(self._target))
        self.btn_start = FlatButton("开始任务", "primary")
        self.btn_start.setIcon(icon("play", "#FFFFFF"))
        self.btn_start.clicked.connect(self._start)
        self.btn_pause = FlatButton("暂停任务")
        self.btn_pause.clicked.connect(self._pause)
        self.btn_stop = FlatButton("停止任务", "danger")
        self.btn_stop.setIcon(icon("stop", "#B7393E"))
        self.btn_stop.clicked.connect(self._stop)
        for button in (self.btn_start, self.btn_next, self.btn_prepare, self.btn_pause, self.btn_stop):
            button.setMinimumHeight(39)
            actions.addWidget(button)
        actions.addStretch()
        info.addLayout(actions)
        info.addStretch()
        row.addLayout(info, 3)
        row.addWidget(_Artwork(), 2)
        lay.addWidget(hero, 4)

        mint = ("#098372", "#DDF5ED")
        blue = ("#457AD3", "#E8F0FE")
        gold = ("#B77918", "#FFF1D5")
        metrics = QHBoxLayout()
        metrics.setSpacing(16)
        self.stats = []
        for name, label, symbol, colors in [
            ("courses", "已选课程", "courses", mint),
            ("assignments", "已同步作业", "assignments", blue),
            ("assignments", "已选作业", "done", gold),
        ]:
            tile = _Link(label, symbol, colors, lambda key=name: self.navigate.emit(key), True)
            metrics.addWidget(tile, 1)
            self.stats.append(tile)
        lay.addLayout(metrics, 2)

        lower = QHBoxLayout()
        lower.setSpacing(16)
        setup = Card("任务准备")
        setup.layout().setSpacing(6)
        self.steps = []
        for name, title, symbol in [("courses", "选择课程", "book"),
                                    ("assignments", "勾选作业", "clipboard"),
                                    ("llm", "配置模型", "spark")]:
            link = _Link(title, symbol, ("#38766D", "#EBF6F2"),
                         lambda key=name: self.navigate.emit(key))
            self.steps.append(link)
            setup.layout().addWidget(link, 1)
        lower.addWidget(setup, 10)
        activity = Card()
        activity.layout().setContentsMargins(20, 14, 18, 16)
        top = QHBoxLayout()
        title = QLabel("最近动态")
        title.setObjectName("cardTitle")
        top.addWidget(title, 1)
        more = FlatButton("全部日志", "ghost")
        more.clicked.connect(lambda: self.navigate.emit("logs"))
        top.addWidget(more)
        activity.layout().addLayout(top)
        from src.ui.tabs.logs_tab import ActivityFeed
        self.feed = ActivityFeed(db)
        activity.layout().addWidget(self.feed, 1)
        lower.addWidget(activity, 12)
        lay.addLayout(lower, 5)
        if store is not None:
            store.changed.connect(self.refresh)
        signals.courses_loaded.connect(self._courses)
        if engine is not None:
            engine.state_changed.connect(self._on_state)
            engine.job_finished.connect(self._finished)
            engine.progress.connect(self._progress)
            engine.error.connect(self._error)
        self.load_model()

    def update_date(self):
        date = QDate.currentDate()
        day = "一二三四五六日"[date.dayOfWeek()-1]
        self.header.subtitle.setText(date.toString("yyyy 年 M 月 d 日") + f"   星期{day}")

    def _show_history(self):
        dialog = AnswerHistoryDialog(self.db, self)
        dialog.exec()
        dialog.deleteLater()

    def load_model(self):
        if self.cm:
            try:
                cfg = self.cm.to_llm_config(self.cm.active_llm())
                self._model = cfg.model
                self._model_ready = not self.cm.invalid_config and bool(
                    cfg.api_key or cfg.provider in ("local", "ollama", "custom"))
            except (ValueError, OSError):
                self._model_ready = False
        self.steps[2].setToolTip(self._model)
        self.refresh()

    def _courses(self, courses):
        self._has_courses = bool(courses)
        self.refresh()

    def _progress(self, count, total):
        self.progress.setRange(0, total)
        self.progress.setValue(count)
        self.progress.setVisible(total > 0)
        self.refresh()

    def _on_state(self, name, context):
        if not getattr(self.engine, "video_active", False):
            self._context = context or {}
        self.refresh()

    def _error(self, message):
        self._last_error = message
        self.refresh()

    def _finished(self):
        self.progress.hide()
        self.busy_changed.emit(False)
        self.refresh()

    @property
    def busy(self):
        return self._confirming or bool(self.engine and self.engine.running)

    def prepare(self, interactive=True, force_login=False):
        if self.busy or not self.engine:
            return
        self._last_error = ""
        self._context = {}
        if self.engine.prepare(interactive=interactive, force_login=force_login):
            self.busy_changed.emit(True)
            self.refresh()

    def _start(self):
        if not self.engine or self.busy:
            return
        scope = self.engine.preview()
        if not scope or not self._model_ready:
            self.refresh()
            return
        self._confirming = True
        try:
            accepted = ScopeDialog(scope, self._model, self).exec()
        finally:
            self._confirming = False
        if accepted and self.engine.start(expected=scope):
            self._last_error = ""
            self.busy_changed.emit(True)
            self.refresh()

    def _pause(self):
        if self.engine and self.engine.running:
            (self.engine.resume if self.engine.paused else self.engine.pause)()

    def _stop(self):
        if self.engine:
            self.engine.stop()

    def refresh(self):
        eng = self.engine
        state = eng.state.value if eng else "idle"
        busy = bool(eng and eng.running)
        video = bool(eng and getattr(eng, "video_active", False))
        label = STATE_LABELS.get(state, state)
        self.state_label.setText("●  " + label)
        tone = {"idle": "idle", "error": "danger", "paused": "warn", "stopped": "idle"}.get(state, "")
        if self.state_label.property("tone") != tone:
            self.state_label.setProperty("tone", tone)
            self.state_label.style().polish(self.state_label)

        courses = set(self.store.selected_courses()) if self.store else set()
        total = sum(c["name"].strip() in courses for c, a in eng.prepared) if eng else 0
        editable = sum(c["name"].strip() in courses and not is_readonly_status(a.get("status"))
                       for c, a in eng.prepared) if eng else 0
        selected = len(eng.preview()) if eng else 0
        for tile, n in zip(self.stats, (len(courses), total, selected)):
            tile.set_value(n)
        self.steps[0].set_value(f"已选 {len(courses)} 门" if courses else "待选择")
        self.steps[1].set_value(f"已选 {selected} 份" if selected else "待勾选" if total else "待同步")
        self.steps[2].set_value("已配置" if self._model_ready else "待配置")
        self._target = ""
        start = False
        if video:
            self._target = "video"
            heading = "视频连播已暂停" if state == "paused" else label
            hint = "请在「视频连播」页保存并停止任务，再处理作业。"
        elif busy:
            heading = label
            if self.progress.isVisible():
                heading += f"   {self.progress.value()} / {self.progress.maximum()}"
            hint = self._context.get("title") or self._context.get("course") or "请稍候，进度将自动更新。"
            if state == "loginning":
                hint = "请在弹出的学习通窗口中完成登录。"
            if state in ("stopping", "paused"):
                hint = "当前请求结束后生效，请稍候。"
        elif not self._has_courses and not courses:
            heading, hint = "从同步课程开始", "登录学习通，获取你的课程列表，再选择要处理的作业。"
        elif not courses:
            heading, hint = "选择要同步的课程", "前往「我的课程」勾选课程，同步后即可查看对应作业。"
            self._target = "courses"
        elif not total:
            heading, hint = "同步已选课程的作业", f"已选择 {len(courses)} 门课程，获取最新作业后即可勾选。"
        elif not editable:
            heading, hint = "暂无可处理作业", "本次同步的作业均为只读，可到作业清单查看状态。"
            self._target = "courses"
        elif not selected:
            heading, hint = "选择要处理的作业", f"共 {editable} 份可选作业，请从作业清单中勾选本次任务。"
            self._target = "assignments"
        elif not self._model_ready:
            heading, hint = "配置答题模型", "先保存模型设置，再开始处理已勾选的作业。"
            self._target = "llm"
        else:
            heading, hint = "准备开始任务", f"已选 {selected} 份作业。无法暂存时，答案会保留在本地。"
            start = True
        if not busy and state == "error" and self._last_error:
            heading, hint = "任务未完成", self._last_error
        elif not busy and state == "finished" and start:
            heading, hint = "本次任务已结束", "请在学习通检查暂存结果，核对答案后自行提交。"
            if self._context.get("local") or self._context.get("uncertain"):
                local = self._context.get("local", 0)
                uncertain = self._context.get("uncertain", 0)
                heading = "请核对暂存结果" if uncertain else "答案已保存在本地"
                hint = f"仅本地 {local} 份，暂存未确认 {uncertain} 份。点击右上角「本地答案」查看或复制。"
            elif self._context.get("skipped"):
                hint = f"已跳过 {self._context['skipped']} 份作业，请在运行日志中查看原因。"
        self.headline.setText(heading)
        self.hint.setText(hint[:85] + ("…" if len(hint) > 85 else ""))
        self.hint.setToolTip(hint)
        self.btn_pause.setVisible(busy and not video)
        self.btn_stop.setVisible(busy and not video)
        for button in (self.btn_pause, self.btn_stop):
            button.setEnabled(busy and state != "stopping")
        self.btn_pause.setText("继续任务" if state == "paused" else "暂停任务")
        self.btn_pause.setIcon(icon("play" if state == "paused" else "pause"))
        self.btn_start.setVisible(start)
        self.btn_start.setEnabled(start)
        self.btn_login.setVisible(not busy and (self._has_courses or bool(courses) or state == "error"))
        self.btn_login.setEnabled(eng is not None)
        self.btn_next.setVisible(bool(self._target))
        self.btn_next.setText({"courses": "选择课程", "assignments": "勾选作业",
                               "llm": "配置模型", "video": "查看视频连播"}.get(self._target, ""))
        self.btn_prepare.setVisible(not busy)
        self.btn_prepare.setEnabled(eng is not None and not busy)
        self.btn_prepare.setText("刷新作业" if courses else "同步课程" if self._has_courses else "登录并同步课程")
        primary = not self._target and not start
        self.btn_prepare.setProperty("variant", "primary" if primary else "default")
        self.btn_prepare.style().polish(self.btn_prepare)
        self.btn_prepare.setIcon(icon("refresh", "#FFFFFF" if primary else "#326960"))
