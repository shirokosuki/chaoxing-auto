# -*- coding: utf-8 -*-
"""插件基类：所有第三方插件继承 BasePlugin。

约定：
- name / version 用于展示；
- 生命周期：on_init（加载后）→ on_start（任务开始）→ on_stop（任务结束）；
- on_event(event, payload) 响应引擎 hook（pre_login/post_fetch/pre_submit/post_submit）。
"""
from __future__ import annotations


class BasePlugin:
    name: str = "base"
    version: str = "0.1.0"

    def on_init(self, ctx=None) -> None:
        """插件被管理器加载后调用一次。"""

    def on_start(self, ctx=None) -> None:
        """自动化任务开始时调用。"""

    def on_stop(self, ctx=None) -> None:
        """自动化任务结束时调用。"""

    def on_event(self, event: str, payload: dict = None) -> None:
        """响应引擎 hook（可原地修改 payload）。"""
