"""视频页离线验收，所有课程、进度和运行信号均来自测试对象。"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QObject, Signal, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from src.app import DesktopSession, create_app
from src.config.manager import ConfigManager
from src.config.selection import SelectionStore
from src.core.engine import AutomationEngine
from src.db.db import Database
from src.ui.main_window import MainWindow
from src.ui.pages import build_pages
from src.ui.tabs.video_tab import VideoTab


class FakeEngine(QObject):
    video_courses = Signal(list)
    video_update = Signal(dict)
    state_changed = Signal(str, dict)
    job_finished = Signal()

    def __init__(self):
        super().__init__()
        self.running = self.paused = False
        self.started = []
        self.options = []
        self.retried = []
        self.video_set_hidden = Mock()
        self.video_set_muted = Mock()
        self.shown = 0

    def video_sync(self):
        self.running = True
        return True

    def video_start(self, course, *, hidden, muted):
        self.started.append(course)
        self.options.append((hidden, muted))
        self.running = True
        return True

    def video_retry(self, course, targets, *, muted):
        self.retried.append((course, targets, muted))
        self.running = True
        return True

    def pause(self):
        self.paused = True
        self.state_changed.emit("paused", {})

    def resume(self):
        self.paused = False
        self.state_changed.emit("video", {})

    def stop(self):
        self.state_changed.emit("stopping", {})

    def video_show(self):
        self.shown += 1

    def finish(self):
        self.running = self.paused = False
        self.job_finished.emit()


def snapshot():
    return dict(scope="first", status="正在连播", done=36, total=120, complete_scan=True,
                chapter="3.3 联结词", title="视频 6", position=257, duration=1396,
                pending=[
                    dict(kind="manual", section_id="s3", item_id="v5",
                         chapter="3.3 联结词", title="视频 5", reason="需要本人回答弹题"),
                    dict(kind="failed", section_id="s2", item_id="v2",
                         chapter="3.2 命题", title="视频 2", reason="补播后仍未达标"),
                    dict(kind="unknown", section_id="s1", item_id="v1",
                         chapter="2.1 绪论", title="视频 1", reason="进度待核实"),
                    dict(kind="other", section_id="s4", item_id="quiz",
                         chapter="3.10 测试习题", title="测验", reason="非视频任务"),
                ])


class VideoUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or create_app([])

    def setUp(self):
        self.engine = FakeEngine()
        self.tab = tab = VideoTab(engine=self.engine)
        self.window = MainWindow({"video": lambda: tab})
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.window.resize(960, 620)
        self.window.switch_to("video")
        self.window.show()
        self.app.processEvents()
        self.busy = []
        tab.busy_changed.connect(self.busy.append)

    def select(self):
        tab = self.tab
        self.assertFalse(tab.btn_start.isEnabled())
        tab.btn_sync.click()
        self.assertFalse(tab.btn_sync.isEnabled())
        self.engine.video_courses.emit([
            dict(name="离散数学", clazzid="101", scope="first",
                 saved=dict(snapshot(), status="已停止")),
            dict(name="离散数学", clazzid="102", scope="second"),
        ])
        self.engine.finish()
        self.assertEqual(tab.course_combo.currentIndex(), -1)
        self.assertNotEqual(tab.course_combo.itemText(0), tab.course_combo.itemText(1))
        tab.course_combo.setCurrentIndex(0)

    def test_shortcuts_and_compact_layout(self):
        w = self.window
        self.assertEqual((w.width(), w.height()), (960, 620))
        QTest.keyClick(w, Qt.Key_4, Qt.ControlModifier)
        self.assertIs(w.stack.currentWidget(), w.pages["llm"])
        QTest.keyClick(w, Qt.Key_8, Qt.ControlModifier)
        self.assertIs(w.stack.currentWidget(), self.tab)
        self.assertLessEqual(w.nav.visualItemRect(w.nav.item(7)).bottom(), w.nav.viewport().height())
        self.select()
        self.tab.items.topLevelItem(0).setCheckState(0, Qt.Checked)
        self.app.processEvents()
        self.assertEqual((w.width(), w.height()), (960, 620))
        self.assertTrue(self.tab.retry_tip.isVisible())
        self.assertIn("前台", self.tab.retry_tip.text())
        self.assertLess(self.tab.tabs.geometry().right(), self.tab.retry_tip.geometry().left())
        self.assertLess(self.tab.retry_tip.geometry().right(), self.tab.btn_retry.geometry().left())
        self.assertGreaterEqual(self.tab.btn_retry.width(), self.tab.btn_retry.sizeHint().width())
        self.tab.btn_start.click()
        self.engine.video_update.emit(dict(snapshot(), message="请在播放窗口核实后再继续。" * 8))
        self.app.processEvents()
        self.assertEqual((w.width(), w.height()), (960, 620))
        self.assertTrue(self.tab.items.isVisible())
        self.assertGreaterEqual(self.tab.items.height(), 86)
        hero_top = self.tab.status_label.parentWidget().geometry().top()
        for option in (self.tab.check_hidden, self.tab.check_muted):
            self.assertTrue(option.isVisible())
            self.assertGreaterEqual(option.width(), option.sizeHint().width())
            self.assertLess(option.geometry().bottom(), hero_top)

    def test_retry_across_tabs_uses_list_order_and_keeps_resume_location(self):
        self.select()
        tab, engine = self.tab, self.engine
        self.assertFalse(tab.btn_retry.isEnabled())
        tab.tabs.setCurrentIndex(1)
        tab.items.setCurrentItem(tab.items.topLevelItem(0))
        QTest.keyClick(tab.items, Qt.Key_Space)
        tab.tabs.setCurrentIndex(0)
        tab.items.topLevelItem(0).setCheckState(0, Qt.Checked)
        tab.tabs.setCurrentIndex(2)
        self.assertFalse(tab.items.topLevelItem(0).flags() & Qt.ItemIsUserCheckable)
        tab.tabs.setCurrentIndex(1)
        self.assertEqual(tab.items.topLevelItem(0).checkState(0), Qt.Checked)
        self.assertEqual(tab.btn_retry.text(), "重播所选（2）")
        tab.check_muted.click()
        tab.btn_retry.click()
        course, targets, muted = engine.retried[0]
        self.assertEqual(course["scope"], "first")
        self.assertEqual(targets, [("s3", "v5"), ("s1", "v1")])
        self.assertFalse(muted)
        self.assertFalse(tab.check_hidden.isChecked())
        self.assertFalse(tab.check_muted.isChecked())
        engine.video_set_hidden.assert_not_called()
        self.assertFalse(engine.started)
        self.assertFalse(tab.btn_retry.isEnabled())
        self.assertEqual(tab.items.topLevelItem(0).checkState(0), Qt.Unchecked)
        self.assertTrue(self.busy[-1])
        engine.video_update.emit(dict(scope="first", title="视频 5", position=4, status="正在重播"))
        self.assertEqual(tab.selected_course["saved"]["position"], 257)
        tab.btn_start.click()
        self.assertTrue(engine.paused)
        tab.btn_show.click()
        self.assertEqual(engine.shown, 1)
        tab.btn_start.click()
        self.assertFalse(engine.paused)
        tab.btn_stop.click()
        engine.video_update.emit(dict(snapshot(), status="已停止", pending=snapshot()["pending"][1:]))
        engine.finish()
        self.assertFalse(self.busy[-1])
        self.assertEqual(tab.btn_start.text(), "继续播放")
        self.assertEqual(tab.selected_course["saved"]["position"], 257)
        self.assertIn("视频 6", tab.position.text())
        tab.tabs.setCurrentIndex(0)
        self.assertEqual(tab.items.topLevelItemCount(), 1)
        self.assertIn("视频 2", tab.items.topLevelItem(0).text(0))

    def test_retry_whole_unknown_section_only_and_ignore_invalid_ids(self):
        self.select()
        tab, engine = self.tab, self.engine
        rows = [dict(kind="unknown", section_id="s1", item_id="", chapter="绪论"),
                dict(kind="unknown", section_id="s1"),
                dict(kind="unknown", section_id="", item_id="x"),
                dict(kind="unknown", section_id=3, item_id="x"),
                dict(kind="unknown", section_id="s1", item_id="  "),
                dict(kind="unknown", section_id="s1", item_id=1),
                dict(kind="manual", section_id="s2", item_id="")]
        engine.video_update.emit(dict(scope="first", pending=rows))
        self.assertFalse(tab.items.topLevelItem(0).flags() & Qt.ItemIsUserCheckable)
        tab.tabs.setCurrentIndex(1)
        for i in range(1, tab.items.topLevelItemCount()):
            self.assertFalse(tab.items.topLevelItem(i).flags() & Qt.ItemIsUserCheckable)
        section = tab.items.topLevelItem(0)
        self.assertIn("仅核实本节", section.text(0))
        section.setCheckState(0, Qt.Checked)
        self.assertEqual(tab.btn_retry.text(), "核实所选（1）")
        tab.btn_retry.click()
        self.assertEqual(engine.retried[0][1:], ([("s1", "")], True))

    def test_retry_selection_resets_on_class_change_sync_and_resolved_items(self):
        self.select()
        tab, engine = self.tab, self.engine
        tab.items.topLevelItem(1).setCheckState(0, Qt.Checked)
        tab.course_combo.setCurrentIndex(1)
        tab.course_combo.setCurrentIndex(0)
        self.assertEqual(tab.items.topLevelItem(1).checkState(0), Qt.Unchecked)
        tab.items.topLevelItem(1).setCheckState(0, Qt.Checked)
        tab.items.topLevelItem(0).setCheckState(0, Qt.Checked)
        engine.video_update.emit(dict(scope="first", pending=snapshot()["pending"][1:]))
        self.assertEqual(tab.btn_retry.text(), "重播所选（1）")
        self.assertEqual(tab.items.topLevelItem(0).checkState(0), Qt.Checked)
        tab.btn_sync.click()
        self.assertFalse(tab.btn_retry.isEnabled())
        engine.video_courses.emit([dict(name="离散数学", clazzid="101", scope="first", saved=snapshot())])
        engine.finish()
        tab.course_combo.setCurrentIndex(0)
        self.assertEqual(tab.btn_retry.text(), "重播所选（0）")
        self.assertEqual(tab.items.topLevelItem(1).checkState(0), Qt.Unchecked)

    def test_retry_refusal_and_busy_do_not_change_preferences_or_start_job(self):
        self.select()
        tab, engine = self.tab, self.engine
        tab.items.topLevelItem(1).setCheckState(0, Qt.Checked)
        tab.set_external_busy(True)
        self.assertFalse(tab.btn_retry.isEnabled())
        tab.set_external_busy(False)
        engine.video_retry = Mock(return_value=False)
        tab.btn_retry.click()
        self.assertTrue(tab.btn_retry.isEnabled())
        self.assertTrue(tab.check_hidden.isChecked())
        self.assertFalse(self.busy[-1])
        self.assertEqual(tab.items.topLevelItem(1).checkState(0), Qt.Checked)
        tab.btn_start.click()
        self.assertFalse(tab.btn_retry.isEnabled())
        tab.btn_start.click()
        self.assertTrue(engine.paused)
        self.assertFalse(tab.btn_retry.isEnabled())
        tab.btn_retry.click()
        engine.video_retry.assert_called_once()

    def test_options_do_not_send_commands_during_other_jobs_or_sync(self):
        tab, engine = self.tab, self.engine
        tab.set_external_busy(True)
        tab.check_hidden.click()
        tab.check_muted.click()
        tab.set_external_busy(False)
        tab.btn_sync.click()
        tab.check_hidden.click()
        tab.check_muted.click()
        engine.video_set_hidden.assert_not_called()
        engine.video_set_muted.assert_not_called()
        self.assertEqual(engine.shown, 0)

    def test_video_preferences_before_play_and_between_courses(self):
        tab, engine = self.tab, self.engine
        self.assertTrue(tab.check_hidden.isChecked())
        self.assertTrue(tab.check_muted.isChecked())
        tab.check_hidden.click()
        self.select()
        tab.check_muted.click()
        engine.video_set_hidden.assert_not_called()
        engine.video_set_muted.assert_not_called()
        tab.btn_start.click()
        self.assertEqual(engine.options, [(False, False)])
        tab.check_hidden.click()
        engine.video_set_hidden.assert_called_once_with(True)
        engine.video_set_muted.assert_not_called()
        tab.btn_start.click()
        self.assertTrue(engine.paused)
        tab.check_muted.click()
        engine.video_set_muted.assert_called_once_with(True)
        tab.check_hidden.click()
        engine.video_set_hidden.assert_called_with(False)
        self.assertEqual(engine.video_set_hidden.call_count, 2)
        tab.btn_stop.click()
        self.assertFalse(tab.check_hidden.isEnabled())
        self.assertFalse(tab.check_muted.isEnabled())
        engine.finish()
        tab.course_combo.setCurrentIndex(1)
        tab.btn_start.click()
        self.assertEqual(engine.options[-1], (False, True))

    def test_show_and_window_feedback_preserve_mute_and_progress(self):
        self.select()
        tab, engine = self.tab, self.engine
        tab.btn_start.click()
        self.assertEqual(engine.options, [(True, True)])
        engine.video_update.emit(snapshot())
        tab.btn_show.click()
        self.assertFalse(tab.check_hidden.isChecked())
        self.assertTrue(tab.check_muted.isChecked())
        self.assertEqual(engine.shown, 1)
        engine.video_set_hidden.assert_not_called()
        tab.check_hidden.click()
        tab.btn_start.click()
        self.assertTrue(engine.paused)
        engine.video_update.emit({"window_hidden": False})
        self.assertFalse(tab.check_hidden.isChecked())
        self.assertTrue(tab.check_muted.isChecked())
        engine.video_set_hidden.assert_called_once_with(True)
        engine.video_set_muted.assert_not_called()
        self.assertEqual(engine.shown, 1)
        self.assertTrue(engine.paused)
        self.assertIn("30%", tab.tally.text())
        engine.finish()
        self.assertNotIn("window_hidden", tab.selected_course["saved"])
        self.assertEqual(tab.selected_course["saved"]["done"], 36)

    def test_course_isolation_and_lists(self):
        self.select()
        tab = self.tab
        self.assertIn("30%", tab.tally.text())
        self.assertIn("04:17 / 23:16", tab.time_label.text())
        self.assertEqual(tab.btn_start.text(), "继续播放")
        self.assertEqual(tab.items.topLevelItemCount(), 2)
        tab.tabs.setCurrentIndex(1)
        self.assertEqual(tab.items.topLevelItem(0).text(1), "进度待核实")
        tab.tabs.setCurrentIndex(2)
        self.assertEqual(tab.items.topLevelItem(0).text(1), "非视频任务")
        tab.course_combo.setCurrentIndex(1)
        self.engine.video_update.emit(snapshot())
        self.assertEqual(tab.items.topLevelItemCount(), 0)
        self.assertEqual(tab.btn_start.text(), "开始连播")
        self.assertEqual(tab.tally.text(), "")
        tab.btn_start.click()
        self.assertEqual(self.engine.started[0]["clazzid"], "102")
        self.engine.video_update.emit(dict(scope="second", done=5, total=5, complete_scan=False))
        self.assertNotIn("100%", tab.tally.text())
        self.assertFalse(tab.progress.isVisible())
        self.engine.video_update.emit(dict(scope="second", position=15, duration=60))
        self.assertEqual(tab.progress.accessibleName(), "当前视频播放进度")
        self.assertTrue(tab.progress.isVisible())
        self.assertEqual(tab.progress.value()/tab.progress.maximum(), 0.25)
        self.assertNotIn("%", tab.tally.text())
        self.engine.finish()
        self.engine.state_changed.emit("loginning", {})
        self.assertEqual(tab.course_combo.count(), 0)

    def test_busy_pause_stop_wait_for_finish(self):
        self.select()
        tab = self.tab
        tab.set_external_busy(True)
        self.assertFalse(tab.btn_start.isEnabled())
        self.assertFalse(tab.btn_sync.isEnabled())
        tab.set_external_busy(False)
        tab.btn_start.click()
        tab.btn_start.click()
        self.assertTrue(self.engine.paused)
        self.assertFalse(tab.course_combo.isEnabled())
        self.assertEqual(tab.btn_start.text(), "继续播放")
        tab.btn_show.click()
        self.assertEqual(self.engine.shown, 1)
        tab.btn_start.click()
        self.assertFalse(self.engine.paused)
        self.assertEqual(len(self.engine.started), 1)
        tab.btn_stop.click()
        self.assertFalse(tab.btn_start.isEnabled())
        self.assertFalse(tab.btn_stop.isEnabled())
        self.assertEqual(self.busy, [True, False, True])
        self.engine.finish()
        self.assertEqual(self.busy, [True, False, True, False])
        self.assertTrue(tab.course_combo.isEnabled())
        self.assertEqual(tab.status_label.text(), "已停止")
        tab.course_combo.setCurrentIndex(1)
        tab.course_combo.setCurrentIndex(0)
        self.assertEqual(tab.status_label.text(), "已停止")

    def test_sync_error_and_account_change_clear_old_details(self):
        self.select()
        tab = self.tab
        self.assertEqual(tab.status_label.text(), "上次连播记录")
        tab.btn_sync.click()
        self.assertEqual(tab.items.topLevelItemCount(), 0)
        self.engine.video_courses.emit([])
        self.engine.video_update.emit(dict(status="同步失败", message="登录已失效"))
        self.engine.finish()
        self.assertEqual(tab.status_label.text(), "同步失败")
        self.assertEqual(tab.hint.text(), "登录已失效")
        self.assertFalse(tab.btn_start.isEnabled())
        self.assertTrue(tab.btn_sync.isEnabled())
        self.engine.video_courses.emit([dict(name="离散数学", clazzid="101", scope="other", saved=snapshot())])
        tab.course_combo.setCurrentIndex(0)
        self.assertEqual(tab.items.topLevelItemCount(), 0)
        self.assertEqual(tab.tally.text(), "")

    def test_account_change_mid_play_only_retains_error_message(self):
        self.select()
        self.tab.btn_start.click()
        self.engine.video_courses.emit([])
        self.engine.video_update.emit(dict(status="连播中断", message="账号已变化"))
        self.engine.video_update.emit(snapshot())
        self.engine.finish()
        self.assertEqual(self.tab.hint.text(), "账号已变化")
        self.assertEqual(self.tab.items.topLevelItemCount(), 0)
        self.assertEqual(self.tab.position.text(), "")
        self.assertEqual(self.tab.tally.text(), "")

    def test_stop_does_not_hide_storage_failure(self):
        self.select()
        self.tab.btn_start.click()
        self.tab.btn_stop.click()
        self.engine.video_update.emit(dict(status="进度未能保存", message="请检查磁盘空间。"))
        self.engine.finish()
        self.tab.course_combo.setCurrentIndex(1)
        self.tab.course_combo.setCurrentIndex(0)
        self.assertEqual(self.tab.status_label.text(), "进度未能保存")
        self.assertEqual(self.tab.hint.text(), "请检查磁盘空间。")


class VideoSessionTests(unittest.TestCase):
    def test_real_worker_pause_keeps_assignment_snapshot_and_blocks_timer(self):
        app = QApplication.instance() or create_app([])
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        db = Database(":memory:")
        self.addCleanup(db.close)
        store = SelectionStore(root / "selection.json")
        store.set_courses(["原课程"])
        config = ConfigManager(root / "config.json", root / ".env")
        eng = AutomationEngine(store=store, auth=Mock())
        eng._db = db
        eng._prepared = [({"name": "原课程"}, {"title": "原作业", "work_id": "42"})]
        eng.prepare = Mock(return_value=False)
        eng.video.sync = lambda: eng.video_courses.emit(
            [dict(name="离散数学", clazzid="101", scope="first")])
        received_options = []

        def play(course, **options):
            received_options.append(options)
            eng.video_update.emit(snapshot())
            eng.video_checkpoint(eng.video, "需要本人验证")

        eng.video.start = play
        w = MainWindow(build_pages(eng, db, config, store))
        session = DesktopSession(w, eng, config)
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.hide)
        self.addCleanup(session.timer.stop)
        self.addCleanup(session.date_timer.stop)
        self.addCleanup(eng.shutdown)
        w.switch_to("video")
        w.show()
        app.processEvents()
        tab = session.video

        def wait(condition):
            until = time.monotonic() + 5
            while not condition() and time.monotonic() < until:
                QTest.qWait(5)
            app.processEvents()
            self.assertTrue(condition())

        tab.btn_sync.click()
        wait(lambda: not eng.running)
        tab.course_combo.setCurrentIndex(0)
        tab.check_hidden.click()
        tab.btn_start.click()
        wait(lambda: eng.paused and tab.status_label.text() == "已暂停")
        self.assertEqual(received_options, [dict(hidden=False, muted=True)])
        self.assertFalse(w.pages["assignments"].isEnabled())
        self.assertFalse(session.dashboard.btn_start.isEnabled())
        self.assertFalse(tab.course_combo.isEnabled())
        self.assertFalse(eng.start())
        session.timer.timeout.emit()
        eng.prepare.assert_not_called()
        tab.btn_stop.click()
        wait(lambda: not eng.running)
        self.assertTrue(w.pages["assignments"].isEnabled())
        self.assertTrue(tab.course_combo.isEnabled())
        self.assertEqual(store.selected_courses(), ["原课程"])
        self.assertEqual(eng.prepared[0][1]["title"], "原作业")
        session.timer.timeout.emit()
        eng.prepare.assert_called_once_with(interactive=False, force_login=False)

        tab.check_hidden.setChecked(True)
        tab.items.topLevelItem(1).setCheckState(0, Qt.Checked)
        tab.btn_retry.click()
        wait(lambda: eng.paused and tab.status_label.text() == "已暂停")
        self.assertEqual(received_options[-1], dict(hidden=False, muted=True, targets=(("s2", "v2"),)))
        self.assertFalse(tab.check_hidden.isChecked())
        self.assertFalse(w.pages["assignments"].isEnabled())
        tab.btn_stop.click()
        wait(lambda: not eng.running)
        self.assertTrue(w.pages["assignments"].isEnabled())


if __name__ == "__main__":
    unittest.main()
