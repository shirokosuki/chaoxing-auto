# -*- coding: utf-8 -*-
"""Phase 8 测试：插件基类 / 管理器扫描加载 / engine hook 分发 / PluginsTab 集成。"""
import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication

from src.core.engine import AutomationEngine
from src.plugins.base import BasePlugin
from src.plugins.manager import PluginManager
from src.ui.tabs.plugins_tab import PluginsTab
from src.utils.throttle import Throttle

app = QApplication.instance() or QApplication([])

checks = []
def check(name, cond):
    checks.append((name, bool(cond)))

tmp = tempfile.mkdtemp()
pdir = os.path.join(tmp, "plugins")
os.makedirs(pdir)

# 一个有效插件 + 一个私有/无插件模块
with open(os.path.join(pdir, "test_plugin.py"), "w", encoding="utf-8") as f:
    f.write('''# -*- coding: utf-8 -*-
from src.plugins.base import BasePlugin

class TestPlugin(BasePlugin):
    name = "test_plugin"
    version = "0.2.0"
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
''')
with open(os.path.join(pdir, "_helper.py"), "w", encoding="utf-8") as f:
    f.write("def not_a_plugin():\n    pass\n")
# 非插件文件（无 BasePlugin 子类）
with open(os.path.join(pdir, "plain.py"), "w", encoding="utf-8") as f:
    f.write("class Foo:\n    pass\n")

# 1. 扫描 + 加载
mgr = PluginManager(pdir)
loaded = mgr.load()
check("manager 只加载 1 个有效插件", len(loaded) == 1)
check("list_plugins 名称正确", mgr.list_plugins() == ["test_plugin"])
check("loaded_plugins 返回实例", isinstance(mgr.loaded_plugins()[0], BasePlugin))
check("已加载实例有 name", mgr.loaded_plugins()[0].name == "test_plugin")

# 2. 生命周期
mgr.init_all()
mgr.start_all()
mgr.stop_all()
p = mgr.loaded_plugins()[0]
check("生命周期 on_init/start/stop 被调用", p.events[:3] == ["init", "start", "stop"])

# 3. hook 分发
mgr.trigger("pre_login", {"x": 1})
check("trigger 分发 hook 事件", "pre_login" in p.events)

# 4. engine hook 集成
eng = AutomationEngine(throttle=Throttle(enabled=False), plugin_manager=mgr)
eng.pre_login({"a": 1})
eng.post_fetch({"a": 1})
eng.pre_submit({"a": 1})
eng.post_submit({"a": 1})
check("engine 四个 hook 已分发",
      all(h in p.events for h in ("pre_login", "post_fetch", "pre_submit", "post_submit")))
# 无插件时 hook 不抛异常
eng2 = AutomationEngine(throttle=Throttle(enabled=False))
check("无插件 hook 返回原负载", eng2.pre_login({"k": "v"}) == {"k": "v"})

# 5. 空目录 / 不存在目录 优雅降级
mgr_none = PluginManager(os.path.join(tmp, "missing"))
check("不存在目录 load 返回空", mgr_none.load() == [])

# 6. PluginsTab 集成
tab = PluginsTab(manager=mgr)
check("PluginsTab 显示插件名", tab.list.count() == 1 and "test_plugin" in tab.list.item(0).text())
tab_empty = PluginsTab(manager=None)
check("PluginsTab 无 manager 显示占位", "暂无" in tab_empty.list.item(0).text())

# 7. 真实 plugins/ 目录加载示例插件（若存在）
real = PluginManager("plugins")
names = real.list_plugins() if real.load() else []
check("真实 plugins 目录含 example", "example" in names)

# 汇总
failed = [n for n, ok in checks if not ok]
for n, ok in checks:
    print(("PASS " if ok else "FAIL ") + n)
print(f"--- {len(checks) - len(failed)}/{len(checks)} passed ---")
sys.exit(1 if failed else 0)
