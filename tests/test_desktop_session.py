"""离线桌面集成测试。使用真实窗口、线程及临时数据库，模拟所有外部服务。"""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QPushButton

from src.app import DesktopSession, create_app
from src.config.manager import ConfigManager
from src.config.selection import SelectionStore
from src.core.engine import AutomationEngine
from src.core.fetcher import Question
from src.core.state import EngineState
from src.db.db import Database
from src.ui.main_window import MainWindow
from src.ui.pages import build_pages
from src.ui.tabs.dashboard_tab import ScopeDialog


class DesktopSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or create_app([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.config = ConfigManager(root / "config.json", root / ".env")
        self.config.env_path.write_text(
            "LLM_PROVIDER=local\nLLM_MODEL=test-only\nLOCAL_API_KEY=\n", encoding="utf-8")
        self.store = SelectionStore(root / "selection.json")
        self.db = Database(root / "test.db")
        self.addCleanup(self.db.close)

        self.engine = eng = AutomationEngine(
            store=self.store, auth=Mock(), course_finder=Mock(), task_finder=Mock(),
            throttle=Mock(), stealth=Mock(), fetcher=Mock(), reviewer=Mock(), submitter=Mock(),
        )
        eng._db = self.db
        self.pw, self.browser, self.context = Mock(), Mock(), Mock()
        eng._launch_browser = Mock(return_value=(self.pw, self.browser, self.context))
        eng.auth._is_valid.return_value = False

        def login(**kwargs):
            eng.auth._is_valid.return_value = True
            return True

        eng.auth.login_interactive.side_effect = login
        eng.course_finder.find_courses.return_value = [{"name": "英语"}, {"name": "数学"}]
        eng.task_finder.find_tasks.return_value = [
            {"title": "练习", "work_id": "01", "answer_url": "about:blank#01"},
            {"title": "练习", "work_id": "02", "answer_url": "about:blank#02"},
        ]
        eng.fetcher.parse.return_value = [Question("q1", "单选题", "0", "1 + 1 = ?")]
        eng._reviewer.answer_and_cache.return_value = [SimpleNamespace(answer="B")]
        eng.submitter.fill.return_value = 1
        eng.submitter.save.return_value = True
        self.states, self.errors = [], []
        eng.state_changed.connect(lambda state, context: self.states.append(state))
        eng.error.connect(self.errors.append)
        pages = build_pages(engine=eng, db=self.db, config_manager=self.config, store=self.store)
        self.window = MainWindow(pages)
        self.session = DesktopSession(self.window, eng, self.config)
        self.addCleanup(self._close)
        self.dash = self.session.dashboard
        self.courses, self.assignments = self.session.selection_pages
        self.window.show()
        self.app.processEvents()

    def _close(self):
        self.session.timer.stop()
        self.session.date_timer.stop()
        self.engine.shutdown()
        self.app.processEvents()
        self.window.hide()
        self.window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def click(self, button):
        self.assertTrue(button.isVisible() and button.isEnabled(), button.text())
        QTest.mouseClick(button, Qt.LeftButton)

    def wait_for_job(self, state):
        deadline = time.monotonic() + 5
        while self.engine.running and time.monotonic() < deadline:
            QTest.qWait(5)
        self.app.processEvents()
        self.assertEqual(self.errors, [])
        self.assertFalse(self.dash.busy)
        self.assertIsNone(self.engine._job_thread)
        self.assertIs(self.engine.state, state)
        self.assertTrue(self.courses.isEnabled() and self.assignments.isEnabled())
        for cleanup in (self.pw.stop, self.browser.close, self.context.close):
            self.assertEqual(cleanup.call_count, self.engine._launch_browser.call_count)

    def select_one(self):
        self.click(self.dash.btn_prepare)
        self.wait_for_job(EngineState.IDLE)
        self.engine.auth.login_interactive.assert_called_once_with(headless=False)
        self.assertIn("loginning", self.states)
        self.assertIn("fetching_courses", self.states)
        self.engine.task_finder.find_tasks.assert_not_called()
        self.click(self.dash.btn_next)
        self.assertIs(self.window.stack.currentWidget(), self.courses)
        view = self.courses.list
        QTest.mouseClick(view.viewport(), Qt.LeftButton, pos=view.visualItemRect(view.item(1)).center())
        self.assertEqual(self.store.selected_courses(), ["数学"])
        self.click(self.courses.btn_refresh)
        self.assertIs(self.window.stack.currentWidget(), self.dash)
        self.wait_for_job(EngineState.READY)
        self.engine.task_finder.find_tasks.assert_called_once_with(self.context, {"name": "数学"})
        self.assertEqual(self.engine.prepared_count, 2)
        self.assertEqual(self.engine.preview(), [])
        self.assertFalse(self.dash.btn_start.isVisible())
        self.click(self.dash.btn_next)
        self.assertIs(self.window.stack.currentWidget(), self.assignments)
        tree = self.assignments.tree
        item = tree.topLevelItem(0).child(1)
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=tree.visualItemRect(item).center())
        self.assertEqual(self.store.selected_assignment_keys(), [("数学", "02")])
        self.click(self.assignments.btn_next)
        self.assertIs(self.window.stack.currentWidget(), self.dash)
        self.assertEqual([tile.value.text() for tile in self.dash.stats], ["1", "2", "1"])

    def confirm(self, accept):
        rows = []

        def handle_dialog():
            modal = self.app.activeModalWidget()
            if isinstance(modal, ScopeDialog):
                rows.extend(modal.items.item(i).text() for i in range(modal.items.count()))
                # 确认期间遇到定时器触发，不能覆盖正在核对的列表。
                self.session.timer.timeout.emit()
                for button in modal.findChildren(QPushButton):
                    if (button.property("variant") == "primary") == accept:
                        QTest.mouseClick(button, Qt.LeftButton)
                        return
            if modal is not None:
                modal.close()

        QTimer.singleShot(0, handle_dialog)
        self.click(self.dash.btn_start)
        self.assertEqual(len(rows), 1)
        self.assertIn("数学", rows[0])
        self.assertIn("02", rows[0])
        self.assertNotIn("01", rows[0])
        self.assertEqual(self.engine.course_finder.find_courses.call_count, 2)

    def test_login_selection_cancel_and_confirm_draft(self):
        self.select_one()
        eng = self.engine
        self.confirm(False)
        self.assertFalse(self.dash.busy)
        eng.fetcher.parse.assert_not_called()
        eng._reviewer.answer_and_cache.assert_not_called()
        eng.submitter.save.assert_not_called()
        self.confirm(True)
        self.wait_for_job(EngineState.FINISHED)
        self.assertEqual(self.states[-4:], ["fetching_questions", "answering", "submitting", "finished"])
        self.context.new_page.assert_called_once()
        page = self.context.new_page.return_value
        self.assertEqual(page.goto.call_args.args[0], "about:blank#02")
        eng._reviewer.answer_and_cache.assert_called_once()
        eng.submitter.fill.assert_called_once_with(page, eng.fetcher.parse.return_value, {"q1": "B"})
        eng.submitter.save.assert_called_once_with(page)
        eng.submitter.submit.assert_not_called()
        page.close.assert_called_once()
        self.assertIn("暂时保存", self.window.pages["logs"].text.toPlainText())

    def test_scheduled_discovery_and_expired_login(self):
        self.select_one()
        self.window.switch_to("schedule")
        schedule = self.window.pages["schedule"]
        self.click(schedule.t_enabled)
        schedule.sp_interval.setValue(7)
        self.click(schedule.btn_save)
        self.assertTrue(self.session.timer.isActive())
        self.assertEqual(self.session.timer.interval(), 7 * 60000)
        eng = self.engine
        with patch.object(eng, "prepare", wraps=eng.prepare) as prepare:
            for name in ("courses", "assignments"):
                self.window.switch_to(name)
                self.session.timer.timeout.emit()
            prepare.assert_not_called()
            self.window.switch_to("dashboard")
            self.session.timer.timeout.emit()
            self.wait_for_job(EngineState.READY)
            prepare.assert_called_once_with(interactive=False, force_login=False)
            self.assertEqual(eng.task_finder.find_tasks.call_count, 2)
            eng.auth._is_valid.return_value = False
            self.session.timer.timeout.emit()
            self.wait_for_job(EngineState.IDLE)
            self.assertEqual(prepare.call_count, 2)
            prepare.assert_called_with(interactive=False, force_login=False)
        eng.auth.login_interactive.assert_called_once()
        self.assertEqual(eng.course_finder.find_courses.call_count, 3)
        self.assertEqual(eng.preview(), [])
        eng._reviewer.answer_and_cache.assert_not_called()
        eng.submitter.save.assert_not_called()
        eng.submitter.submit.assert_not_called()
        self.window.switch_to("schedule")
        self.click(schedule.t_enabled)
        self.click(schedule.btn_save)
        self.assertFalse(self.session.timer.isActive())

    def test_relogin_even_if_cookies_look_valid(self):
        self.click(self.dash.btn_prepare)
        self.wait_for_job(EngineState.IDLE)
        self.engine.auth.login_interactive.reset_mock()
        self.assertTrue(self.engine.auth._is_valid())
        self.click(self.dash.btn_login)
        self.wait_for_job(EngineState.IDLE)
        self.engine.auth.login_interactive.assert_called_once_with(headless=False)
        self.engine.submitter.submit.assert_not_called()

    def test_exit_waits_for_background_job(self):
        started = threading.Event()
        release = threading.Event()

        def discover(context):
            started.set()
            release.wait(5)
            return []

        self.engine.course_finder.find_courses.side_effect = discover
        self.click(self.dash.btn_prepare)
        # 拦截应用退出，让同一进程中的其余测试仍能使用 QApplication。
        with patch("src.app.QApplication") as application, patch(
                "src.app.QMessageBox.question", side_effect=[QMessageBox.No, QMessageBox.Yes]):
            quit_app = application.instance.return_value.quit
            try:
                self.assertTrue(started.wait(2))
                self.assertFalse(self.assignments.isEnabled())
                self.click(self.window.exit_button)
                self.assertFalse(self.session.exiting)
                self.click(self.window.exit_button)
                self.assertTrue(self.session.exiting)
                self.assertIs(self.engine.state, EngineState.STOPPING)
                quit_app.assert_not_called()
            finally:
                release.set()
            deadline = time.monotonic() + 5
            while self.engine.running and time.monotonic() < deadline:
                QTest.qWait(5)
            self.assertIs(self.engine.state, EngineState.STOPPED)
            self.assertIsNone(self.engine._job_thread)
            self.context.close.assert_called_once()
            self.browser.close.assert_called_once()
            self.pw.stop.assert_called_once()
            quit_app.assert_called_once()


if __name__ == "__main__":
    unittest.main()
