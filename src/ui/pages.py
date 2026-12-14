# -*- coding: utf-8 -*-
"""页面组装：把引擎、数据库、配置和选择状态接到各页，供 MainWindow 使用。"""
from __future__ import annotations

from src.config.manager import ConfigManager
from src.config.selection import SelectionStore
from src.db.db import Database
from src.ui.tabs.assignments_tab import AssignmentsTab
from src.ui.tabs.courses_tab import CoursesTab
from src.ui.tabs.dashboard_tab import DashboardTab
from src.ui.tabs.llm_tab import LLMTab
from src.ui.tabs.logs_tab import LogsTab
from src.ui.tabs.plugins_tab import PluginsTab
from src.ui.tabs.schedule_tab import ScheduleTab
from src.ui.tabs.video_tab import VideoTab


def build_pages(engine=None, db=None, config_manager=None, store=None,
                plugin_manager=None) -> dict:
    """组装页面工厂。

    所有依赖皆可注入（测试用内存库/临时配置）；未注入则创建默认实例。
    返回 {key: factory}，factory 无参返回 QWidget 页面。
    """
    cm = config_manager or ConfigManager()
    cm.load()
    st = store or SelectionStore()
    database = db or Database()
    return {
        "dashboard": lambda: DashboardTab(engine=engine, store=st, db=database, config_manager=cm),
        "courses": lambda: CoursesTab(db=database, store=st),
        "assignments": lambda: AssignmentsTab(db=database, store=st),
        "video": lambda: VideoTab(engine=engine, db=database),
        "llm": lambda: LLMTab(config_manager=cm),
        "schedule": lambda: ScheduleTab(config_manager=cm),
        "logs": lambda: LogsTab(db=database),
        "plugins": lambda: PluginsTab(manager=plugin_manager),
    }
