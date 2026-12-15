"""Log viewer and compact dashboard activity list."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPainter, QColor
from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog, QHBoxLayout,
                               QLabel, QLineEdit, QMessageBox, QPlainTextEdit,
                               QVBoxLayout, QWidget)

from src.core.signals import signals
from src.ui.widgets.common import Card, FlatButton, PageHeader
from src.ui.theme import icon
from src.utils.log_privacy import redact_log_text


def _entry(level, message, timestamp=None):
    level = str(level).upper()
    stamp = timestamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    text = redact_log_text(str(message))
    return stamp, ("WARNING" if level == "WARN" else level), text.strip()


def _history(db, count):
    if db is None:
        return []
    return [_entry(r["level"], r["message"], r["created_at"]) for r in db.list_logs(count)]


class ActivityFeed(QWidget):
    """Fit the newest events in the available space and elide long lines."""
    def __init__(self, db):
        super().__init__()
        self.rows = _history(db, 6)
        self.setMinimumHeight(100)
        signals.log.connect(self.append)
        self.empty = QLabel("同步课程后，这里会显示运行进度。")
        self.empty.setObjectName("muted")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setWordWrap(True)
        self.empty_icon = QLabel()
        self.empty_icon.setAlignment(Qt.AlignCenter)
        self.empty_icon.setPixmap(icon("logs", "#8DAFA8", 33).pixmap(33, 33))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addStretch()
        lay.addWidget(self.empty_icon)
        lay.addWidget(self.empty)
        lay.addStretch()
        self.empty_icon.setVisible(not self.rows)
        self.empty.setVisible(not self.rows)

    def append(self, level, message):
        self.rows = [_entry(level, message), *self.rows[:5]]
        self.empty.hide()
        self.empty_icon.hide()
        self.update()

    def paintEvent(self, event):
        if not self.rows:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        font = self.font()
        font.setPixelSize(13)
        painter.setFont(font)
        count = min(6, max(1, self.height() // 33))
        line = self.height() // count
        for i, (stamp, level, message) in enumerate(self.rows[:count]):
            y = line*i
            color = {"WARNING": "#DF962F", "ERROR": "#D45050"}.get(level, "#33AC92")
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(3, y + line//2 - 3, 7, 7)
            painter.setPen(QColor("#314F4C"))
            text = painter.fontMetrics().elidedText(" ".join(message.split()), Qt.ElideRight, self.width()-97)
            painter.drawText(21, y, self.width()-94, line, Qt.AlignVCenter, text)
            painter.setPen(QColor("#6D8380"))
            stamp = stamp[11:19] if stamp[:10] == datetime.now().strftime("%Y-%m-%d") else stamp[5:10]
            painter.drawText(self.width()-72, y, 68, line, Qt.AlignVCenter | Qt.AlignRight, stamp)
        painter.end()


class LogsTab(QWidget):
    def __init__(self, db=None, parent=None):
        super().__init__(parent)
        self.setObjectName("page")
        self._lines = _history(db, 500)[::-1]
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(18)
        header = PageHeader("运行日志", "查看最近 500 条记录，按时间顺序显示。")
        self.btn_copy = header.add(FlatButton("复制当前结果"))
        self.btn_copy.setIcon(icon("clipboard"))
        self.btn_copy.setMinimumWidth(self.btn_copy.sizeHint().width())
        self._copy_timer = QTimer(self)
        self._copy_timer.setSingleShot(True)
        self._copy_timer.timeout.connect(lambda: self.btn_copy.setText("复制当前结果"))
        self.btn_export = header.add(FlatButton("导出当前结果"))
        self.btn_export.setIcon(icon("download"))
        lay.addWidget(header)
        box = Card()
        lay.addWidget(box, 1)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索日志内容或时间")
        self.search.addAction(icon("search"), QLineEdit.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        self.source_filter = QComboBox()
        self.source_filter.setAccessibleName("日志来源")
        self.source_filter.setMinimumWidth(128)
        self.source_filter.addItem("全部来源", "")
        self.source_filter.addItem("视频连播", "视频连播 · ")
        self.filter = QComboBox()
        self.filter.setAccessibleName("日志级别")
        self.filter.setMinimumWidth(138)
        self.filter.addItems(["全部", "INFO", "WARNING", "ERROR", "DEBUG"])
        top.addWidget(self.search, 1)
        top.addWidget(self.source_filter)
        top.addWidget(self.filter)
        box.layout().addLayout(top)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("暂无符合条件的记录")
        self.text.setReadOnly(True)
        self.text.setStyleSheet("QPlainTextEdit {background:#F8FAFA;font-size:13px;color:#31514D;}")
        box.layout().addWidget(self.text, 1)
        self.summary = box.add(QLabel())
        self.summary.setObjectName("muted")
        self.summary.setWordWrap(True)
        self.source_filter.currentIndexChanged.connect(self._render)
        self.filter.currentTextChanged.connect(self._render)
        self.search.textChanged.connect(self._render)
        self.btn_copy.clicked.connect(self._copy_results)
        self.btn_export.clicked.connect(self._export_dialog)
        self._render()
        signals.log.connect(self.append)

    def append(self, level, message):
        self._lines = self._lines[-499:] + [_entry(level, message)]
        self._render()

    def _render(self):
        flt = self.filter.currentText()
        prefix = self.source_filter.currentData()
        query = self.search.text().casefold().strip()
        out = [f"{stamp}    [{level}]   {msg}" for stamp, level, msg in self._lines
               if msg.startswith(prefix) and (flt == "全部" or level == flt)
               and query in f"{stamp} {msg}".casefold()]
        bar = self.text.verticalScrollBar()
        previous = bar.value() if bar.value() < bar.maximum() else None
        self.text.setPlainText("\n\n".join(out))
        bar.setValue(previous if previous is not None else bar.maximum())
        self.summary.setText(f"显示 {len(out)} 条记录    ·    日志可能包含课程和作业名称，分享前请检查。")
        self.btn_copy.setEnabled(bool(out))
        self.btn_export.setEnabled(bool(out))

    def _copy_results(self):
        QApplication.clipboard().setText(self.text.toPlainText())
        self.btn_copy.setText("已复制")
        self._copy_timer.start(1800)

    def export_to(self, path):
        Path(path).write_text(self.text.toPlainText() + "\n", encoding="utf-8")
        return str(path)

    def _export_dialog(self):
        path, _ = QFileDialog.getSaveFileName(self, "导出日志", "运行日志.txt", "文本 (*.txt)")
        if path:
            try:
                self.export_to(path)
            except OSError as exc:
                QMessageBox.warning(self, "导出失败", str(exc))
