# -*- coding: utf-8 -*-
"""课程列表。所有批量操作仅作用于筛选结果，清空选择除外。"""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from src.core.signals import signals
from src.ui.theme import icon
from src.ui.widgets.common import FlatButton, PageHeader
from src.ui.widgets.selection_page import SelectionPage, _CheckDelegate
from src.utils.paths import COURSES_PATH


class SemesterDialog(QDialog):
    """按教学班编辑学期范围。搜索只隐藏列表行，保存前不修改任何勾选。"""

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self.store = store
        semester = store.semester
        self.setWindowTitle("管理学期范围")
        self.resize(640, 520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        header = PageHeader("管理学期范围", "可加入课表外的网课或移出课程。作业和视频共用这份名单。")
        badge = header.add(QLabel())
        badge.setObjectName("stateBadge")
        badge.setTextFormat(Qt.PlainText)
        badge.setText(semester.label)
        layout.addWidget(header)

        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索课程名称或班级编号")
        self.search.setAccessibleName(self.search.placeholderText())
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icon("search"), QLineEdit.LeadingPosition)
        layout.addWidget(self.search)
        self.tree = QTreeWidget()
        self.tree.setAccessibleName("纳入本学期的教学班")
        self.tree.setHeaderLabels(["课程名称", "班级编号"])
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QAbstractItemView.NoSelection)
        self.tree.setItemDelegateForColumn(0, _CheckDelegate(self.tree))
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.header().resizeSection(1, 145)
        layout.addWidget(self.tree, 1)
        self.empty = QLabel("没有匹配的课程，请换个关键词。")
        self.empty.setObjectName("muted")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.hide()
        layout.addWidget(self.empty, 1)
        self.error = QLabel()
        self.error.setStyleSheet("color: #B54232;")
        self.error.hide()
        layout.addWidget(self.error)
        bottom = QHBoxLayout()
        self.summary = QLabel()
        self.summary.setObjectName("cardTitle")
        bottom.addWidget(self.summary, 1)
        self.btn_cancel = FlatButton("取消")
        self.btn_cancel.setAutoDefault(False)
        self.btn_cancel.clicked.connect(self.reject)
        bottom.addWidget(self.btn_cancel)
        self.btn_save = FlatButton("保存范围", "primary")
        self.btn_save.setAutoDefault(False)
        self.btn_save.clicked.connect(self._save)
        bottom.addWidget(self.btn_save)
        layout.addLayout(bottom)

        catalog = {(c["course_id"], c["clazzid"]): c["name"] for c in semester.catalog}
        self._rows = {}
        for key in sorted(catalog, key=lambda key: key not in semester.allowed):
            item = QTreeWidgetItem(self.tree, [catalog[key], key[1]])
            item.setToolTip(0, catalog[key])
            item.setToolTip(1, key[1])
            item.setCheckState(0, Qt.Checked if key in semester.allowed else Qt.Unchecked)
            self._rows[key] = item
        self.search.textChanged.connect(self._search)
        self.tree.itemChanged.connect(self._update_summary)
        self._update_summary()

    def _search(self, text):
        keyword = text.strip().casefold()
        for item in self._rows.values():
            item.setHidden(keyword not in f"{item.text(0)} {item.text(1)}".casefold())
        found = any(not item.isHidden() for item in self._rows.values())
        self.tree.setVisible(found)
        self.empty.setVisible(not found)

    def _selected(self):
        return [key for key, item in self._rows.items() if item.checkState(0) == Qt.Checked]

    def _update_summary(self):
        count = len(self._selected())
        self.summary.setText(f"已纳入 {count} / {len(self._rows)} 个教学班" if count else "请至少选择一个教学班")
        self.btn_save.setEnabled(bool(count))
        self.error.hide()

    def _save(self):
        keys = self._selected()
        if not keys:
            return
        try:
            self.store.set_semester_courses(keys)
        except ValueError:
            self.error.setText("课程名单已变化，请重新同步课程后再试。")
        except OSError:
            self.error.setText("范围未保存，请检查数据目录的写入权限。")
        else:
            self.accept()
            return
        self.error.show()


class CoursesTab(SelectionPage):
    DEFAULT_SUBTITLE = "勾选课程后重新同步，获取对应的作业清单。"

    def __init__(self, db=None, store=None, courses_file: str = str(COURSES_PATH), parent=None):
        super().__init__(store, parent)
        self.db = db
        self.courses_file = courses_file
        self._courses = Counter()
        self.list = QListWidget()
        self.list.setObjectName("courseList")
        self.list.setUniformItemSizes(True)
        self.list.setAccessibleName("课程列表")
        self._build(
            self.list, title="我的课程", subtitle=self.DEFAULT_SUBTITLE,
            refresh="同步课程与作业", next_label="查看作业", next_page="assignments",
            placeholder="搜索课程名称", symbol="book",
        )
        self.header.subtitle.setTextFormat(Qt.PlainText)
        self.btn_scope = FlatButton("管理范围")
        self.btn_scope.setIcon(icon("settings"))
        self.btn_scope.clicked.connect(self._manage_scope)
        self.header.row.insertWidget(1, self.btn_scope, 0, Qt.AlignVCenter)
        self.list.itemChanged.connect(self._on_changed)
        signals.courses_loaded.connect(self.load_courses)
        self.store.semester_changed.connect(self._semester_changed)
        self.load_courses(self._cached_courses(allow_file=self.store.semester.active))

    def _manage_scope(self):
        dialog = SemesterDialog(self.store, self)
        dialog.exec()
        dialog.deleteLater()

    def _semester_changed(self):
        semester = self.store.semester
        self.load_courses(semester.catalog if semester.active else [])

    def load_courses(self, courses) -> None:
        semester = self.store.semester
        self.btn_scope.setVisible(semester.active)
        self.btn_scope.setEnabled(bool(semester.active and semester.catalog))
        self.btn_scope.setToolTip("调整作业和视频共用的课程范围" if semester.catalog else "请先同步课程")
        self.header.subtitle.setText(
            f"{semester.label}  ·  作业和视频共用名单" if semester.active else self.DEFAULT_SUBTITLE)
        if semester.active:
            courses = semester.filter(courses)
        self._courses = Counter(
            name for c in courses if isinstance(c, dict)
            if (name := (c.get("name") or c.get("title") or "").strip()))
        self._refresh()

    def reload(self) -> None:
        self.load_courses(self._cached_courses(allow_file=True))

    def _cached_courses(self, *, allow_file):
        semester = self.store.semester
        if semester.active and semester.catalog:
            return semester.catalog
        if semester.configured and not semester.active:
            # 数据库中的旧课程没有账号标识。切换账号后只展示新账号在线同步的课程。
            return []
        rows = self.db.list_courses() if self.db is not None else []
        return rows or (self._from_file() if allow_file else [])

    def _from_file(self) -> list:
        try:
            data = json.loads(Path(self.courses_file).read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data = data.get("courses")
            return data if isinstance(data, list) else []
        except (ValueError, OSError):
            return []

    def _refresh(self) -> None:
        kw = self.filter.text().strip().casefold()
        self._visible = {name for name in self._courses if kw in name.casefold()}
        with QSignalBlocker(self.list):
            self.list.clear()
            for name, count in self._courses.items():
                if name not in self._visible:
                    continue
                text = name if count == 1 else f"{name}   ·   {count} 个同名班级"
                item = QListWidgetItem(text)
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setToolTip(text if count == 1 else "同步时将一并获取所有同名班级的作业")
                item.setData(Qt.UserRole, name)
                self.list.addItem(item)
        self._sync_selection()

    def _sync_selection(self):
        self._selected = set(self.store.selected_courses())
        with QSignalBlocker(self.list):
            for i in range(self.list.count()):
                item = self.list.item(i)
                checked = item.data(Qt.UserRole) in self._selected
                item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        selected_missing = len(self._selected - self._courses.keys())
        note = (f"还有 {selected_missing} 门已选课程未同步" if selected_missing
                else "取消勾选课程会同时清除该课程的作业选择")
        self._update_view(
            set(self._courses), "门", "还没有课程", "点击右上角的“同步课程与作业”，登录后即可获取课程。", note)

    def _on_changed(self, item) -> None:
        key = {item.data(Qt.UserRole)}
        self._commit(self._selected | key if item.checkState() == Qt.Checked else self._selected - key)

    def _persist(self, selected):
        self.store.set_courses(sorted(selected))

    def selected_courses(self) -> list:
        return sorted(self._selected)
