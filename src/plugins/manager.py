# -*- coding: utf-8 -*-
"""插件管理器：自动扫描插件目录、加载 BasePlugin 子类、分发 hook 事件。"""
from __future__ import annotations

import importlib.util
import inspect
from pathlib import Path

from src.plugins.base import BasePlugin
from src.utils.paths import PLUGIN_DIR


class PluginManager:
    def __init__(self, plugin_dir: str = str(PLUGIN_DIR)):
        self.plugin_dir = Path(plugin_dir)
        self.plugins: list = []
        self._loaded = False

    def _load_module(self, path: Path):
        name = "chaoxing_plugin_" + path.stem
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def discover(self) -> list:
        """扫描插件目录，返回 (PluginClass, path) 列表。"""
        found = []
        if not self.plugin_dir.is_dir():
            return found
        for p in sorted(self.plugin_dir.glob("*.py")):
            if p.name.startswith("_"):
                continue
            try:
                mod = self._load_module(p)
            except Exception:
                continue
            for _name, cls in inspect.getmembers(mod, inspect.isclass):
                if issubclass(cls, BasePlugin) and cls is not BasePlugin:
                    found.append((cls, p))
        return found

    def load(self) -> list:
        """加载（实例化）所有发现的插件。"""
        self.plugins = []
        for cls, _path in self.discover():
            try:
                self.plugins.append(cls())
            except Exception:
                continue
        self._loaded = True
        return self.plugins

    def loaded_plugins(self) -> list:
        """已加载的插件实例列表。"""
        return list(self.plugins)

    def register_builtin(self, plugin: BasePlugin) -> None:
        """内置插件不依赖可写的外置目录，随桌面版一起分发。"""
        if plugin not in self.plugins:
            plugin.on_init()
            self.plugins.insert(0, plugin)

    def list_plugins(self) -> list:
        """已加载插件名称列表。"""
        return [getattr(p, "name", type(p).__name__) for p in self.plugins]

    def init_all(self) -> None:
        self._dispatch("on_init")

    def start_all(self) -> None:
        self._dispatch("on_start")

    def stop_all(self) -> None:
        self._dispatch("on_stop")

    def trigger(self, event: str, payload: dict = None) -> None:
        """向所有插件广播 hook 事件。"""
        self._dispatch("on_event", event, payload)

    def _dispatch(self, method, *args):
        # 第三方插件异常不能阻断其余扩展、主流程或线程清理。
        for p in self.plugins:
            try:
                getattr(p, method)(*args)
            except Exception:
                from src.core.signals import signals
                signals.log.emit("WARN", f"插件 {type(p).__name__} 调用 {method} 失败。")
