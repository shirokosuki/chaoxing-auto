"""Desktop theme and resolution-independent line icons."""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

from src.utils.paths import resource_path

COLORS = {
    "bg": "#F4F7F7", "surface": "#FFFFFF", "primary": "#087F70",
    "primary_hover": "#066C60", "text": "#182F31", "muted": "#607474",
    "border": "#DFE7E6", "danger": "#B7393E", "success": "#087F70",
}
_RES = resource_path("src", "resources")
_PATHS = {
    "dashboard": "M4 3h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1Zm11 0h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1h-5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1ZM4 14h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1v-5a1 1 0 0 1 1-1ZM15 14h5a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1h-5a1 1 0 0 1-1-1v-5a1 1 0 0 1 1-1Z",
    "courses": "M12 6Q8 3 2 4v15q6-1 10 2 4-3 10-2V4q-6-1-10 2v15",
    "assignments": "M9 5H6q-2 0-2 2v13q0 2 2 2h12q2 0 2-2V7q0-2-2-2h-3M10 2h4q1 0 1 1v3H9V3q0-1 1-1ZM8 13l3 3 5-6",
    "video": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM10 8l6 4-6 4Z",
    "llm": "M10 4q1 8 8 9-7 1-8 9-1-8-8-9 7-1 8-9ZM18 1q.5 4 4 4.5Q18.5 6 18 10q-.5-4-4-4.5Q17.5 5 18 1Z",
    "schedule": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM12 6v6l4 2.5",
    "logs": "M6 2h9l5 5v13a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2ZM14 2v6h6M8 12h8M8 16h6",
    "plugins": "M3 9V5h5a3 3 0 1 1 6 0h5v5a3 3 0 1 1 0 6v5h-5a3 3 0 0 0-6 0H3v-5a3 3 0 0 0 0-6Z",
    "arrow": "M4 12h16m-7-7 7 7-7 7",
    "chevron": "m9 6 6 6-6 6",
    "refresh": "M3 11a9 9 0 0 1 15-5l3 3m0-6v6h-6M21 13a9 9 0 0 1-15 5l-3-3m0 6v-6h6",
    "shield": "M12 2 3 6v5q0 7 9 11 9-4 9-11V6L12 2ZM8.5 12l2.5 2.5 5-5",
    "play": "M6 4q0-2 2-1l13 9-13 9q-2 1-2-1Z",
    "pause": "M8 5v14M16 5v14",
    "stop": "M5 5h14v14H5Z",
    "check": "m4 12 5 5L20 6",
    "done": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM7 12l3 3 7-7",
    "search": "M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0ZM16 16l6 6",
    "key": "M21 8a6 6 0 1 0-11 3l-8 8v3h5v-3h3v-3l3-3a6 6 0 0 0 8-5Zm-4-1h.1",
    "eye": "M2 12q10-16 20 0-10 16-20 0ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z",
    "eye_off": "M2 2l20 20M9 5Q17 3 22 12l-3 4M5 7l-3 5q6 10 14 6",
    "settings": "M3 7h4m6 0h8M3 17h9m6 0h3M13 7a3 3 0 1 1-6 0 3 3 0 0 1 6 0ZM18 17a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z",
    "download": "M12 2v13m-5-5 5 5 5-5M3 15v5q0 1 1 1h16q1 0 1-1v-5",
    "calendar": "M5 5h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 2-2ZM8 3v4m8-4v4M3 10h18M8 15h1m3 0h1",
    "info": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM12 11v6M12 7v.5",
    "list": "M9 6h12M9 12h12M9 18h12M3 6h1M3 12h1M3 18h1",
}
_PATHS.update(book=_PATHS["courses"], clipboard=_PATHS["assignments"],
              clock=_PATHS["schedule"], spark=_PATHS["llm"])


@lru_cache(maxsize=1)
def get_stylesheet():
    css = (_RES / "styles" / "flat.qss").read_text(encoding="utf-8")
    css += "\n" + (_RES / "styles" / "checks.qss").read_text(encoding="utf-8")
    return css.replace("__ICONS__", (_RES / "icons").as_posix())


def get_light_palette():
    p = QPalette()
    for role, color in {
        QPalette.Window: COLORS["bg"], QPalette.WindowText: COLORS["text"], QPalette.Base: "#ffffff",
        QPalette.AlternateBase: "#F8FAFA", QPalette.Text: COLORS["text"], QPalette.Button: "#ffffff",
        QPalette.ButtonText: COLORS["text"], QPalette.Highlight: COLORS["primary"],
        QPalette.HighlightedText: "#ffffff", QPalette.Link: COLORS["primary"],
        QPalette.PlaceholderText: "#869695", QPalette.ToolTipBase: COLORS["text"], QPalette.ToolTipText: "#ffffff",
    }.items():
        p.setColor(role, QColor(color))
    for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
        p.setColor(QPalette.Disabled, role, QColor("#829593"))
    return p


@lru_cache(maxsize=128)
def icon(name, color="#526763", size=20):
    path = _PATHS.get(name, _PATHS["info"])
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
           f'<path d="{path}" stroke="{color}" fill="none" stroke-width="1.85" '
           'stroke-linecap="round" stroke-linejoin="round"/></svg>')
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    result = QIcon()
    for scale in (1, 2):
        pm = QPixmap(size * scale, size * scale)
        pm.fill(Qt.transparent)
        painter = QPainter(pm)
        renderer.render(painter)
        painter.end()
        pm.setDevicePixelRatio(scale)
        result.addPixmap(pm)
    return result


def make_app_icon():
    return QIcon(str(_RES / "icons" / "logo.svg"))
