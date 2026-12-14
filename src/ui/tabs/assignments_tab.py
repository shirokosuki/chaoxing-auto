# -*- coding: utf-8 -*-
"""按课程和作业标识勾选，允许对筛选结果或单门课程批量操作。"""
from __future__ import annotations

from collections import Counter

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QHeaderView, QTreeWidget, QTreeWidgetItem

from src.config.selection import assignment_key
from src.core.signals import signals
from src.core.task import is_readonly_status
from src.ui.theme import COLORS, icon
from src.ui.widgets.selection_page import SelectionPage


class AssignmentsTab(SelectionPage):
    def __init__(self, db=None, store=None, parent=None):
        super().__init__(store, parent)
        self.db = db
        self._rows = {}
        self._courses = set()
        self.tree = QTreeWidget()
        self.tree.setObjectName("assignmentList")
        self.tree.setHeaderLabels(["课程与作业", "状态"])
        self.tree.setAccessibleName("按课程分组的作业")
        self._readonly_icon = icon("info", COLORS["muted"], 18)
        self.tree.setUniformRowHeights(True)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.tree.header().setMinimumSectionSize(125)
        self._build(
            self.tree, title="作业清单", subtitle="勾选要处理的作业，回到工作台核对后再开始。",
            refresh="刷新作业", next_label="返回工作台", next_page="dashboard",
            placeholder="搜索课程、作业或状态", symbol="clipboard",
        )
        self.tree.itemChanged.connect(self._on_changed)
        signals.assignments_loaded.connect(self._on_assignments_loaded)
        signals.state_changed.connect(self._on_state)
        self._refresh()

    def load(self, courses, assignments_by_course) -> None:
        self._rows.clear()
        for course in self.store.semester.filter(courses):
            name = course.get("name") or ""
            for assignment in assignments_by_course.get(course.get("id"), []):
                self._add_row(name, assignment)
        self._refresh()

    def _add_row(self, name, assignment):
        key = assignment_key(name, assignment)
        if all(key):
            self._rows[key] = (assignment.get("title") or key[1], assignment.get("status") or "—")

    def _on_state(self, state_name, context=None) -> None:
        if state_name == "fetching_courses":
            self._rows.clear()
            self._refresh()

    def _on_assignments_loaded(self, assignments) -> None:
        if not assignments:
            self._rows.clear()
        for assignment in assignments or []:
            self._add_row(assignment.get("course_name") or "", assignment)
        self._refresh()

    def reload(self) -> None:
        courses = self.db.list_courses() if self.db is not None else []
        if self.store.semester.configured and not self.store.semester.active:
            courses = []
        courses = self.store.semester.filter(courses)
        self.load(courses, {c["id"]: self.db.list_assignments(c["id"]) for c in courses})

    def _refresh(self):
        self._courses = set(self.store.selected_courses())
        shown = {key for key in self._rows if key[0] in self._courses}
        self._available = {key for key in shown if not is_readonly_status(self._rows[key][1])}
        self._readonly = len(shown) - len(self._available)
        self._visible_readonly = 0
        self._visible = set()
        kw = self.filter.text().strip().casefold()
        counts = Counter((key[0], row[0]) for key, row in self._rows.items())
        groups = {}
        with QSignalBlocker(self.tree):
            self.tree.clear()
            for key, (title, status) in self._rows.items():
                name, identifier = key
                if key not in shown or kw not in f"{name} {title} {status} {identifier}".casefold():
                    continue
                if name not in groups:
                    parent = QTreeWidgetItem(self.tree, [name])
                    parent.setFlags(parent.flags() | Qt.ItemIsUserCheckable)
                    parent.setToolTip(0, "勾选或取消本组内当前显示的作业")
                    font = parent.font(0)
                    font.setBold(True)
                    parent.setFont(0, font)
                    parent.setForeground(1, QColor(COLORS["primary"]))
                    parent.setExpanded(True)
                    groups[name] = parent
                label = title if counts[name, title] == 1 else f"{title}   ·   {identifier}"
                item = QTreeWidgetItem(groups[name], [label, status])
                item.setData(0, Qt.UserRole, key)
                item.setToolTip(0, label)
                item.setForeground(1, QColor(COLORS["muted"]))
                if key in self._available:
                    self._visible.add(key)
                    item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                else:
                    self._visible_readonly += 1
                    item.setFlags(item.flags() & ~(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled))
                    item.setIcon(0, self._readonly_icon)
                    item.setForeground(0, QColor(COLORS["muted"]))
                    item.setToolTip(0, f"{label}（{status}，仅供查看）")
        self._sync_selection()

    def _sync_selection(self):
        if self._courses != set(self.store.selected_courses()):
            self._refresh()
            return
        saved = set(self.store.selected_assignment_keys())
        self._selected = saved & self._available
        with QSignalBlocker(self.tree):
            for i in range(self.tree.topLevelItemCount()):
                group = self.tree.topLevelItem(i)
                count = total = 0
                for j in range(group.childCount()):
                    child = group.child(j)
                    key = child.data(0, Qt.UserRole)
                    if key not in self._available:
                        continue
                    total += 1
                    checked = key in self._selected
                    child.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)
                    count += checked
                if not total:
                    group.setFlags(group.flags() & ~Qt.ItemIsUserCheckable)
                    group.setIcon(0, self._readonly_icon)
                    group.setToolTip(0, "当前显示的作业均为只读")
                    group.setForeground(1, QColor(COLORS["muted"]))
                    group.setText(1, "仅供查看")
                    continue
                state = Qt.Checked if count == total else Qt.Unchecked
                group.setCheckState(0, Qt.PartiallyChecked if 0 < count < total else state)
                group.setText(1, f"{count} / {total} 份")
        hint = "勾选课程名称可批量选择该课程的作业"
        if self._readonly:
            hint = f"另有 {self._readonly} 份只读作业，不计入可选数量"
        if not saved and self.store.selected_assignments():
            hint = "旧版选择仅保存了标题，请重新勾选作业"
        empty_hint = ("点击“刷新作业”，获取已选课程的最新作业。"
                      if self._courses else "先在“我的课程”中勾选课程，再同步作业。")
        self._update_view(self._available, "份", "暂时没有可选作业", empty_hint, hint,
                          readonly=self._readonly, visible_readonly=self._visible_readonly)

    def _on_changed(self, item, col):
        if col != 0:
            return
        if not item.flags() & Qt.ItemIsUserCheckable:
            with QSignalBlocker(self.tree):
                item.setData(0, Qt.CheckStateRole, None)
            return
        if item.parent() is None:
            keys = {item.child(i).data(0, Qt.UserRole) for i in range(item.childCount())}
        else:
            keys = {item.data(0, Qt.UserRole)}
        keys &= self._available
        self._commit(self._selected | keys if item.checkState(0) == Qt.Checked else self._selected - keys)

    def _persist(self, selected):
        keys = sorted(selected & self._available)
        self.store.set_assignment_keys(keys, [self._rows[key][0] for key in keys])

    def selected_assignments(self) -> list:
        return sorted(self._rows[key][0] for key in self._selected & self._available)
