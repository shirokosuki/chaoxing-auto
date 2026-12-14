"""学期范围离线集成测试。仅使用临时配置、内存数据库和模拟的学习通课程。"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication

from src.config.selection import SelectionStore
from src.config.semester import account_key
from src.core.engine import AutomationEngine
from src.core.signals import signals
from src.db.db import Database
from src.ui.tabs.courses_tab import CoursesTab
from src.ui.tabs.video_tab import VideoTab


LABEL = "2026-2027 第1学期"
CATALOG = [
    ("离散数学", "1", "2"),
    ("离散数学", "1", "9"),   # 同名、同课程、不同班级。
    ("线性代数", "3", "2"),   # 仅班号相同，课程不同。
    ("大学英语", "4", "5"),   # 本学期课程，未勾选作业。
    ("旧学期课程", "6", "7"),
]
CURRENT = {("1", "2"), ("4", "5")}
OLD = {("6", "7")}


def course_rows():
    return [dict(name=name, clazzid=group, cpi="123",
                 href=f"https://mooc1.chaoxing.com/course?courseid={cid}&clazzid={group}&cpi=123")
            for name, cid, group in CATALOG]


def identities(rows):
    return {(row["course_id"], row["clazzid"]) for row in rows}


class SemesterIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.write("selection.json", {
            "courses": ["离散数学", "线性代数", "旧学期课程"],
            "assignments": ["数学练习", "旧练习"],
            "assignment_keys": [["离散数学", "work-2"], ["旧学期课程", "work-7"]],
        })

    def write(self, name, data):
        (self.root / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def setup_account(self, uid="25", *, configured=True):
        cookies = [{"name": "_uid", "value": uid, "domain": ".chaoxing.com"}]
        self.write("auth.json", {"cookies": cookies})
        if configured:
            self.write("semester_courses.json", {
                "owner": account_key("25"), "label": LABEL,
                "catalog": [dict(name=n, course_id=c, clazzid=g) for n, c, g in CATALOG],
                "allowed": sorted(CURRENT),
            })
        self.store = SelectionStore(self.root / "selection.json")
        self.context = Mock()
        self.context.cookies.return_value = cookies
        eng = self.engine = AutomationEngine(
            store=self.store, auth=Mock(), course_finder=Mock(), task_finder=Mock(),
            throttle=Mock(), stealth=Mock(), fetcher=Mock(), reviewer=Mock(), submitter=Mock())
        eng.auth.storage_path = self.root / "auth.json"
        eng.auth._is_valid.return_value = True
        eng._db = self.db
        eng._launch_browser = Mock(return_value=(None, None, self.context))
        eng.course_finder.find_courses.side_effect = lambda context: course_rows()
        eng.task_finder.find_tasks.side_effect = lambda context, course: [
            {"title": "练习", "work_id": "work-" + course["clazzid"], "status": "未交"}]
        eng.video.context = self.context
        self.addCleanup(eng.shutdown)

    def queried_courses(self):
        return [(args.args[1]["name"], args.args[1]["clazzid"])
                for args in self.engine.task_finder.find_tasks.call_args_list]

    def track_widget(self, widget):
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(widget.deleteLater)
        return widget

    def video_courses(self):
        with patch.object(self.engine, "video_active", True):
            return self.engine.video._list()

    def test_assignment_discovery_and_video_use_the_same_class_filter(self):
        self.setup_account()
        semester = self.store.semester
        self.assertTrue(semester.active)
        self.assertEqual(semester.label, LABEL)
        self.assertEqual(set(semester.allowed), CURRENT)
        published = []
        receive = published.extend
        signals.courses_loaded.connect(receive)
        self.addCleanup(signals.courses_loaded.disconnect, receive)
        self.engine._prepare_impl()
        self.assertCountEqual([(c["name"], c["clazzid"]) for c in published],
                              [("离散数学", "2"), ("大学英语", "5")])
        self.assertEqual(self.queried_courses(), [("离散数学", "2")])
        self.assertEqual([task["work_id"] for _, task in self.engine.preview()], ["work-2"])
        self.assertEqual(identities(self.video_courses()), CURRENT)
        self.assertEqual(self.queried_courses(), [("离散数学", "2")])
        self.engine.auth.login_interactive.assert_not_called()
        self.context.new_page.assert_not_called()

    def test_change_invalidates_prepared_work_and_video_selection_but_retains_history(self):
        self.setup_account()
        tab = self.track_widget(VideoTab(engine=self.engine))
        previous = self.store.load()
        self.engine._prepare_impl()
        old_preview = self.engine.preview()
        self.assertTrue(old_preview)
        self.engine.video_courses.emit(self.video_courses())
        tab.course_combo.setCurrentIndex(0)
        self.assertIsNotNone(tab.selected_course)
        self.store.set_semester_courses(OLD)
        self.app.processEvents()
        self.assertEqual(self.engine.prepared_count, 0)
        self.assertEqual(self.engine.preview(), [])
        self.assertEqual(tab.course_combo.count(), 0)
        self.assertIsNone(tab.selected_course)
        with self.assertRaises(RuntimeError):
            self.engine._run_impl(expected=old_preview)
        self.engine.fetcher.parse.assert_not_called()
        self.assertEqual(self.store.load(), previous)
        restored = SelectionStore(self.store.path)
        self.assertEqual(set(restored.semester.allowed), OLD)
        self.assertEqual(identities(self.video_courses()), OLD)
        self.engine.task_finder.find_tasks.reset_mock()
        self.engine._prepare_impl(interactive=False)
        self.assertEqual(self.queried_courses(), [("旧学期课程", "7")])
        self.assertEqual([task["work_id"] for _, task in self.engine.preview()], ["work-7"])
        self.store.set_semester_courses(CURRENT)
        self.engine.task_finder.find_tasks.reset_mock()
        self.engine._prepare_impl()
        self.assertEqual(self.queried_courses(), [("离散数学", "2")])
        self.assertEqual([task["work_id"] for _, task in self.engine.preview()], ["work-2"])

    def test_cached_courses_and_current_edits_leave_hidden_selections_intact(self):
        self.setup_account()
        for row in course_rows():
            self.db.save_course(row["name"], row["href"], row)
        self.write("courses.json", {"courses": course_rows()})
        tab = self.track_widget(CoursesTab(db=self.db, store=self.store,
                                           courses_file=self.root / "courses.json"))

        def shown():
            return {tab.list.item(i).text(): tab.list.item(i).checkState()
                    for i in range(tab.list.count())}

        self.assertEqual(shown(), {"离散数学": Qt.Checked, "大学英语": Qt.Unchecked})
        tab.select_all()
        self.store.set_assignment_keys([("离散数学", "work-2"), ("大学英语", "work-5")],
                                       ["数学练习", "英语练习"])
        self.store.set_semester_courses(OLD)
        tab.reload()
        self.assertEqual(shown(), {"旧学期课程": Qt.Checked})
        self.assertIn(("旧学期课程", "work-7"), self.store.selected_assignment_keys())
        self.assertEqual(len(self.db.list_courses()), len(CATALOG))
        self.store.set_semester_courses(CURRENT)
        self.assertEqual(shown(), {"离散数学": Qt.Checked, "大学英语": Qt.Checked})
        self.assertIn(("大学英语", "work-5"), self.store.selected_assignment_keys())

    def test_same_course_can_switch_to_a_different_class_only(self):
        self.setup_account()
        self.store.set_semester_courses({("1", "9")})
        self.engine._prepare_impl(interactive=False)
        self.assertEqual(self.queried_courses(), [("离散数学", "9")])
        self.assertEqual(self.engine.preview(), [])
        self.assertEqual(identities(self.video_courses()), {("1", "9")})

    def test_login_change_after_preview_blocks_execution_before_opening_work(self):
        self.setup_account()
        self.engine._prepare_impl()
        preview = self.engine.preview()
        self.assertEqual(len(preview), 1)
        self.context.cookies.return_value = [{"name": "_uid", "value": "26", "domain": ".chaoxing.com"}]
        with patch.object(self.engine, "_process_assignment") as process:
            with self.assertRaisesRegex(RuntimeError, "账号"):
                self.engine._run_impl(expected=preview)
            process.assert_not_called()
        self.assertEqual(self.engine.prepared_count, 0)

    def test_configured_account_must_be_verified_before_discovery(self):
        self.setup_account()
        self.context.cookies.return_value = []
        with self.assertRaises(RuntimeError):
            self.engine._prepare_impl()
        self.engine.task_finder.find_tasks.assert_not_called()
        self.assertEqual(self.engine.prepared_count, 0)
        with self.assertRaises(RuntimeError):
            self.video_courses()

    def test_catalog_accepts_cached_urls_but_never_falls_back_to_names(self):
        self.setup_account()
        for row in course_rows():
            self.db.save_course(row["name"], row["href"], row)
        cached = self.db.list_courses()
        cached.append({"name": "离散数学"})
        cached.append({"name": "离散数学", "url": "https://example.invalid/?courseid=1&clazzid=2"})
        cached.append(dict(cached[0]))
        self.assertCountEqual([c["name"] for c in self.store.semester.filter(cached)],
                              ["离散数学", "大学英语"])
        self.assertEqual(self.store.semester.filter([{"name": "离散数学"}]), [])

    def test_partial_sync_keeps_old_classes_and_does_not_auto_include_new_ones(self):
        self.setup_account()
        extra = dict(name="离散数学", clazzid="88", cpi="123",
                     href="https://mooc1.chaoxing.com/course?courseId=1&classId=88&cpi=123")
        self.engine.course_finder.find_courses.side_effect = lambda context: [course_rows()[0], extra]
        self.engine._prepare_impl()
        self.assertEqual(self.queried_courses(), [("离散数学", "2")])
        self.assertEqual(identities(self.video_courses()), {("1", "2")})
        saved = json.loads((self.root / "semester_courses.json").read_text(encoding="utf-8"))
        self.assertEqual(identities(saved["catalog"]), {(c, g) for _, c, g in CATALOG} | {("1", "88")})
        self.assertEqual({tuple(key) for key in saved["allowed"]}, CURRENT)
        self.assertTrue(all(set(row) == {"name", "course_id", "clazzid"} for row in saved["catalog"]))

    def check_unrestricted(self):
        self.assertFalse(self.store.semester.active)
        self.assertEqual(identities(self.video_courses()), {(c, g) for _, c, g in CATALOG})
        self.engine._prepare_impl()
        self.assertCountEqual(self.queried_courses(),
                              [(n, g) for n, _, g in CATALOG if n != "大学英语"])

    def test_missing_configuration_does_not_hide_courses(self):
        self.setup_account(configured=False)
        self.check_unrestricted()

    def test_different_account_does_not_inherit_semester_filter(self):
        self.setup_account(uid="26")
        self.check_unrestricted()


if __name__ == "__main__":
    unittest.main()
