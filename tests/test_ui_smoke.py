# -*- coding: utf-8 -*-
"""Phase 5 验收：主题/主窗口/托盘/通用组件可构建（offscreen 无显示）。"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import sys
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication, QLineEdit

PASS = []
FAIL = []
def check(c, m):
    (PASS if c else FAIL).append(m)
    print(f"  [{'PASS' if c else 'FAIL'}] {m}")

def main():
    app = QApplication.instance() or QApplication([])

    from src.ui.theme import get_stylesheet, make_app_icon, COLORS
    from src.ui.main_window import MainWindow, NAV_ITEMS
    from src.ui.tray import TrayIcon
    from src.ui.widgets.common import Card, FlatButton, LabeledField, Toggle

    ss = get_stylesheet()
    check(len(ss) > 800, f"主题样式表长度 ({len(ss)})")
    check("navBar" in ss and 'QPushButton[variant="primary"]' in ss, "主题含导航/按钮变体规则")
    check(len(COLORS) >= 8, "配色常量完整")
    icon = make_app_icon()
    check(not icon.isNull(), "应用图标生成成功")

    w = MainWindow()
    check(w.nav.count() == w.stack.count() == len(NAV_ITEMS) == 8, f"导航/页面数 = {w.nav.count()}/{w.stack.count()}")
    check(w.windowTitle() == "学习通自动作业助手", "窗口标题正确")
    w.show()
    app.processEvents()
    check(w.stack.currentIndex() == 0, "默认停在总览页")

    w.switch_to("llm")
    app.processEvents()
    check(w.stack.currentWidget() is w.pages["llm"], "switch_to 切换页面正常")
    check("Ctrl+4" in w.nav.currentItem().toolTip(), "保留模型设置快捷键")
    w.switch_to("video")
    check(w.stack.currentWidget() is w.pages["video"] and w.nav.currentRow() == 3, "视频连播位于作业清单下方")
    check("Ctrl+8" in w.nav.currentItem().toolTip(), "视频连播有独立快捷键")

    tray = TrayIcon(w)
    check(tray.toolTip() == "学习通自动作业助手", "托盘工具提示正确")
    check(tray.contextMenu() is not None, "托盘右键菜单已装配")
    w.set_tray(tray)
    w.enable_hide_to_tray(True)

    card = Card("测试卡片")
    btn = FlatButton("主要按钮", variant="primary")
    field = LabeledField("标签", QLineEdit())
    toggle = Toggle("开关")
    card.add(btn)
    card.add(field)
    card.add(toggle)
    check(btn.property("variant") == "primary", "FlatButton 变体属性正确")
    check(btn.text() == "主要按钮", "FlatButton 文本正确")
    check(toggle.property("objectName") == "toggle", "Toggle objectName 正确")

    w.close()
    print(f"\n结果: {len(PASS)} 通过, {len(FAIL)} 失败")
    return 1 if FAIL else 0

if __name__ == "__main__":
    sys.exit(main())
