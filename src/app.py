"""Desktop assembly, scheduled discovery and graceful shutdown."""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from src.config.manager import ConfigManager
from src.config.selection import SelectionStore
from src.core.engine import AutomationEngine
from src.db.db import Database
from src.plugins.manager import PluginManager
from src.ui.main_window import MainWindow
from src.ui.pages import build_pages
from src.ui.theme import get_light_palette, get_stylesheet, make_app_icon
from src.ui.tray import TrayIcon
from src.utils.constants import APP_VERSION
from src.utils.paths import setup_runtime_env


def create_app(argv=None) -> QApplication:
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(argv if argv is not None else sys.argv)
    app.setStyle("Fusion")
    if app.platformName() == "offscreen":
        for name in ("msyh.ttc", "msyhbd.ttc"):
            file = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / name
            if file.exists():
                QFontDatabase.addApplicationFont(str(file))
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setPalette(get_light_palette())
    app.setApplicationName("学习通自动作业助手")
    app.setApplicationVersion(APP_VERSION)
    app.setApplicationDisplayName("学习通自动作业助手")
    app.setWindowIcon(make_app_icon())
    app.setStyleSheet(get_stylesheet())
    return app


class DesktopSession(QObject):
    def __init__(self, window, engine, config, tray=None):
        super().__init__(window)
        self.window, self.engine, self.config = window, engine, config
        self.tray = tray
        self.exiting = False
        self.dashboard = window.pages["dashboard"]
        self.video = window.pages["video"]
        self.llm = window.pages["llm"]
        self.selection_pages = [window.pages[k] for k in ("courses", "assignments")]
        for page in self.selection_pages:
            page.refresh_requested.connect(self.manual_refresh)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.scheduled_refresh)
        self.date_timer = QTimer(self)
        self.date_timer.timeout.connect(self.dashboard.update_date)
        self.date_timer.start(60000)
        self.dashboard.busy_changed.connect(self.busy_changed)
        self.video.busy_changed.connect(self.busy_changed)
        window.pages["schedule"].saved.connect(self.update_timer)
        self.llm.saved.connect(self.dashboard.load_model)
        window.exit_requested.connect(self.request_exit)
        self.llm.test_finished.connect(self._finish_exit)
        engine.job_finished.connect(self._finish_exit)
        if tray:
            window.set_tray(tray)
            window.enable_hide_to_tray(True)
            engine.state_changed.connect(tray.update_state)
            engine.video_notice.connect(tray.video_notice)
            tray.messageClicked.connect(self.show_video)
            tray.show()
        self.update_timer()
        if self.config.settings.schedule.auto_start:
            QTimer.singleShot(0, self.scheduled_refresh)

    def manual_refresh(self):
        if self.engine.running:
            return
        self.window.switch_to("dashboard")
        self.dashboard.prepare()

    def show_video(self):
        if self.tray:
            self.tray.show_window()
        self.window.switch_to("video")
        if self.engine.video_active:
            self.engine.video_show()

    def busy_changed(self, busy):
        for page in self.selection_pages:
            page.setEnabled(not busy)
        self.llm.setEnabled(not busy)
        self.video.set_external_busy(busy and not self.engine.video_active)
        self.dashboard.refresh()

    def update_timer(self):
        self.timer.stop()
        settings = self.config.settings.schedule
        if settings.enabled and not self.exiting:
            self.timer.start(max(1, min(1440, settings.interval_minutes)) * 60000)

    def scheduled_refresh(self):
        if (self.exiting or self.dashboard.busy or self.llm.testing
                or QApplication.activeModalWidget() is not None
                or self.window.stack.currentWidget() in self.selection_pages and self.window.isVisible()):
            return
        self.dashboard.prepare(interactive=False)

    def request_exit(self):
        if self.exiting:
            return
        if self.engine.running:
            response = QMessageBox.question(
                self.window, "退出学习通助手", "任务还在运行，是否停止任务并在当前请求结束后退出？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if response != QMessageBox.Yes:
                return
        self.exiting = True
        self.timer.stop()
        self.window.exit_button.setText("退出中")
        self.window.setEnabled(False)
        self.engine.stop()
        self._finish_exit()

    def _finish_exit(self):
        if self.exiting and not self.engine.running and not self.llm.testing:
            if self.tray:
                self.tray.hide()
            QApplication.instance().quit()


def run(argv=None) -> int:
    if "--self-test" in (argv if argv is not None else sys.argv):
        return _self_test()
    app = create_app(argv)
    setup_runtime_env()
    store = SelectionStore()
    config = ConfigManager()
    db = Database()
    plugins = PluginManager()
    plugins.load()
    plugins.init_all()
    engine = AutomationEngine(store=store, plugin_manager=plugins)
    plugins.register_builtin(engine.video)
    pages = build_pages(engine=engine, db=db, config_manager=config,
                        store=store, plugin_manager=plugins)
    window = MainWindow(pages)
    tray = TrayIcon(window) if QSystemTrayIcon.isSystemTrayAvailable() else None
    session = DesktopSession(window, engine, config, tray)
    app.aboutToQuit.connect(engine.shutdown)
    window.show()
    try:
        return app.exec()
    finally:
        db.close()


def _self_test():
    """Offline smoke test for the packaged app. Never use local accounts or plugins."""
    from tempfile import TemporaryDirectory
    from playwright.sync_api import sync_playwright
    from src.core.auth import AuthManager
    from src.utils.paths import is_frozen

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = create_app([])
    if is_frozen():
        setup_runtime_env()
    with TemporaryDirectory() as directory:
        base = Path(directory)
        store = SelectionStore(base / "selection.json")
        config = ConfigManager(base / "config.json")
        db = Database(":memory:")
        engine = AutomationEngine(store=store, auth=AuthManager(base / "auth.json"))
        window = MainWindow(build_pages(engine, db, config, store))
        session = DesktopSession(window, engine, config)
        window.show()
        for key, page in window.pages.items():
            window.switch_to(key)
            app.processEvents()
            if window.stack.currentWidget() is not page or page.grab().isNull():
                return 2
        if len(window.pages) != 8 or "video" not in window.pages or make_app_icon().pixmap(32, 32).isNull():
            return 3
        window.hide()
        db.close()
        with sync_playwright() as pw:
            if not Path(pw.chromium.executable_path).is_file():
                return 4
    return 0


ChaoxingApp = MainWindow
