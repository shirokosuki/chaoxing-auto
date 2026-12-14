# -*- coding: utf-8 -*-
"""标签页 + build_pages 组装 + 依赖注入（离网、offscreen）。"""
import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from src.config.manager import ConfigManager
from src.config.selection import SelectionStore
from src.db.db import Database
from src.llm.base import LLMConfig
from src.ui.pages import build_pages
from src.ui.tabs.assignments_tab import AssignmentsTab
from src.ui.tabs.courses_tab import CoursesTab
from src.ui.tabs.dashboard_tab import DashboardTab
from src.ui.tabs.llm_tab import LLMTab
from src.ui.tabs.logs_tab import LogsTab
from src.ui.tabs.plugins_tab import PluginsTab
from src.ui.tabs.schedule_tab import ScheduleTab

app = QApplication.instance() or QApplication([])

checks = []
def check(name, cond):
    checks.append((name, bool(cond)))

tmp = tempfile.mkdtemp()
db = Database(":memory:")
cid_a = db.save_course("课程A", "urlA")
cid_b = db.save_course("课程B", "urlB")
db.save_assignment(cid_a, "作业1", "todo", "r1")
db.save_assignment(cid_a, "作业2", "done", "r2")
db.save_assignment(cid_b, "作业3", "todo", "r3")
db.add_log("INFO", "测试日志一")
db.add_log("ERROR", "测试日志二")

store = SelectionStore(os.path.join(tmp, "sel.json"))
cfg_path = os.path.join(tmp, "cfg.json")
cm = ConfigManager(cfg_path)

# 1. build_pages 组装独立视频页和原有页面
pages = build_pages(db=db, store=store, config_manager=cm, engine=None)
check("build_pages 返回 8 键", set(pages.keys()) == {
    "dashboard", "courses", "assignments", "video", "llm", "schedule", "logs", "plugins"})
widgets = {k: f() for k, f in pages.items()}
check("每页工厂返回 QWidget", all(hasattr(w, "resize") for w in widgets.values()))

# 2. dashboard（engine=None → 按钮禁用）
dash = widgets["dashboard"]
check("dashboard 状态含 空闲", "空闲" in dash.state_label.text())
check("dashboard engine=None 按钮禁用",
      not dash.btn_start.isEnabled() and not dash.btn_stop.isEnabled())

# 3. courses 选择/筛选
courses_tab = widgets["courses"]
courses_tab.load_courses([
    {"id": "课程A", "name": "课程A"},
    {"id": "课程B", "name": "课程B"},
])
check("courses 列表 2 项", courses_tab.list.count() == 2)
courses_tab.select_all()
check("courses 全选 2", courses_tab.selected_courses() == ["课程A", "课程B"])
check("courses 选择已持久化", set(store.selected_courses()) == {"课程A", "课程B"})
courses_tab.filter.setText("课程A")
check("courses 筛选后 1 项", courses_tab.list.count() == 1)

# 4. assignments 分组 + 勾选同步 store
assign_tab = widgets["assignments"]
assign_tab.load(
    [{"id": cid_a, "name": "课程A"}, {"id": cid_b, "name": "课程B"}],
    {cid_a: [{"title": "作业1", "status": "todo"},
             {"title": "作业2", "status": "done"}],
     cid_b: [{"title": "作业3", "status": "todo"}]},
)
check("assignments 顶级课程 2", assign_tab.tree.topLevelItemCount() == 2)
top = assign_tab.tree.topLevelItem(0)
check("assignments 课程A 子项 2", top.childCount() == 2)
child = top.child(0)
child.setCheckState(0, Qt.Checked)
check("assignments 勾选后 selected 含 作业1", "作业1" in assign_tab.selected_assignments())
check("assignments 勾选持久化到 store", "作业1" in store.selected_assignments())

# 5. schedule 保存
sched = widgets["schedule"]
sched.t_enabled.setChecked(True)
sched.sp_interval.setValue(45)
sched.t_auto.setChecked(True)
sched.save()
check("schedule 保存 enabled=True", cm.settings.schedule.enabled is True)
check("schedule 保存 interval=45", cm.settings.schedule.interval_minutes == 45)
check("schedule 配置文件已写入", os.path.exists(cfg_path))

# 6. llm 配置 / 切换 provider 自动填 base+model
llm = widgets["llm"]
check("llm 默认 provider=deepseek", llm.cb_provider.currentText() == "deepseek")
llm.ed_base.clear()
llm.ed_model.clear()
llm.cb_provider.setCurrentText("openai")
check("llm 切 openai 填 base", llm.ed_base.text() == "https://api.openai.com/v1")
check("llm 切 openai 填 model", llm.ed_model.text() == "gpt-4o-mini")
cfg = llm._to_llmconfig()
check("llm _to_llmconfig 类型", isinstance(cfg, LLMConfig))

# 7. logs 回填/追加/导出/筛选
logs = widgets["logs"]
check("logs 回填含 测试日志一", "测试日志一" in logs.text.toPlainText())
logs.append("WARNING", "运行中新日志")
check("logs 追加显示", "运行中新日志" in logs.text.toPlainText())
logs.filter.setCurrentText("ERROR")
check("logs 筛选 ERROR 只剩错误", "测试日志二" in logs.text.toPlainText() and "测试日志一" not in logs.text.toPlainText())
logs.filter.setCurrentText("全部")
out = os.path.join(tmp, "log.txt")
logs.export_to(out)
check("logs 导出文件存在且含内容",
      os.path.exists(out) and "测试日志一" in open(out, encoding="utf-8").read())

# 8. plugins 占位
plugins = widgets["plugins"]
check("plugins 无 manager 显示占位", plugins.list.count() == 1 and "暂无" in plugins.list.item(0).text())

# 汇总
failed = [n for n, ok in checks if not ok]
for n, ok in checks:
    print(("PASS " if ok else "FAIL ") + n)
print(f"--- {len(checks) - len(failed)}/{len(checks)} passed ---")
sys.exit(1 if failed else 0)
