"""Shared page headings, panels and form controls."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QSizePolicy, QVBoxLayout, QWidget)


class PageHeader(QWidget):
    def __init__(self, title: str, subtitle: str = "", parent=None):
        super().__init__(parent)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(10)
        left = QVBoxLayout()
        left.setSpacing(4)
        self.title = QLabel(title)
        self.title.setObjectName("pageTitle")
        left.addWidget(self.title)
        self.subtitle = QLabel(subtitle)
        self.subtitle.setObjectName("muted")
        self.subtitle.setWordWrap(True)
        self.subtitle.setVisible(bool(subtitle))
        left.addWidget(self.subtitle)
        self.row.addLayout(left, 1)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)

    def add(self, widget):
        self.row.addWidget(widget, 0, Qt.AlignVCenter)
        return widget


class Card(QFrame):
    def __init__(self, title: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("card")
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(20, 20, 20, 20)
        self._layout.setSpacing(12)
        if title:
            lab = QLabel(title)
            lab.setObjectName("cardTitle")
            self._layout.addWidget(lab)

    def add(self, widget: QWidget):
        self._layout.addWidget(widget)
        return widget

    def add_stretch(self):
        self._layout.addStretch(1)


class FlatButton(QPushButton):
    def __init__(self, text: str = "", variant: str = "default", parent=None):
        super().__init__(text, parent)
        self.setProperty("variant", variant)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(36)


class LabeledField(QWidget):
    def __init__(self, label: str, field: QWidget, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lab = QLabel(label)
        lab.setObjectName("fieldLabel")
        lab.setBuddy(field)
        field.setAccessibleName(label)
        lay.addWidget(lab)
        lay.addWidget(field)


class Toggle(QCheckBox):
    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setObjectName("toggle")
        self.setCursor(Qt.PointingHandCursor)
