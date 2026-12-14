# -*- coding: utf-8 -*-
"""Phase 2.8 验收（离线）：引擎状态机（无登录态→ERROR+login_required）与单作业处理（抓题→答题→回填）。"""
import os
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from playwright.sync_api import sync_playwright

from src.core.auth import AuthManager
from src.core.state import EngineState
from src.core.engine import AutomationEngine
from src.core.submitter import Submitter
from src.core.signals import signals
from src.utils.throttle import Throttle

PASS = []
FAIL = []


def check(c, m):
    (PASS if c else FAIL).append(m)
    print(f"  [{'PASS' if c else 'FAIL'}] {m}")


def block_non_document(route):
    if route.request.resource_type == "document":
        route.continue_()
    else:
        route.abort()


class FakeReviewer:
    def answer_and_cache(self, questions):
        class R:
            def __init__(self, q, ans):
                self.question = q.to_dict()
                self.answer = ans

        return [R(q, "邻接表: 1-2,1-3; MST: (1,2),(2,3)") for q in questions]


class CaptureSubmitter:
    """真实回填，但记录结果且不真点保存（离线）。"""

    def __init__(self):
        self.real = Submitter()
        self.calls = 0
        self.filled_answers = {}
        self.last_value = ""
        self.saved = False

    def fill(self, page, questions, answers):
        self.calls += 1
        self.filled_answers = dict(answers)
        n = self.real.fill(page, questions, answers)
        try:
            self.last_value = page.evaluate("document.getElementById('answer900000').value")
        except Exception:
            pass
        return n

    def save(self, page):
        self.saved = True
        return True


class NoLoginAuth:
    """无登录态且登录窗口失败（离线测试替身），避免真实弹窗。"""
    def __init__(self):
        self.storage_path = Path("data/__nonexistent_auth__.json")

    def _is_valid(self):
        return False

    def login_interactive(self, headless=False, timeout=120000):
        return False


def test_login_required():
    got = []

    def cb(reason):
        got.append(reason)

    signals.login_required.connect(cb)
    try:
        eng = AutomationEngine(auth=NoLoginAuth(), throttle=Throttle(enabled=False))
        eng.run()
        check(eng.state is EngineState.ERROR, f"无登录态 → ERROR (实际 {eng.state})")
        check(len(got) == 1, f"login_required 触发一次 (实际 {len(got)})")
    finally:
        signals.login_required.disconnect(cb)


def test_process_assignment_offline():
    html_uri = (Path(__file__).parent / "fixtures/sample_task.html").as_uri()
    qloaded = []

    def cbq(lst):
        qloaded.append(lst)

    signals.questions_loaded.connect(cbq)
    cap = CaptureSubmitter()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            context = browser.new_context()
            context.route("**/*", block_non_document)
            eng = AutomationEngine(throttle=Throttle(enabled=False),
                                   reviewer=FakeReviewer(), submitter=cap)
            eng._process_assignment(context, {"name": "测试课"},
                                    {"answer_url": html_uri, "title": "Kruskal练习"})
            browser.close()

        check(cap.calls == 1, f"fill 调用一次 (实际 {cap.calls})")
        check(cap.filled_answers.get("900000", "").startswith("邻接表"),
              f"回填答案映射正确 (实际 {cap.filled_answers})")
        check(cap.last_value == cap.filled_answers.get("900000", ""),
              f"textarea 已写入答案 (len={len(cap.last_value)})")
        check(cap.saved is True, "已触发暂时保存（save）")
        check(len(qloaded) == 1 and len(qloaded[0]) == 1,
              f"questions_loaded 触发 1 道题 (实际 {[len(x) for x in qloaded]})")
    finally:
        signals.questions_loaded.disconnect(cbq)


def main():
    test_login_required()
    test_process_assignment_offline()
    print(f"\n结果: {len(PASS)} 通过, {len(FAIL)} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
