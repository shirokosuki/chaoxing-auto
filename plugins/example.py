# -*- coding: utf-8 -*-
"""示例插件：加载后记录生命周期事件与 hook，可用于验证插件系统。"""
from src.plugins.base import BasePlugin


class ExamplePlugin(BasePlugin):
    name = "example"
    version = "0.1.0"

    def __init__(self):
        self.events = []

    def on_init(self, ctx=None):
        self.events.append("init")

    def on_start(self, ctx=None):
        self.events.append("start")

    def on_stop(self, ctx=None):
        self.events.append("stop")

    def on_event(self, event, payload=None):
        self.events.append(event)
