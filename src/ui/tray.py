# -*- coding: utf-8 -*-
"""系统托盘：最小化到托盘、右键菜单（显示主窗口 / 退出）、运行态 tooltip。"""
from __future__ import annotations

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from src.ui.tabs.dashboard_tab import STATE_LABELS
from src.ui.theme import make_app_icon

APP_TITLE = "学习通自动作业助手"


class TrayIcon(QSystemTrayIcon):
    def __init__(self, window=None, parent=None):
        super().__init__(parent)
        self._window = window
        self.setIcon(make_app_icon())
        self.setToolTip(APP_TITLE)

        self._menu = QMenu()
        act_show = QAction("显示主窗口", self._menu)
        act_show.triggered.connect(self.show_window)
        self._menu.addAction(act_show)
        self._menu.addSeparator()
        act_quit = QAction("退出", self._menu)
        act_quit.triggered.connect(self.quit_app)
        self._menu.addAction(act_quit)
        self.setContextMenu(self._menu)

        self.activated.connect(self._on_activated)

    def show_window(self) -> None:
        w = self._window
        if w is not None:
            w.showNormal()
            w.raise_()
            w.activateWindow()

    def quit_app(self) -> None:
        if hasattr(self._window, "exit_requested"):
            self._window.exit_requested.emit()
        else:
            QApplication.instance().quit()

    def _on_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_window()

    def video_notice(self, reason):
        self.setToolTip(f"视频连播已暂停 — {reason}")
        if self.supportsMessages():
            self.showMessage("视频连播已暂停", reason, QSystemTrayIcon.Information, 12000)

    def update_state(self, state_name: str, context: dict = None) -> None:
        """运行时在托盘 tooltip 显示当前状态（7.2）。"""
        label = STATE_LABELS.get(state_name, str(state_name))
        if label:
            self.setToolTip(f"{APP_TITLE} — {label}")
        else:
            self.setToolTip(APP_TITLE)
