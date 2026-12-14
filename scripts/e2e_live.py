# -*- coding: utf-8 -*-
"""真实端到端测试（安全版）：登录 → 抓课程/作业 → 抓题 → LLM 答题 → 回填 → 暂时保存。

安全约束：
- confirm_submit 恒为 False，绝不点击「提交」按钮；只回填 + 点「暂时保存」。
- 题目/保存按钮找不到时 strict 模式直接抛错停止（无 while 死循环）。
- LLM 超时/网络卡顿：有限次退避重试，超上限抛错停止。

用法：
    python scripts/e2e_live.py [--course "算法与数据结构"] [--assignment "第6章 简答题-1"] [--dry]
    --dry  只走到「抓题」为止，不调 LLM、不回填，用于先确认链路元素定位正确。
"""
import argparse
import os
import sys

# 让脚本目录外的 src 包可导入（scripts/ 的上一级即项目根）
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from PySide6.QtCore import QCoreApplication

from src.core.auth import AuthManager
from src.core.state import EngineState
from src.core.engine import AutomationEngine
from src.core.signals import signals
from src.utils.throttle import Throttle


def build_engine(course_name: str, dry: bool):
    """命令行范围只在本次运行生效，不覆盖桌面版的选择。"""
    class CourseScope:
        def selected_courses(self):
            return [course_name]

    class DryReviewer:
        def answer_and_cache(self, questions):
            from types import SimpleNamespace
            return [SimpleNamespace(answer="") for _ in questions]

    return AutomationEngine(
        store=CourseScope(),
        reviewer=DryReviewer() if dry else None,
        throttle=Throttle(enabled=True),   # 真实运行：带随机延时，模拟真人
        confirm_submit=False,               # 硬性不提交
    )


def wire(engine, dry: bool):
    engine.log.connect(lambda lv, m: print(f"[{lv}] {m}", flush=True))
    engine.error.connect(lambda m: print(f"[ERROR] {m}", flush=True))
    engine.state_changed.connect(
        lambda s, c: print(f"[STATE] {s} {c}", flush=True))
    def _on_qs(qs):
        print(f"[QUESTIONS] {len(qs)} 道题", flush=True)
        for q in qs:
            stem = (q.get("stem") or "").strip().replace("\n", " ")
            print(f"  - Q{q.get('id')} [{q.get('type')}] {stem[:200]}", flush=True)
    signals.questions_loaded.connect(_on_qs)
    signals.answer_generated.connect(
        lambda d: print(f"[ANSWER] Q{d['question']['id']} ({d['question']['type']}) -> {str(d['answer'])[:120]}", flush=True))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--course", default="算法与数据结构")
    ap.add_argument("--assignment", default="第6章 简答题-1")
    ap.add_argument("--dry", action="store_true",
                    help="只抓题，不调 LLM / 不回填")
    args = ap.parse_args()

    qapp = QCoreApplication.instance() or QCoreApplication(sys.argv)

    auth = AuthManager()
    if not auth._is_valid():
        print("[FATAL] 无有效登录态，请先运行 scripts/login.py 登录。", flush=True)
        return 2

    print(f"[E2E] 目标课程=『{args.course}』 目标作业=『{args.assignment}』 dry={args.dry}", flush=True)
    if not args.course.strip() or not args.assignment.strip():
        ap.error("必须提供课程名和唯一作业标题")
    eng = build_engine(args.course, args.dry)
    wire(eng, args.dry)

    eng.run(assignment_title=args.assignment)
    print(f"[E2E] 结束。最终状态 = {eng.state.value}", flush=True)
    return 0 if eng.state is EngineState.FINISHED else 1


if __name__ == "__main__":
    sys.exit(main())
