"""学期范围界面离线验收。名单、勾选和缓存均为模拟数据。"""
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from src.app import create_app
from src.config.selection import SelectionStore
from src.config.semester import account_key
from src.core.signals import signals
from src.ui.main_window import MainWindow
from src.ui.tabs.courses_tab import CoursesTab, SemesterDialog


class FakeStore(QObject):
    changed = Signal()
    semester_changed = Signal()

    def __init__(self):
        super().__init__()
        self.semester = SimpleNamespace(
            active=True, configured=True, label="2026–2027 学年第一学期",
            catalog=[
                dict(name="离散数学", course_id="1", clazzid="101"),
                dict(name="离散数学", course_id="1", clazzid="109"),
                dict(name="大学英语", course_id="2", clazzid="202"),
                dict(name="云计算导论", course_id="3", clazzid="303"),
            ],
            allowed=frozenset({("1", "101"), ("2", "202")}),
            filter=Mock(side_effect=self._filter),
        )
        self.courses = ["大学英语"]
        self.set_courses = Mock(side_effect=self._set_courses)
        self.set_semester_courses = Mock(side_effect=self._set_semester)

    def _filter(self, rows):
        catalog = {(r["course_id"], r["clazzid"]): r for r in rows}
        return [row for key, row in catalog.items() if key in self.semester.allowed]

    def selected_courses(self):
        return self.courses

    def _set_courses(self, names):
        self.courses = names
        self.changed.emit()

    def _set_semester(self, keys):
        self.semester.allowed = frozenset(keys)
        self.semester_changed.emit()


class SemesterUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or create_app([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cache = Path(temp.name) / "courses.json"
        self.db = Mock()
        self.db.list_courses.return_value = [dict(name="往期课程")]
        self.store = FakeStore()
        self.semester = self.store.semester

    def open_courses(self):
        self.tab = CoursesTab(db=self.db, store=self.store, courses_file=str(self.cache))
        self.window = MainWindow({"courses": lambda: self.tab})
        self.window.resize(960, 620)
        self.window.switch_to("courses")
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.app.sendPostedEvents, None, QEvent.DeferredDelete)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        return self.tab

    def dialog(self):
        dialog = SemesterDialog(self.store, self.tab)
        dialog.show()
        self.app.processEvents()
        return dialog

    def names(self):
        view = self.tab.list
        return [view.item(i).text() for i in range(view.count())]

    def test_start_reload_online_and_bulk_search_use_filtered_courses(self):
        tab = self.open_courses()
        self.assertEqual(self.names(), ["离散数学", "大学英语"])
        tab.reload()
        self.db.list_courses.assert_not_called()
        self.assertEqual(self.names(), ["离散数学", "大学英语"])
        signals.courses_loaded.emit(self.semester.catalog + self.semester.catalog[:1])
        self.assertEqual(self.names(), ["离散数学", "大学英语"])
        tab.filter.setText("云计算")
        self.assertFalse(tab.btn_all.isEnabled())
        tab.filter.setText("数学")
        tab.btn_all.click()
        self.assertEqual(set(self.store.courses), {"大学英语", "离散数学"})
        tab.btn_invert.click()
        self.assertEqual(self.store.courses, ["大学英语"])
        tab.filter.clear()
        tab.btn_all.click()
        self.assertEqual(set(self.store.courses), {"大学英语", "离散数学"})

    def test_no_catalog_filters_cache_and_forwards_url_fields(self):
        self.semester.catalog = []
        cached = [dict(name="离散数学", href="mock/course/1"), dict(name="往期课程", href="mock/course/0")]
        self.cache.write_text(json.dumps({"courses": cached}), encoding="utf-8")
        self.db.list_courses.return_value = []
        self.semester.filter = Mock(return_value=cached[:1])
        tab = self.open_courses()
        self.semester.filter.assert_called_once_with(cached)
        self.assertEqual(self.names(), ["离散数学"])
        self.assertFalse(tab.btn_scope.isEnabled())
        db_rows = [dict(name="大学英语", url="mock/course/2")]
        self.db.list_courses.return_value = db_rows
        self.semester.filter.return_value = db_rows
        tab.reload()
        self.semester.filter.assert_called_with(db_rows)
        self.assertEqual(self.names(), ["大学英语"])

    def test_unconfigured_account_and_online_account_switch(self):
        self.semester.active = self.semester.configured = False
        tab = self.open_courses()
        self.assertEqual(self.names(), ["往期课程"])
        self.assertTrue(tab.btn_scope.isHidden())
        self.assertNotIn(self.semester.label, tab.header.subtitle.text())
        self.semester.filter.assert_not_called()
        self.semester.active = self.semester.configured = True
        signals.courses_loaded.emit(self.semester.catalog)
        self.assertTrue(tab.btn_scope.isVisible())
        self.assertIn(self.semester.label, tab.header.subtitle.text())
        self.assertEqual(self.names(), ["离散数学", "大学英语"])
        self.semester.active = False
        self.store.semester_changed.emit()
        self.assertEqual(self.names(), [])
        tab.reload()
        self.assertEqual(self.names(), [])
        signals.courses_loaded.emit([dict(name="新账号课程")])
        self.assertTrue(tab.btn_scope.isHidden())
        self.assertEqual(self.names(), ["新账号课程"])

    def test_management_entry_and_compact_layout(self):
        tab = self.open_courses()
        self.assertEqual((self.window.width(), self.window.height()), (960, 620))
        self.assertLess(tab.btn_scope.geometry().right(), tab.btn_refresh.geometry().left())
        self.assertGreaterEqual(tab.btn_scope.width(), tab.btn_scope.sizeHint().width())
        opened = []

        def cancel():
            dialog = self.app.activeModalWidget()
            if dialog:
                opened.append((type(dialog), dialog.width(), dialog.height()))
                dialog.reject()

        QTimer.singleShot(0, cancel)
        tab.btn_scope.click()
        self.assertEqual(len(opened), 1)
        kind, width, height = opened[0]
        self.assertIs(kind, SemesterDialog)
        self.assertLessEqual(width, self.window.width())
        self.assertLessEqual(height, self.window.height())
        self.store.set_semester_courses.assert_not_called()

    def test_temporary_store_keeps_assignment_file_and_never_exposes_another_catalog(self):
        path = self.cache.with_name("selection.json")
        setup = SelectionStore(path)
        setup.set_courses(["离散数学", "大学英语"])
        setup.set_assignment_keys([("离散数学", "1"), ("大学英语", "2")])
        before = path.read_bytes()
        data = dict(owner=account_key("100"), label=self.semester.label, catalog=self.semester.catalog,
                    allowed=sorted(self.semester.allowed))
        self.cache.with_name("semester_courses.json").write_text(json.dumps(data), encoding="utf-8")
        self.store = SelectionStore(path)
        tab = self.open_courses()
        self.assertEqual(self.names(), [])
        self.db.list_courses.assert_not_called()
        self.store.semester.bind("100", data["catalog"])
        self.store.semester_changed.emit()
        self.assertEqual(self.names(), ["离散数学", "大学英语"])
        dialog = self.dialog()
        for i in range(dialog.tree.topLevelItemCount()):
            row = dialog.tree.topLevelItem(i)
            if row.text(1) == "202":
                row.setCheckState(0, Qt.Unchecked)
        dialog.btn_save.click()
        self.assertEqual(self.names(), ["离散数学"])
        self.assertEqual(self.store.selected_assignment_keys(), [("离散数学", "1")])
        self.assertEqual(path.read_bytes(), before)
        self.store.semester.bind("200", [])
        self.store.semester_changed.emit()
        self.assertTrue(tab.btn_scope.isHidden())
        self.assertEqual(self.names(), [])
        signals.courses_loaded.emit([dict(name="其他账号课程")])
        self.assertEqual(self.names(), ["其他账号课程"])

    def test_management_checks_survive_search_and_save_against_full_catalog(self):
        self.open_courses()
        dialog = self.dialog()
        tree = dialog.tree
        rows = {tree.topLevelItem(i).text(1): tree.topLevelItem(i) for i in range(tree.topLevelItemCount())}
        self.assertEqual(set(rows), {"101", "109", "202", "303"})
        self.assertEqual(rows["101"].checkState(0), Qt.Checked)
        self.assertEqual(rows["109"].checkState(0), Qt.Unchecked)
        dialog.search.setText("云计算")
        self.app.processEvents()
        QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=tree.visualItemRect(rows["303"]).center())
        dialog.search.setText("109")
        self.assertFalse(rows["109"].isHidden())
        self.assertTrue(rows["101"].isHidden())
        rows["109"].setCheckState(0, Qt.Checked)
        dialog.search.setText("英语")
        rows["202"].setCheckState(0, Qt.Unchecked)
        dialog.search.setText("不存在")
        self.assertTrue(dialog.empty.isVisible())
        self.assertEqual(rows["303"].checkState(0), Qt.Checked)
        self.assertIn("3 / 4", dialog.summary.text())
        self.store.set_semester_courses.assert_not_called()
        dialog.btn_save.click()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(self.semester.allowed, {("1", "101"), ("1", "109"), ("3", "303")})
        self.assertIn("2 个同名班级", self.names()[0])
        self.assertEqual(self.names()[1:], ["云计算导论"])
        self.store.set_courses.assert_not_called()
        self.assertEqual(self.store.courses, ["大学英语"])

    def test_empty_selection_cancel_and_save_errors(self):
        self.open_courses()
        dialog = self.dialog()
        for i in range(dialog.tree.topLevelItemCount()):
            dialog.tree.topLevelItem(i).setCheckState(0, Qt.Unchecked)
        self.assertFalse(dialog.btn_save.isEnabled())
        self.assertIn("至少选择", dialog.summary.text())
        dialog.btn_save.click()
        self.store.set_semester_courses.assert_not_called()
        dialog.tree.topLevelItem(0).setCheckState(0, Qt.Checked)
        for exc in (OSError(), ValueError()):
            self.store.set_semester_courses.side_effect = exc
            dialog.btn_save.click()
            self.assertTrue(dialog.isVisible())
            self.assertTrue(dialog.error.isVisible())
        dialog.btn_cancel.click()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(self.store.set_semester_courses.call_count, 2)
        self.assertEqual(self.names(), ["离散数学", "大学英语"])
        self.store.set_courses.assert_not_called()


if __name__ == "__main__":
    unittest.main()
