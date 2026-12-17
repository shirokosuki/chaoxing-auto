"""普通作业离线回归，从题干、选项和模型提示词一直检查到页面实际保存的字段。"""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.core.answerer import Answerer
from src.core.engine import AutomationEngine
from src.core.fetcher import QuestionFetcher
from src.core.submitter import FillError, Submitter
from src.db.db import Database
from src.llm.review_answer import AnswerReviewer


# 模拟作业页的 addChoice / addMultipleChoice。重复点单选也会取消，
# 隐藏答案按标记的 data 保存，随机排列后它可能与显示的字母不同。
PAGE = """
<button class="completeBtn" onclick="clicks.push('submit')">提交</button>
<script>
window.clicks = [];
function toggle(row, selected, multi) {
    const id = row.getAttribute('qid');
    const marker = row.querySelector('.choice' + id);
    clicks.push(id + marker.innerText);
    const on = !marker.classList.contains(selected);
    if (!multi) {
        for (const sibling of row.parentElement.children) {
            sibling.querySelector('.choice' + id).classList.remove(selected);
            sibling.setAttribute('aria-checked', false);
        }
    }
    marker.classList.toggle(selected, on);
    row.setAttribute('aria-checked', on);
    const checked = document.querySelectorAll('.choice' + id + '.' + selected);
    document.getElementById('answer' + id).value =
        Array.from(checked, x => x.getAttribute('data')).sort().join('');
}
function addChoice(row) { toggle(row, 'check_answer', false); }
function addMultipleChoice(row) { toggle(row, 'check_answer_dx', true); }
</script>
"""


def choices(qid, title, options, *, multiple=False, checked="", code=""):
    marker, selected, action = (("num_option_dx", "check_answer_dx", "addMultipleChoice")
                                if multiple else ("num_option", "check_answer", "addChoice"))
    rows, values = [], []
    for letter, (key, text) in zip("ABCD", options):
        on = letter in checked
        if on:
            values.append(key)
        rows.append(f"""
            <li qid="{qid}" onclick="{action}(this)" aria-checked="{str(on).lower()}">
                <span class="{marker} choice{qid} {selected if on else ''}" data="{key}">{letter}</span>
                <div class="fl answer_p"><p>{text}</p></div>
            </li>""")
    type_field = f'<input type="hidden" id="answertype{qid}" value="{code}">' if code else ""
    return f"""
        <div class="questionLi" id="question{qid}" data="{qid}">
            <h3 aria-hidden="true" class="mark_name">{title}</h3>
            {type_field}
            <input type="hidden" id="answer{qid}" name="answer{qid}" value="{''.join(sorted(values))}">
            <ul aria-hidden="true">{''.join(rows)}</ul>
        </div>"""


STEM = "A library receives 12 boxes of 500 books. How many books arrive?"
TITLE = f'1. <span class="colorShallow">(单选题)</span> {STEM}'
OPTIONS = ["Only 1,200 books.", "Exactly 4,500 books.", "Exactly 6,000 books.", "Over 7,500 books."]
SINGLE = choices("11", TITLE, zip("CBDA", OPTIONS))
MULTI = choices("22", "2. Which are <b>even</b> numbers?", zip("DBCA", ["2", "3", "4", "5"]),
                multiple=True, checked="AB")
JUDGE = choices("33", "3. <p>A square has four equal sides.</p>",
                [("false", "错"), ("true", "对")], code="3")
SHORT = """
<div class="questionLi" id="question44" data="44" typename="简答题">
    <h3 class="mark_name">4. (a) 请简述故事。</h3>
    <textarea id="answer44">旧草稿</textarea>
</div>"""


class AssignmentChoiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bundled = ROOT / "build" / "pw_browsers"
        if bundled.is_dir():
            os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(bundled))
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        ctx = self.browser.new_context(offline=True, service_workers="block")
        self.addCleanup(ctx.close)
        self.page = ctx.new_page()
        self.page.set_default_timeout(2000)
        self.submitter = Submitter(strict=True, timeout=1000)

    def load(self, markup):
        self.page.set_content(PAGE + markup)
        return QuestionFetcher().parse(self.page)

    def test_single_prompt_and_random_storage_key(self):
        q, = self.load(choices("11", TITLE, zip("CBDA", OPTIONS), code="0"))
        self.assertEqual((q.id, q.type_name, q.type_code), ("11", "单选题", "0"))
        self.assertEqual((q.stem, q.options), (STEM, OPTIONS))
        model = Mock()
        model.chat.return_value = "C"
        answer = Answerer(model).answer_one(q)
        prompt = model.chat.call_args.args[0][-1]["content"]
        self.assertIn(STEM, prompt)
        for letter, text in zip("ABCD", OPTIONS):
            self.assertIn(f"{letter}. {text}", prompt)
        self.assertEqual(self.submitter.fill(self.page, [q], {q.id: answer}), 1)
        self.assertEqual(self.page.input_value("#answer11"), "D")
        self.assertEqual(self.page.evaluate("clicks"), ["11C"])

    def test_all_single_choice_sheet_has_separate_rows(self):
        markup = "".join(
            choices(str(i), f"{i}. 【单选题】第{i}题", zip("ABCD", OPTIONS), code="0")
            for i in range(1, 11)
        ).replace('class="fl answer_p"', 'class="fl"')
        questions = self.load(markup)
        self.assertEqual([q.stem for q in questions], [f"第{i}题" for i in range(1, 11)])
        self.assertTrue(all(q.options == OPTIONS for q in questions))
        answers = {q.id: "ABCD"[i % 4] for i, q in enumerate(questions)}
        self.assertEqual(self.submitter.fill(self.page, questions, answers), 10)
        self.assertEqual(self.page.evaluate("clicks"), [k + v for k, v in answers.items()])

    def test_engine_saves_complete_mixed_draft_once(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        model = Mock()
        model.chat.side_effect = ["C", "AC", "true", "简答正文"]
        reviewer = AnswerReviewer(model, db, provider_name="offline", model="fixture")
        engine = AutomationEngine(throttle=Mock(), stealth=Mock(), reviewer=reviewer)
        engine._db = db
        ctx = self.page.context
        saved = []
        ctx.expose_function("observeDraft", lambda draft: saved.append(draft))
        markup = PAGE + SINGLE + MULTI + JUDGE + SHORT + """
            <button type="button" onclick="saveWork()">暂时保存</button>
            <div role="status" id="feedback"></div>
            <script>
              function saveWork() {
                const fields = ['11','22','33','44'].map(id => document.getElementById('answer'+id).value);
                observeDraft({fields, clicks}).then(() => feedback.innerText = '暂存成功');
              }
            </script>"""
        ctx.route("**/*", lambda r: r.fulfill(body=markup, content_type="text/html; charset=utf-8"))
        task = {"title": "混合作业", "answer_url": "https://example.invalid/work"}
        self.assertIs(engine._process_assignment(ctx, {}, task), True)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["fields"], ["D", "CD", "true", "简答正文"])
        self.assertNotIn("submit", saved[0]["clicks"])
        self.assertEqual(len(db.list_answers()), 4)

    def test_mixed_types_replace_existing_and_repeat_without_toggling(self):
        questions = self.load(SINGLE + MULTI + JUDGE + SHORT)
        self.assertEqual([q.type_code for q in questions], ["0", "1", "3", "4"])
        self.assertEqual([q.type_name for q in questions], ["单选题", "多选题", "判断题", "简答题"])
        self.assertEqual([q.options for q in questions], [OPTIONS, ["2", "3", "4", "5"], ["错", "对"], []])
        self.assertEqual(questions[1].stem, "Which are even numbers?")
        self.assertEqual(questions[3].stem, "(a) 请简述故事。")
        model = Mock()
        model.chat.side_effect = ["C", "A、C", "正确", "第一行\n第二行"]
        answerer = Answerer(model)
        answers = {q.id: answerer.answer_one(q) for q in questions}
        for _ in range(2):
            self.assertEqual(self.submitter.fill(self.page, questions, answers), 4)
            self.assertEqual([self.page.input_value("#answer" + q.id) for q in questions],
                             ["D", "CD", "true", "第一行\n第二行"])
            self.assertCountEqual(self.page.evaluate("clicks"), ["11C", "22B", "22C", "33B"])
            self.assertEqual(self.page.locator(".check_answer_dx").all_inner_texts(), ["A", "C"])

    def test_invalid_multi_does_not_partially_write(self):
        # 错误答案在后，也应先检查整份作业，保留前一题的草稿。
        questions = self.load(SHORT + MULTI)
        with self.assertRaises(FillError):
            self.submitter.fill(self.page, questions, {"22": "ACZ", "44": "新内容"})
        self.assertEqual(self.page.evaluate("clicks"), [])
        self.assertEqual(self.page.input_value("#answer22"), "BD")
        self.assertEqual(self.page.input_value("#answer44"), "旧草稿")

    def test_replaced_options_after_generation_are_not_clicked(self):
        questions = self.load(SINGLE)
        self.page.locator(".answer_p p").nth(2).evaluate("el => el.textContent = 'Different option'")
        with self.assertRaises(FillError):
            self.submitter.fill(self.page, questions, {"11": "C"})
        self.assertEqual(self.page.evaluate("clicks"), [])
        self.assertEqual(self.page.input_value("#answer11"), "")

    def test_replaced_stem_with_same_judgment_options(self):
        questions = self.load(JUDGE)
        self.page.locator(".mark_name").evaluate("el => el.textContent = '另一个陈述'")
        with self.assertRaisesRegex(FillError, "题干"):
            self.submitter.fill(self.page, questions, {"33": "对"})
        self.assertEqual(self.page.evaluate("clicks"), [])

    def test_missing_text_does_not_send_empty_choices(self):
        model = Mock()
        q, = self.load(SINGLE.replace(OPTIONS[1], ""))
        with self.assertRaisesRegex(ValueError, "完整选项"):
            Answerer(model).answer_one(q)
        model.chat.assert_not_called()

    def test_judgment_inferred_from_option_text(self):
        q, = self.load(choices("7", "1. 太阳从东方升起。", [("A", "对"), ("B", "错")]))
        self.assertEqual((q.type_name, q.type_code, q.options), ("判断题", "3", ["对", "错"]))
        self.assertEqual(self.submitter.fill(self.page, [q], {"7": "错"}), 1)
        self.assertEqual(self.page.input_value("#answer7"), "B")

    def test_hidden_answer_as_the_only_selection_state(self):
        questions = self.load(JUDGE)
        self.page.evaluate("""() => {
            for (const row of document.querySelectorAll('li')) row.removeAttribute('aria-checked');
            window.addChoice = row => {
                const marker = row.querySelector('.num_option');
                const value = marker.getAttribute('data');
                const field = document.getElementById('answer33');
                field.value = field.value === value ? '' : value;
                clicks.push(marker.innerText);
            };
        }""")
        for _ in range(2):
            self.assertEqual(self.submitter.fill(self.page, questions, {"33": "正确"}), 1)
            self.assertEqual(self.page.input_value("#answer33"), "true")
        self.assertEqual(self.page.evaluate("clicks"), ["B"])

    def test_click_that_does_not_update_the_form_fails(self):
        questions = self.load(SINGLE)
        self.page.evaluate("""() => {
            window.addChoice = row => {
                clicks.push('attempted');
                row.setAttribute('aria-checked', 'true');
                row.querySelector('.num_option').classList.add('check_answer');
            };
        }""")
        with self.assertRaises(FillError):
            self.submitter.fill(self.page, questions, {"11": "C"})
        self.assertIn("attempted", self.page.evaluate("clicks"))
        self.assertEqual(self.page.input_value("#answer11"), "")

    def test_native_controls_also_replace_stale_checks(self):
        questions = self.load("""
            <div class="questionLi" data="5"><h3 class="mark_name">5. 单项</h3>
                <label><input type="radio" name="r" checked>A. 甲</label>
                <label><input type="radio" name="r">B. 乙</label>
            </div>
            <div class="questionLi" data="6"><h3 class="mark_name">6. 多项</h3>
                <label><input type="checkbox" checked>A. 甲</label>
                <label><input type="checkbox">B. 乙</label>
                <label><input type="checkbox">C. 丙</label>
            </div>""")
        self.assertEqual([q.options for q in questions], [["甲", "乙"], ["甲", "乙", "丙"]])
        self.assertEqual(self.submitter.fill(self.page, questions, {"5": "B", "6": "BC"}), 2)
        self.assertEqual(self.page.locator("input").evaluate_all("xs => xs.map(x => x.checked)"),
                         [False, True, False, True, True])

    def test_hidden_templates_and_repeated_option_text_do_not_shift_answers(self):
        questions = self.load("""
            <div class="questionLi" hidden data="5"><h3>隐藏题目</h3></div>
            <div class="questionLi" id="question5" typename="单选题">
                <h3 class="mark_name">1. (单选题) Choose.</h3>
                <label hidden><input type="radio" name="g">隐藏选项</label>
                <label><input type="radio" name="g">A short story</label>
                <label><input type="radio" name="g">A short story</label>
                <label><input type="radio" name="g">Other</label>
            </div>""")
        q, = questions
        self.assertEqual(q.options, ["A short story", "A short story", "Other"])
        self.assertEqual(self.submitter.fill(self.page, questions, {"5": "C"}), 1)
        self.assertTrue(self.page.locator("input").last.is_checked())


if __name__ == "__main__":
    unittest.main(verbosity=2)
