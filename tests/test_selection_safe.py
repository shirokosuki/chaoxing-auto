"""离线回归，仅读写临时目录中的选择文件。"""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from src.config.selection import SelectionStore, assignment_key
from src.core.signals import signals
from src.ui.theme import get_stylesheet
from src.ui.tabs.assignments_tab import AssignmentsTab
from src.ui.tabs.courses_tab import CoursesTab


class SelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyleSheet(get_stylesheet())

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = SelectionStore(Path(folder.name) / "selection.json")
        self.courses = CoursesTab(store=self.store)
        self.assignments = AssignmentsTab(store=self.store)
        self.courses.load_courses([{"name": "数学"}, {"name": "英语"}])
        self.courses.select_all()
        self.rows = [
            {"course_name": "数学", "title": "练习", "work_id": "1", "status": "未交"},
            {"course_name": "数学", "title": "练习", "work_id": 2, "status": "待完成"},
            {"course_name": "英语", "title": "练习", "work_id": "1", "status": "待完成"},
        ]
        signals.assignments_loaded.emit(self.rows)

    def tearDown(self):
        self.courses.deleteLater()
        self.assignments.deleteLater()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_exact_scope_and_restore(self):
        tree = self.assignments.tree
        tree.topLevelItem(0).child(1).setCheckState(0, Qt.Checked)
        restored = SelectionStore(self.store.path)
        self.assertEqual(restored.selected_assignment_keys(), [("数学", "2")])
        self.assertEqual(restored.selected_assignments(), ["练习"])
        signals.assignments_loaded.emit([])
        self.assertEqual(tree.topLevelItemCount(), 0)
        signals.assignments_loaded.emit(self.rows)
        self.assertEqual(tree.topLevelItem(0).child(1).checkState(0), Qt.Checked)
        self.assertEqual(tree.topLevelItem(0).child(0).checkState(0), Qt.Unchecked)
        self.assertEqual(tree.topLevelItem(1).child(0).checkState(0), Qt.Unchecked)

    def test_old_title_or_invalid_keys_never_match(self):
        self.store.set_assignment_keys([("数学", "1")])
        self.store.set_assignments(["练习"])
        self.assertEqual(self.store.selected_assignment_keys(), [])
        self.assertEqual(self.assignments.selected_assignments(), [])
        self.store.save({"assignment_keys": [None, "英语", ["", "x"], ["英语", 1]]})
        self.assertEqual(self.store.selected_assignment_keys(), [])
        self.assertEqual(assignment_key(" 数学 ", {"work_id": " ", "title": " 作业 "}), ("数学", "作业"))

    def test_bulk_filter_and_group(self):
        self.assignments.filter.setText("待完成")
        self.assignments.select_all()
        self.assertEqual(set(self.store.selected_assignment_keys()), {("数学", "2"), ("英语", "1")})
        self.assignments.filter.setText("未交")
        self.assignments.invert()
        self.assertEqual(len(self.store.selected_assignment_keys()), 3)
        self.assignments.tree.topLevelItem(0).setCheckState(0, Qt.Unchecked)
        self.assignments.filter.clear()
        self.assertEqual(self.assignments.tree.topLevelItem(0).checkState(0), Qt.PartiallyChecked)
        self.assignments.btn_clear.click()
        self.assertEqual(self.store.selected_assignment_keys(), [])

    def test_readonly_rows_skip_old_keys_mouse_and_bulk_actions(self):
        tab = self.assignments
        self.store.set_assignment_keys([("数学", "1"), ("英语", "1")])
        signals.assignments_loaded.emit([
            dict(self.rows[0], status="已交"), self.rows[1], dict(self.rows[2], status="done")])
        tab.resize(768, 615)
        tab.show()
        self.app.processEvents()
        group, all_readonly = (tab.tree.topLevelItem(i) for i in (0, 1))
        locked = group.child(0)
        self.assertEqual(locked.text(1), "已交")
        self.assertEqual(all_readonly.child(0).text(1), "done")
        self.assertFalse(locked.flags() & Qt.ItemIsEnabled)
        self.assertFalse(locked.flags() & Qt.ItemIsUserCheckable)
        self.assertFalse(all_readonly.flags() & Qt.ItemIsUserCheckable)
        self.assertEqual(tab.selected_assignments(), [])
        self.assertEqual(group.text(1), "0 / 1 份")
        self.assertFalse(tab.btn_clear.isEnabled())
        QTest.mouseClick(tab.tree.viewport(), Qt.LeftButton, pos=tab.tree.visualItemRect(locked).center())
        locked.setCheckState(0, Qt.Checked)
        self.assertEqual(locked.checkState(0), Qt.Unchecked)
        self.assertEqual(tab.selected_assignments(), [])
        group.setCheckState(0, Qt.Checked)
        self.assertEqual(self.store.selected_assignment_keys(), [("数学", "2")])
        self.assertEqual(group.checkState(0), Qt.Checked)
        self.assertEqual(group.text(1), "1 / 1 份")
        tab.invert()
        self.assertEqual(self.store.selected_assignment_keys(), [])
        tab.select_all()
        self.assertEqual(self.store.selected_assignment_keys(), [("数学", "2")])

    def test_readonly_only_and_unknown_status_filters(self):
        tab = self.assignments
        signals.assignments_loaded.emit([dict(row, status="已截止") for row in self.rows])
        self.assertFalse(tab.tree.isHidden())
        self.assertEqual(tab.tree.topLevelItemCount(), 2)
        self.assertFalse(tab.btn_all.isEnabled() or tab.btn_invert.isEnabled())
        tab.filter.setText("已截止")
        self.assertIn("3 份只读", tab.hint.text())
        tab.filter.setText("无匹配")
        self.assertFalse(tab.empty.isHidden())
        self.assertIn("没有匹配", tab.empty_title.text())
        tab.filter.clear()
        signals.assignments_loaded.emit([
            dict(self.rows[0], status="未交"), dict(self.rows[1], status=""),
            dict(self.rows[2], status="已截止")])
        tab.filter.setText("已截止")
        self.assertFalse(tab.tree.isHidden())
        self.assertFalse(tab.btn_all.isEnabled() or tab.btn_invert.isEnabled())
        tab.filter.clear()
        tab.select_all()
        self.assertEqual(set(self.store.selected_assignment_keys()), {("数学", "1"), ("数学", "2")})

    def test_new_course_selection_removes_old_assignments(self):
        self.assignments.select_all()
        self.courses.filter.setText("数学")
        self.courses.invert()
        self.assertEqual(self.store.selected_courses(), ["英语"])
        self.assertEqual(self.store.selected_assignment_keys(), [("英语", "1")])
        self.assertEqual(self.assignments.tree.topLevelItemCount(), 1)
        self.courses.select_all()
        self.assertEqual(self.assignments.tree.topLevelItem(0).checkState(0), Qt.Unchecked)
        self.courses.btn_clear.click()
        self.assertEqual(self.store.selected_courses(), [])
        self.assertEqual(self.store.selected_assignment_keys(), [])

    def test_write_failure_restores_checkboxes(self):
        with patch.object(self.store, "save", side_effect=OSError("test")):
            self.assignments.tree.topLevelItem(0).setCheckState(0, Qt.Checked)
        self.assertFalse(self.assignments.error_label.isHidden())
        self.assertEqual(self.store.selected_assignment_keys(), [])
        self.assertEqual(self.assignments.tree.topLevelItem(0).checkState(0), Qt.Unchecked)

    def test_actions(self):
        actions = []
        for page in (self.courses, self.assignments):
            page.navigate.connect(actions.append)
            page.refresh_requested.connect(lambda: actions.append("refresh"))
            page.btn_refresh.click()
            page.btn_next.click()
        self.assertEqual(actions, ["refresh", "assignments", "refresh", "dashboard"])

    def test_mouse_and_keyboard(self):
        def click(view, item, x):
            rect = view.visualItemRect(item)
            point = QPoint(rect.left() + x, rect.center().y())
            QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier, point)

        for page in (self.courses, self.assignments):
            page.resize(768, 615)
            page.show()
        self.app.processEvents()
        tree = self.assignments.tree
        group = tree.topLevelItem(0)
        child = group.child(0)
        click(tree, child, 12)
        self.assertEqual(self.store.selected_assignment_keys(), [("数学", "1")])
        click(tree, child, 90)
        self.assertEqual(self.store.selected_assignment_keys(), [])
        QTest.keyClick(tree, Qt.Key_Space)
        self.assertEqual(self.store.selected_assignment_keys(), [("数学", "1")])
        click(tree, group, -8)
        self.assertFalse(group.isExpanded())
        self.assertEqual(self.store.selected_assignment_keys(), [("数学", "1")])
        click(self.courses.list, self.courses.list.item(0), 60)
        self.assertEqual(self.store.selected_courses(), ["英语"])
        self.assertEqual(self.store.selected_assignment_keys(), [])


if __name__ == "__main__":
    unittest.main()
