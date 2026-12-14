# -*- coding: utf-8 -*-
"""仅在离线合成页面验证暂存识别、按钮隔离和本次保存反馈。"""
import html
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from playwright.sync_api import sync_playwright

from src.core.drafts import DraftGuard


SAVE = """<a href="javascript:;" onclick="saveWork();" class="fl" tabindex="0">暂时保存</a>"""
SUBMIT = """<a href="javascript:;" onclick="submitValidate();" class="completeBtn fl"
               tabindex="0" role="button">提交</a>"""


def document(buttons="", *, initial="", feedback="保存成功", extra="", script=""):
    """模拟作业页。记录所有按钮点击和表单提交，即使页面拦截了默认行为。"""
    return f"""<!doctype html><meta charset="utf-8">
    <div class="questionLi" data="1"><textarea id="answer1"></textarea></div>
    <div class="sub-button fr" id="submitFocus">{buttons}{SUBMIT}</div>
    <div id="saveStatus" role="status">{html.escape(initial)}</div>
    <div id="ariaHtmlEnd" aria-label="{html.escape(initial)}"></div>
    {extra}
    <script>
      window.actions = [];
      document.addEventListener('click', event => {{
        const el = event.target.closest('a, button, input[type=submit], [role=button]');
        if (el) actions.push(el.innerText.trim() || el.value);
      }}, true);
      document.addEventListener('submit', event => {{
        event.preventDefault();
        actions.push('form-submit');
      }}, true);
      function submitValidate() {{ actions.push('submitValidate'); }}
      function saveWork() {{
        const message = {json.dumps(feedback)};
        if (message !== null) setTimeout(() => {{
          document.getElementById('ariaHtmlEnd').setAttribute('aria-label', message);
          document.getElementById('saveStatus').textContent = message;
        }}, 50);
      }}
      {script}
    </script>"""


class DraftPageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        context = self.browser.new_context(offline=True, service_workers="block")
        self.addCleanup(context.close)
        context.route("**/*", lambda route: route.abort())
        context.set_default_timeout(2500)
        self.page = context.new_page()

    def guard(self, markup):
        self.page.set_content(markup)
        return DraftGuard(self.page, timeout_ms=900)

    def check_save(self, guard, mode, expected, frame=None):
        target = frame or self.page
        self.assertEqual(guard.detect(), mode)
        self.assertEqual(target.evaluate("window.actions"), [])
        guard.arm()
        target.locator("#answer1").fill("离线演示")
        self.assertEqual(guard.finish(), expected)
        self.assertEqual(target.evaluate("window.actions"), ["暂时保存"] if mode == "manual" else [])

    def check_no_write(self, markup):
        guard = self.guard(markup)
        mode = guard.detect()
        self.assertIn(mode, ("local", "readonly"))
        if mode == "local":
            # 本地模式下引擎不会回填，finish 也不应触发按钮。
            guard.arm()
            self.assertEqual(guard.finish(), "local")
        self.assertEqual(self.page.locator("#answer1").input_value(), "")
        self.assertEqual(self.page.evaluate("window.actions"), [])

    def test_original_save_work_next_to_submit(self):
        self.check_save(self.guard(document(SAVE)), "manual", "saved")

    def test_delayed_button(self):
        script = f"""setTimeout(() => document.getElementById('submitFocus')
            .insertAdjacentHTML('afterbegin', {json.dumps(SAVE)}), 140);"""
        self.check_save(self.guard(document(script=script)), "manual", "saved")

    def test_hidden_save(self):
        self.check_no_write(document(f'<div style="display:none">{SAVE}</div>'))

    def test_disabled_save(self):
        self.check_no_write(document(
            '<button type="button" disabled onclick="saveWork()">暂时保存</button>'))

    def test_submit_only(self):
        self.check_no_write(document())

    def test_implicit_form_submit_is_unsafe_even_with_save_label(self):
        self.check_no_write(document('<form><button>暂时保存</button></form>'))

    def test_same_origin_frame(self):
        child = html.escape(document(SAVE), quote=True)
        guard = self.guard(document(extra=f'<iframe name="work" srcdoc="{child}"></iframe>'))
        frame = self.page.frame(name="work")
        self.assertIsNotNone(frame)
        self.check_save(guard, "manual", "saved", frame=frame)
        self.assertEqual(self.page.evaluate("window.actions"), [])

    def test_autosave_time_changed_after_input(self):
        script = """document.getElementById('answer1').addEventListener('input', () => {
            setTimeout(() => {
              document.getElementById('saveStatus').textContent = '当前已自动保存 12:35:00';
            }, 50);
        });"""
        guard = self.guard(document(initial="当前已自动保存 12:34:56", script=script))
        self.check_save(guard, "auto", "saved")

    def test_stale_autosave_time_is_not_confirmation(self):
        guard = self.guard(document(initial="当前已自动保存 12:34:56"))
        self.check_save(guard, "auto", "unconfirmed")

    def test_stale_success_is_not_confirmation(self):
        guard = self.guard(document(SAVE, initial="保存成功", feedback=None))
        self.check_save(guard, "manual", "unconfirmed")

    def test_new_failure_after_save(self):
        guard = self.guard(document(SAVE, feedback="保存失败"))
        self.check_save(guard, "manual", "failed")

    def test_readonly_status(self):
        markup = document(extra='<p class="status fl">待批阅</p>').replace(
            '<textarea id="answer1"', '<textarea readonly id="answer1"')
        self.assertEqual(self.guard(markup).detect(), "readonly")
        self.assertEqual(self.page.evaluate("window.actions"), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
