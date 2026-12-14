# -*- coding: utf-8 -*-
"""课程和作业页共享的筛选、批量选择和空状态。"""
from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QLabel, QLineEdit,
                               QStyledItemDelegate, QVBoxLayout, QWidget)

from src.config.selection import SelectionStore
from src.ui.theme import icon
from src.ui.widgets.common import Card, FlatButton, PageHeader


class _CheckDelegate(QStyledItemDelegate):
    """点击标题与点击复选框等效。键盘和折叠按钮由 Qt 处理。"""

    def editorEvent(self, event, model, option, index):
        if (event.type() == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton
                and option.rect.contains(event.position().toPoint())
                and index.flags() & Qt.ItemIsEnabled and index.flags() & Qt.ItemIsUserCheckable):
            value = index.data(Qt.CheckStateRole)
            if value is not None:
                state = Qt.Unchecked if Qt.CheckState(value) == Qt.Checked else Qt.Checked
                return model.setData(index, state, Qt.CheckStateRole)
        return super().editorEvent(event, model, option, index)


class SelectionPage(QWidget):
    refresh_requested = Signal()
    navigate = Signal(str)

    def __init__(self, store=None, parent=None):
        super().__init__(parent)
        self.store = store or SelectionStore()
        self._selected = set()
        self._visible = set()
        self.setObjectName("page")

    def _build(self, view, *, title, subtitle, refresh, next_label, next_page,
               placeholder, symbol):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(18)
        self.header = PageHeader(title, subtitle)
        self.btn_refresh = FlatButton(refresh)
        self.btn_refresh.setIcon(icon("refresh"))
        self.btn_refresh.clicked.connect(self.refresh_requested.emit)
        self.btn_next = FlatButton(next_label, "primary")
        self.btn_next.clicked.connect(lambda: self.navigate.emit(next_page))
        self.header.add(self.btn_refresh)
        self.header.add(self.btn_next)
        layout.addWidget(self.header)

        card = Card()
        body = card.layout()
        body.setContentsMargins(20, 20, 20, 20)
        body.setSpacing(12)
        layout.addWidget(card, 1)

        tools = QHBoxLayout()
        tools.setSpacing(8)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText(placeholder)
        self.filter.setAccessibleName(placeholder)
        self.filter.addAction(icon("search"), QLineEdit.LeadingPosition)
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._refresh)
        tools.addWidget(self.filter, 1)
        self.btn_all = FlatButton("全选")
        self.btn_all.clicked.connect(self.select_all)
        self.btn_invert = FlatButton("反选")
        self.btn_invert.clicked.connect(self.invert)
        self.btn_clear = FlatButton("清空选择", "ghost")
        self.btn_clear.setToolTip("清空所有选择，包括筛选范围外的项目")
        self.btn_clear.clicked.connect(lambda: self._commit(set()))
        for button in (self.btn_all, self.btn_invert, self.btn_clear):
            tools.addWidget(button)
        body.addLayout(tools)

        self.error_label = QLabel("选择未保存，请检查数据目录的写入权限。")
        self.error_label.setStyleSheet("color: #B54232;")
        self.error_label.hide()
        body.addWidget(self.error_label)

        self.view = view
        self.view.setSelectionMode(QAbstractItemView.NoSelection)
        self.view.setItemDelegateForColumn(0, _CheckDelegate(self.view))
        body.addWidget(self.view, 1)
        self.empty = QWidget()
        empty_layout = QVBoxLayout(self.empty)
        empty_layout.setSpacing(10)
        graphic = QLabel()
        graphic.setPixmap(icon(symbol, "#087F70", 36).pixmap(36, 36))
        self.empty_title = QLabel()
        self.empty_title.setObjectName("cardTitle")
        self.empty_hint = QLabel()
        self.empty_hint.setObjectName("muted")
        empty_layout.addStretch()
        for label in (graphic, self.empty_title, self.empty_hint):
            label.setAlignment(Qt.AlignCenter)
            empty_layout.addWidget(label)
        empty_layout.addStretch()
        body.addWidget(self.empty, 1)

        footer = QHBoxLayout()
        self.summary = QLabel()
        self.summary.setObjectName("cardTitle")
        self.hint = QLabel()
        self.hint.setObjectName("muted")
        footer.addWidget(self.summary)
        footer.addStretch()
        footer.addWidget(self.hint)
        body.addLayout(footer)
        self.store.changed.connect(self._sync_selection)

    def _update_view(self, available, unit, empty_title, empty_hint, hint="",
                     *, readonly=0, visible_readonly=0):
        # 只读项可以被搜索和查看，但不进入全选、反选或可处理总数。
        has_items = bool(self._visible or visible_readonly)
        self.view.setVisible(has_items)
        self.empty.setVisible(not has_items)
        filtered = bool(self.filter.text().strip())
        if filtered and (available or readonly):
            empty_title, empty_hint = "没有匹配的结果", "换个关键词试试，或清除搜索条件。"
            if visible_readonly:
                hint = f"匹配 {len(self._visible) + visible_readonly} {unit}，其中 {visible_readonly} {unit}只读"
            else:
                hint = f"匹配 {len(self._visible)} {unit}，全选和反选仅对匹配项生效"
        self.empty_title.setText(empty_title)
        self.empty_hint.setText(empty_hint)
        self.btn_all.setEnabled(bool(self._visible - self._selected))
        self.btn_invert.setEnabled(bool(self._visible))
        self.btn_clear.setEnabled(bool(self._selected))
        self.summary.setText(f"已选 {len(self._selected & available)} / {len(available)} {unit}")
        self.hint.setText(hint)

    def _commit(self, selected):
        self.error_label.hide()
        try:
            self._persist(selected)
        except OSError:
            self._sync_selection()
            self.error_label.show()

    def select_all(self):
        self._commit(self._selected | self._visible)

    def invert(self):
        self._commit(self._selected ^ self._visible)
