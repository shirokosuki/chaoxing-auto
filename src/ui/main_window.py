"""Main application shell and keyboard-accessible navigation."""
from __future__ import annotations

from PySide6.QtCore import Qt, QSize, QRect, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QMainWindow, QStackedWidget, QStyle,
                               QStyledItemDelegate, QVBoxLayout, QWidget)

from src.ui.theme import get_stylesheet, make_app_icon, icon
from src.ui.widgets.common import FlatButton
from src.utils.constants import APP_VERSION

NAV_ITEMS = (
    ("dashboard", "工作台"), ("courses", "我的课程"), ("assignments", "作业清单"),
    ("video", "视频连播"), ("llm", "模型设置"), ("schedule", "定时刷新"), ("logs", "运行日志"),
    ("plugins", "扩展管理"),
)
# Keep established shortcuts even when inserting a page before the settings group.
NAV_KEYS = {"dashboard": 1, "courses": 2, "assignments": 3, "llm": 4,
            "schedule": 5, "logs": 6, "plugins": 7, "video": 8}


class NavigationDelegate(QStyledItemDelegate):
    """Keep the two groups visible even at the minimum window height."""

    def sizeHint(self, option, index):
        available = self.parent().viewport().height() - 43
        row = max(36, min(49, available // len(NAV_ITEMS)))
        return QSize(164, row + (43 if NAV_ITEMS[index.row()][0] == "llm" else 0))

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        active = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        rect = option.rect.adjusted(0, 3, 0, -3)
        font = QFont(option.font)
        key, title = NAV_ITEMS[index.row()]
        if key == "llm":
            painter.setPen(QColor("#E9EFEE"))
            painter.drawLine(rect.left()+12, rect.top()+9, rect.right()-12, rect.top()+9)
            painter.setPen(QColor("#768886"))
            font.setPixelSize(12)
            painter.setFont(font)
            painter.drawText(rect.adjusted(14, 15, 0, -43), Qt.AlignVCenter, "设置与工具")
            rect.adjust(0, 43, 0, 0)
        if active or hover:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#DFF3ED" if active else "#F1F7F6"))
            painter.drawRoundedRect(rect, 9, 9)
        color = "#067666" if active else "#4D6364"
        icon(key, color).paint(painter, QRect(rect.left()+14, rect.center().y()-10, 20, 20))
        font.setPixelSize(15)
        font.setWeight(QFont.DemiBold if active else QFont.Normal)
        painter.setFont(font)
        painter.setPen(QColor(color))
        painter.drawText(rect.adjusted(46, 0, 0, 0), Qt.AlignVCenter, title)
        painter.restore()


class MainWindow(QMainWindow):
    exit_requested = Signal()

    def __init__(self, pages: dict | None = None):
        super().__init__()
        self._tray = None
        self._hide_to_tray = False
        self.setWindowTitle("学习通自动作业助手")
        self.setWindowIcon(make_app_icon())
        self.setMinimumSize(960, 620)
        area = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1180, area.width()-40), min(760, area.height()-56))
        if not QApplication.instance().styleSheet():
            self.setStyleSheet(get_stylesheet())
        root = QWidget()
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(206)
        left = QVBoxLayout(self.sidebar)
        left.setContentsMargins(14, 25, 14, 19)
        left.setSpacing(0)
        brand = QHBoxLayout()
        brand.setContentsMargins(10, 0, 0, 0)
        brand.setSpacing(10)
        mark = QLabel()
        mark.setPixmap(make_app_icon().pixmap(36, 36))
        brand.addWidget(mark)
        name = QLabel("学习通助手")
        name.setObjectName("brand")
        brand.addWidget(name, 1)
        left.addLayout(brand)
        left.addSpacing(22)
        caption = QLabel("工作空间")
        caption.setObjectName("section")
        caption.setContentsMargins(14, 0, 0, 7)
        left.addWidget(caption)

        self.nav = QListWidget()
        self.nav.setObjectName("navBar")
        self.nav.setAccessibleName("功能导航")
        self.nav.setItemDelegate(NavigationDelegate(self.nav))
        self.nav.setResizeMode(QListWidget.Adjust)
        self.nav.setMouseTracking(True)
        self.nav.setCursor(Qt.PointingHandCursor)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        left.addWidget(self.nav, 1)
        self.stack = QStackedWidget()
        self.pages = {}
        for i, (key, label) in enumerate(NAV_ITEMS):
            item = QListWidgetItem(label)
            binding = f"Ctrl+{NAV_KEYS[key]}"
            item.setToolTip(f"{label}    {binding}")
            self.nav.addItem(item)
            factory = (pages or {}).get(key)
            widget = factory() if factory else QWidget()
            self.pages[key] = widget
            self.stack.addWidget(widget)
            if hasattr(widget, "navigate"):
                widget.navigate.connect(self.switch_to)
            shortcut = QShortcut(QKeySequence(binding), self)
            shortcut.activated.connect(lambda row=i: self.nav.setCurrentRow(row))
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)

        mode = QFrame()
        mode.setStyleSheet("QFrame#draftMode {background:#F0F8F5; border-radius:10px;}")
        mode.setObjectName("draftMode")
        panel = QVBoxLayout(mode)
        panel.setContentsMargins(14, 13, 12, 14)
        panel.setSpacing(6)
        top = QHBoxLayout()
        shield = QLabel()
        shield.setPixmap(icon("shield", "#087F70").pixmap(18, 18))
        top.addWidget(shield)
        title = QLabel("仅暂存模式")
        title.setStyleSheet("font-weight:600;color:#176D5F;")
        top.addWidget(title, 1)
        panel.addLayout(top)
        hint = QLabel("正式提交由你确认")
        hint.setObjectName("muted")
        panel.addWidget(hint)
        left.addSpacing(10)
        left.addWidget(mode)
        left.addSpacing(10)
        bottom = QHBoxLayout()
        bottom.setContentsMargins(10, 0, 0, 0)
        version = QLabel(f"桌面版  {APP_VERSION}")
        version.setObjectName("section")
        bottom.addWidget(version, 1)
        self.exit_button = FlatButton("退出", "ghost")
        self.exit_button.setToolTip("退出程序并停止后台刷新")
        self.exit_button.clicked.connect(self.exit_requested.emit)
        bottom.addWidget(self.exit_button)
        left.addLayout(bottom)
        layout.addWidget(self.sidebar)
        layout.addWidget(self.stack, 1)

    def switch_to(self, key: str):
        if key in self.pages:
            self.nav.setCurrentRow(list(self.pages).index(key))

    def set_tray(self, tray):
        self._tray = tray

    def enable_hide_to_tray(self, enabled: bool):
        self._hide_to_tray = enabled

    def closeEvent(self, event):
        if self._hide_to_tray and self._tray is not None:
            event.ignore()
            self.hide()
        elif self.isSignalConnected(self.metaObject().method(self.metaObject().indexOfSignal("exit_requested()"))):
            event.ignore()
            self.exit_requested.emit()
        else:
            event.accept()
