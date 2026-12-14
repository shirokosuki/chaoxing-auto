# -*- coding: utf-8 -*-
"""列表定时刷新设置。保存后通知应用更新计时器。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QScrollArea, QSpinBox,
                               QVBoxLayout, QWidget)

from src.config.manager import ConfigManager
from src.config.models import ScheduleSettings
from src.ui.theme import icon
from src.ui.widgets.common import Card, FlatButton, PageHeader, Toggle
from src.utils.paths import CONFIG_PATH


class _Switch(Toggle):
    """保留 QCheckBox 键盘与辅助功能，自绘轨道和滑块。"""

    def __init__(self):
        super().__init__()
        self.setFixedSize(46, 28)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self.hasFocus():
            painter.setPen(QPen(QColor("#087F70"), 1))
            painter.drawRoundedRect(1, 1, 44, 26, 13, 13)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#087F70" if self.isChecked() else "#A5B7B6"))
        painter.drawRoundedRect(3, 3, 40, 22, 11, 11)
        painter.setBrush(Qt.white)
        painter.drawEllipse(24 if self.isChecked() else 6, 6, 16, 16)
        painter.end()


def _option(title, subtitle, control):
    row = QHBoxLayout()
    row.setSpacing(20)
    text = QVBoxLayout()
    text.setSpacing(5)
    name = QLabel(title)
    name.setObjectName("cardTitle")
    name.setBuddy(control)
    desc = QLabel(subtitle)
    desc.setObjectName("muted")
    desc.setWordWrap(True)
    text.addWidget(name)
    text.addWidget(desc)
    row.addLayout(text, 1)
    control.setAccessibleName(title)
    row.addWidget(control)
    return row


class ScheduleTab(QWidget):
    saved = Signal()

    def __init__(self, config_manager=None, config_path: str = str(CONFIG_PATH), parent=None):
        super().__init__(parent)
        self.cm = config_manager or ConfigManager(config_path)
        self.cm.load()
        self.setObjectName("page")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(18)
        header = PageHeader("定时刷新", "自动更新课程列表和已选课程下的作业列表。")
        self.btn_save = header.add(FlatButton("保存设置", "primary"))
        self.btn_save.setIcon(icon("check", "#FFFFFF"))
        lay.addWidget(header)

        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(18)
        scroll.setWidget(content)
        lay.addWidget(scroll, 1)

        self.t_enabled = _Switch()
        self.sp_interval = QSpinBox()
        self.sp_interval.setRange(1, 1440)
        self.sp_interval.setSuffix(" 分钟")
        self.sp_interval.setMinimumWidth(140)
        self.t_auto = _Switch()
        settings = Card()
        settings.layout().setSpacing(18)
        rows = [
            ("按间隔刷新", "程序运行期间定期检查课程和作业。", self.t_enabled),
            ("刷新间隔", "可设为 1 至 1440 分钟。", self.sp_interval),
            ("启动时刷新", "每次打开程序时刷新一次，可单独开启。", self.t_auto),
        ]
        for index, row in enumerate(rows):
            if index:
                divider = settings.add(QFrame())
                divider.setFixedHeight(1)
                divider.setStyleSheet("background: #E4ECEA;")
            settings.layout().addLayout(_option(*row))
        body.addWidget(settings)

        notice = Card()
        line = QHBoxLayout()
        line.setSpacing(10)
        clock = QLabel()
        clock.setPixmap(icon("clock", "#087F70").pixmap(20, 20))
        line.addWidget(clock)
        self.status = QLabel()
        self.status.setObjectName("cardTitle")
        self.status.setWordWrap(True)
        line.addWidget(self.status, 1)
        notice.layout().addLayout(line)
        note = notice.add(QLabel("未登录时会跳过刷新。定时刷新不会生成答案、暂存或提交作业。"))
        note.setObjectName("muted")
        note.setWordWrap(True)
        body.addWidget(notice)
        body.addStretch(1)

        s = self.cm.settings.schedule
        self.t_enabled.setChecked(s.enabled)
        self.sp_interval.setValue(s.interval_minutes)
        self.t_auto.setChecked(s.auto_start)
        self._update_summary()
        if self.cm.invalid_config:
            self.status.setText("配置文件格式有误，保存时会备份原文件。")
        self.t_enabled.toggled.connect(self._update_summary)
        self.t_auto.toggled.connect(self._update_summary)
        self.sp_interval.valueChanged.connect(self._update_summary)
        self.btn_save.clicked.connect(self._on_save)

    def _values(self):
        return ScheduleSettings(enabled=self.t_enabled.isChecked(),
                                interval_minutes=self.sp_interval.value(),
                                auto_start=self.t_auto.isChecked())

    def _update_summary(self):
        values = self._values()
        self.sp_interval.setEnabled(values.enabled)
        actions = []
        if values.auto_start:
            actions.append("启动时刷新一次")
        if values.enabled:
            actions.append(f"每 {values.interval_minutes} 分钟刷新")
        prefix = "未保存  ·  " if values != self.cm.settings.schedule else ""
        self.status.setText(prefix + ("，".join(actions) or "自动刷新已关闭"))

    def save(self) -> str:
        old = self.cm.settings.schedule
        self.cm.settings.schedule = self._values()
        try:
            path = self.cm.save()
        except OSError:
            self.cm.settings.schedule = old
            raise
        self._update_summary()
        self.status.setText("已保存  ·  " + self.status.text())
        self.saved.emit()
        return path

    def _on_save(self):
        try:
            self.save()
        except OSError:
            self.status.setText("保存失败，请检查配置目录的写入权限。")
