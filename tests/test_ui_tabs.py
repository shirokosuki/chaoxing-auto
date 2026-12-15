# -*- coding: utf-8 -*-
"""标签页 + build_pages 组装 + 依赖注入（离网、offscreen）。"""
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from src.config.manager import ConfigManager
from src.config.selection import SelectionStore
from src.core.signals import signals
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
from src.ui.theme import get_stylesheet
from src.utils.log_privacy import redact_log_text

app = QApplication.instance() or QApplication([])
app.setStyleSheet(get_stylesheet())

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
db.add_log("WARN", "视频连播 · 历史记录 https://example.org/secret_path;jsessionid=secret_session")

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

logs.resize(754, 620)  # 主窗口最小宽度 960，左边栏 206。
logs.show()
app.processEvents()
check("logs 最小窗口容纳搜索、筛选和复制导出", logs.width() <= 754
      and logs.search.width() > 160
      and not logs.source_filter.geometry().intersects(logs.filter.geometry())
      and not logs.btn_copy.geometry().intersects(logs.btn_export.geometry()))
check("logs 默认全部来源且历史链接已隐藏", logs.source_filter.currentText() == "全部来源"
      and "历史记录" in logs.text.toPlainText() and "secret" not in logs.text.toPlainText())
logs.source_filter.setCurrentText("视频连播")
signals.log.emit("ERROR", "其他模块提到视频连播 · 无关日志")
signals.log.emit("ERROR", "视频连播 · 5.2 弹题 AI 请求失败 token=secret1 学号：secret2")
signals.log.emit("ERROR", "视频连播 · 2.3 讨论失败 Cookie: a=secret3; b=secret4")
app.processEvents()
video_text = logs.text.toPlainText()
check("logs 按前缀筛选历史和实时视频日志", "测试日志" not in video_text and "无关" not in video_text
      and "[WARNING]" in video_text and "secret" not in video_text
      and 0 <= video_text.find("历史记录") < video_text.find("5.2") < video_text.find("2.3"))
logs.filter.setCurrentText("ERROR")
check("logs 视频日志可按级别筛选", "历史记录" not in logs.text.toPlainText()
      and "讨论失败" in logs.text.toPlainText())
logs.search.setText("ai")
filtered = logs.text.toPlainText()
check("logs 来源、级别和搜索组合筛选", "弹题 AI" in filtered and "讨论失败" not in filtered)
with patch("src.ui.tabs.logs_tab.QApplication") as app_mock:
    logs.btn_copy.click()
    app_mock.clipboard.return_value.setText.assert_called_once_with(filtered)
    check("logs 复制反馈", logs.btn_copy.text() == "已复制" and logs._copy_timer.isActive())
    logs._copy_timer.timeout.emit()
    check("logs 复制提示复原", logs.btn_copy.text() == "复制当前结果")
logs.export_to(out)
check("logs 导出与当前脱敏内容一致", Path(out).read_text(encoding="utf-8") == filtered + "\n")
logs.search.setText("secret")
check("logs 脱敏前内容不可搜索且空结果禁用操作", not logs.text.toPlainText()
      and not logs.btn_copy.isEnabled() and not logs.btn_export.isEnabled())
logs.search.clear()
logs.source_filter.setCurrentText("全部来源")
check("logs 切回全部来源仍保留级别", "测试日志二" in logs.text.toPlainText()
      and "测试日志一" not in logs.text.toPlainText() and logs.btn_copy.isEnabled())
logs.hide()

raw = ("视频连播 · 请求失败 Authorization: Basic sensitive1\n"
       '设置 {"api_key": "sensitive2", "password": "sensitive3 secret"}\n'
       "uid=sensitive4 clazzId=sensitive5 bearer sensitive6+/= sk-sensitive7\n"
       "https://example.org/?key=sensitive8\nCookie: a=sensitive9; b=sensitive10")
masked = redact_log_text(raw)
check("logs 脱敏保留来源、屏蔽凭据且可重复执行", masked.startswith("视频连播 · 请求失败")
      and "sensitive" not in masked and "secret" not in masked and redact_log_text(masked) == masked)
legacy = ("视频连播 · 密钥sk-secret1 认证Bearer secret2 API Key: secret3\n"
          "用户密码：secret4 帐号=secret5 sessionid=secret6\n"
          'cookies: {"_uid": "secret7", "_d": "secret8"}')
logs.append("ERROR", legacy)
logs.search.setText("密钥")
logs.export_to(out)
check("logs 紧邻中文的凭据及旧版登录字段在显示、导出时脱敏",
      "视频连播 · 密钥" in logs.text.toPlainText() and "secret" not in logs.text.toPlainText()
      and "secret" not in Path(out).read_text(encoding="utf-8"))

# 8. plugins 占位
plugins = widgets["plugins"]
check("plugins 无 manager 显示占位", plugins.list.count() == 1 and "暂无" in plugins.list.item(0).text())

# 汇总
failed = [n for n, ok in checks if not ok]
for n, ok in checks:
    print(("PASS " if ok else "FAIL ") + n)
print(f"--- {len(checks) - len(failed)}/{len(checks)} passed ---")
sys.exit(1 if failed else 0)
