"""只读本地答案记录。题目和模型返回值均以纯文本显示。"""
from __future__ import annotations

import json
import sqlite3

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QHBoxLayout,
                               QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from src.core.choice_answers import option_lines
from src.ui.theme import icon
from src.ui.widgets.common import Card, FlatButton, PageHeader


def _question_text(row):
    stem = row["stem"] or "这条记录没有保存文字题干。"
    try:
        options = json.loads(row["options"] or "[]")
    except ValueError:
        options = []
    parts = [stem]
    if isinstance(options, list) and options:
        parts.append("")
        parts.extend(option_lines([str(option) for option in options]))
    return "\n".join(parts)


class AnswerHistoryDialog(QDialog):
    PAGE_SIZE = 40

    def __init__(self, db, parent=None):
        super().__init__(parent)
        self.db = db
        self._page = 0
        self._rows = []
        self.setWindowTitle("答案记录")
        self.resize(860, 610)
        self.setMinimumSize(680, 490)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        header = PageHeader("答案记录", "本地记录仅表示已生成答案，不代表作业已暂存或提交。")
        refresh = header.add(FlatButton("刷新"))
        refresh.setIcon(icon("refresh"))
        refresh.clicked.connect(self.reload)
        layout.addWidget(header)

        controls = QHBoxLayout()
        controls.setSpacing(10)
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索题干、答案或模型")
        self.search.setAccessibleName("搜索本地答案记录")
        self.search.addAction(icon("search"), QLineEdit.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        controls.addWidget(self.search, 1)
        self.page_label = QLabel()
        self.page_label.setObjectName("muted")
        controls.addWidget(self.page_label)
        self.previous = FlatButton("上一页")
        self.next_page = FlatButton("下一页")
        self.previous.clicked.connect(lambda: self._load(self._page - 1))
        self.next_page.clicked.connect(lambda: self._load(self._page + 1))
        controls.addWidget(self.previous)
        controls.addWidget(self.next_page)
        layout.addLayout(controls)

        self.table = QTableWidget(0, 3)
        self.table.setAccessibleName("答案记录，最新生成的排在前面")
        self.table.setHorizontalHeaderLabels(["题目", "模型", "生成时间"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideRight)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(38)
        head = self.table.horizontalHeader()
        head.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        head.setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.setColumnWidth(1, 170)
        self.table.setColumnWidth(2, 192)
        self.table.currentCellChanged.connect(self._show_row)
        layout.addWidget(self.table, 1)

        details = Card()
        details.layout().setContentsMargins(16, 14, 16, 14)
        columns = QHBoxLayout()
        columns.setSpacing(16)
        self.question = QPlainTextEdit()
        self.answer = QPlainTextEdit()
        for title, editor in (("题目与选项", self.question), ("生成的答案", self.answer)):
            column = QVBoxLayout()
            column.setSpacing(8)
            label = QLabel(title)
            label.setObjectName("cardTitle")
            column.addWidget(label)
            editor.setReadOnly(True)
            editor.setAccessibleName(title)
            column.addWidget(editor)
            columns.addLayout(column, 1)
        details.layout().addLayout(columns)
        layout.addWidget(details, 1)

        bottom = QHBoxLayout()
        self.status = QLabel()
        self.status.setObjectName("muted")
        self.status.setTextFormat(Qt.PlainText)
        bottom.addWidget(self.status, 1)
        close = FlatButton("关闭")
        close.clicked.connect(self.accept)
        bottom.addWidget(close)
        self.copy_button = FlatButton("复制答案", "primary")
        self.copy_button.clicked.connect(self._copy)
        bottom.addWidget(self.copy_button)
        layout.addLayout(bottom)
        for button in self.findChildren(FlatButton):
            button.setAutoDefault(False)

        self._delay = QTimer(self)
        self._delay.setSingleShot(True)
        self._delay.setInterval(200)
        self._delay.timeout.connect(self.reload)
        self.search.textChanged.connect(lambda: self._delay.start())
        self.search.returnPressed.connect(self.reload)
        self.reload()

    def reload(self):
        self._delay.stop()
        self._load(0)

    def _load(self, page):
        self._page = max(0, page)
        query = self.search.text().strip()
        message = "未找到匹配的记录。" if query else "还没有答案记录。"
        try:
            rows = self.db.list_answer_history(
                query, limit=self.PAGE_SIZE + 1, offset=self._page * self.PAGE_SIZE
            ) if self.db is not None else []
        except sqlite3.Error:
            rows = []
            message = "无法读取本地答案记录，请稍后刷新。"
        self._rows = rows[:self.PAGE_SIZE]
        self.previous.setEnabled(self._page > 0)
        self.next_page.setEnabled(len(rows) > self.PAGE_SIZE)
        self.page_label.setText(f"第 {self._page + 1} 页")
        self.question.setPlaceholderText("" if rows else message)
        self.answer.setPlaceholderText("" if rows else "选中记录后，可在这里查看完整答案。")
        self.table.setRowCount(0)
        self.table.setRowCount(len(self._rows))
        for index, row in enumerate(self._rows):
            stem = " ".join((row["stem"] or "").split()) or "无文字题干"
            title = f"【{row['type_name']}】{stem}" if row["type_name"] else stem
            values = (title[:160], row["model"] or row["provider"] or "未记录", row["created_at"])
            for col, text in enumerate(values):
                self.table.setItem(index, col, QTableWidgetItem(text or ""))
        if self._rows:
            self.table.setCurrentCell(0, 0)
            self.table.scrollToTop()
        else:
            self._show_row(-1)
            self.status.setText(message)

    def _show_row(self, index):
        row = self._rows[index] if 0 <= index < len(self._rows) else None
        self.question.setPlainText(_question_text(row) if row else "")
        self.answer.setPlainText(row["answer"] if row else "")
        self.copy_button.setEnabled(bool(row and row["answer"]))
        self.status.setText("可选中文字单独复制" if row else "")

    def _copy(self):
        index = self.table.currentRow()
        if 0 <= index < len(self._rows):
            QApplication.clipboard().setText(self._rows[index]["answer"])
            self.status.setText("已复制答案")
