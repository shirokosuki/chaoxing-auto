"""离线 TEX 编辑器回归。选择和插图使用真实 iframe 内的浏览器 Range。"""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from playwright.sync_api import sync_playwright

from src.core.drafts import DraftGuard
from src.core.fetcher import Question
from src.core.submitter import FillError, Submitter


PAGE = """<!doctype html><meta charset="utf-8">
<button class="completeBtn" onclick="submitValidate()">提交</button>
<div id="workpop"><button id="popok" onclick="wrong.push('确定')">确定</button></div>
<div id="edui"></div>
<script>
    window.wrong = [];
    window.formulas = [];
    window.previewInputs = [];
    function submitValidate() { wrong.push('提交'); }
</script>"""


INSTALL = r"""({framed, failAt, blanks, preview, wrongLatex, missPreviewAt, rebuildAt, lateImageAt}) => {
    const editors = {};
    window.UE = {instants: editors, getEditor: key => editors[key]};

    // UEditor 的可链式 Range 操作直接落到指定 iframe 的 DOM Range 上。
    function wrap(doc, range) {
        const api = {
            select() {
                const selection = doc.getSelection();
                selection.removeAllRanges();
                selection.addRange(range);
                return api;
            },
            cloneRange() { return wrap(doc, range.cloneRange()); },
            setStartAtFirst(node) { return api.setStart(node, 0); },
            setStartAtLast(node) { return api.setStart(node, node.childNodes.length); }
        };
        for (const name of ['setStart', 'setEnd', 'setStartBefore', 'setStartAfter',
                            'setEndBefore', 'setEndAfter', 'collapse', 'selectNode',
                            'selectNodeContents', 'insertNode', 'deleteContents']) {
            api[name] = (...args) => { range[name](...args); return api; };
        }
        for (const name of ['startContainer','startOffset','endContainer','endOffset','collapsed']) {
            Object.defineProperty(api, name, {get: () => range[name]});
        }
        return api;
    }

    function openDialog(editor, id) {
        // 工具栏只保存点击时的选区。点确定时不会按测试期望猜测应插入的位置。
        const sel = editor.document.getSelection();
        const range = sel.rangeCount ? sel.getRangeAt(0).cloneRange() : null;
        const dialog = document.createElement('div');
        dialog.className = 'edui-dialog edui-default' + (framed ? ' edui-for-latex' : '');
        const title = framed ? 'edui-dialog-caption' : 'edui-dialog-title';
        dialog.innerHTML = '<div class="edui-dialog-titlebar"><div class="' + title + '">TEX</div></div>' +
          '<div class="edui-dialog-body"><div class="edui-dialog-content"></div></div>';
        document.body.append(dialog);
        const content = dialog.querySelector('.edui-dialog-content');
        let input, output, confirm, cancel;
        if (framed) {
            const frame = document.createElement('iframe');
            frame.className = 'edui-dialog-iframe';
            content.append(frame);
            const panel = frame.contentDocument.body;
            panel.innerHTML = '<textarea class="form-control twins" id="txta_input" ' +
              'placeholder="请输入您的LaTeX表达式" maxlength="16384"></textarea>' +
              '<div class="output" id="wrap_output"></div>' +
              '<div class="popBotm"><span class="cancelBtn"><var id="cancel">取消</var></span>' +
              '<span class="confirmBtn"><var id="confirm">确定</var></span></div>';
            input = panel.querySelector('#txta_input');
            output = panel.querySelector('#wrap_output');
            confirm = panel.querySelector('.confirmBtn');
            cancel = panel.querySelector('.cancelBtn');
            let timer;
            input.addEventListener('input', () => {
                clearTimeout(timer);
                output.replaceChildren();
                if (!preview || !input.value.trim()) return;
                const n = formulas.length + 1;
                previewInputs[n] = (previewInputs[n] || 0) + 1;
                if (n === missPreviewAt && previewInputs[n] === 1) return;
                // 预览是延迟渲染的。确认按钮则从弹窗出现时起就可见。
                timer = setTimeout(() => {
                    output.innerHTML = '<svg width="48" height="18" viewBox="0 0 48 18">' +
                      '<path d="M2 2l12 12M14 2L2 14" stroke="black"/></svg>';
                }, 550);
            });
        } else {
            content.innerHTML = '<textarea placeholder="请输入您的LaTex表达式"></textarea>';
            dialog.insertAdjacentHTML('beforeend', '<div class="edui-dialog-buttons"><div class="edui-button">' +
              '<button class="edui-button-body" title="确定"><span class="edui-button-label">确定</span></button>' +
              '</div><button class="cancel">取消</button></div>');
            input = content.querySelector('textarea');
            confirm = dialog.querySelector('[title="确定"]');
            cancel = dialog.querySelector('.cancel');
        }
        function insert(latex) {
            if (!range || !editor.body.contains(range.commonAncestorContainer)) return;
            const img = editor.document.createElement('img');
            if (framed) {
                img.className = 'ans-latex-moudle';
                img.setAttribute('data', escape(JSON.stringify(wrongLatex ? 'x_{stale}' : latex)));
            } else {
                img.className = 'ans-formula-moudle';
                img.dataset.latex = latex;
            }
            img.src = formulas.length === lateImageAt ? 'https://tex.invalid/formula.svg' :
                'data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///ywAAAAAAQABAAACAUwAOw==';
            range.deleteContents();
            range.insertNode(img);
            if (formulas.length === rebuildAt) {
                // 模拟 UEditor 重建已有图片。节点身份变化，原有顺序、文字和公式不变。
                for (const old of editor.body.querySelectorAll('img')) {
                    if (old !== img) old.replaceWith(old.cloneNode(true));
                }
            }
            range.setStartAfter(img);
            range.collapse(true);
            wrap(editor.document, range).select();
            editor.fireEvent('contentchange');
        }
        const close = () => {
            if (framed) dialog.style.display = 'none';
            else dialog.remove();
        };
        cancel.onclick = close;
        confirm.onclick = () => {
            const latex = input.value;
            formulas.push([id, latex]);
            close();
            // 未生成预览时点击确定也会关闭弹窗，但不会产生公式。
            if (!latex || formulas.length === failAt || (framed && !output.querySelector('svg'))) return;
            if (framed) setTimeout(() => insert(latex), 80);
            else insert(latex);
        };
    }

    const root = document.getElementById('edui');
    const group = blanks ? document.createElement('div') : root;
    if (blanks) {
        group.id = 'question7';
        group.className = 'questionLi';
        group.setAttribute('data', '7');
        root.append(group);
    }
    for (const id of (blanks ? ['Editor71', 'Editor72'] : ['1', '2'])) {
        const block = document.createElement('div');
        block.id = (blanks ? 'blank' : 'question') + id;
        block.className = blanks ? 'blank' : 'questionLi';
        block.setAttribute('data', id);
        block.innerHTML = '<textarea hidden id="answer' + id + '" name="answer' + id + '"></textarea>' +
          '<div class="edui-editor" id="edui' + id + '">' +
          '<div class="edui-toolbar"><div class="edui-for-latex edui-button">' +
          '<div class="edui-button-body" title="TEX">TEX</div></div></div>' +
          '<div class="edui-editor-iframeholder"><iframe id="ueditor_' + id + '"></iframe></div></div>';
        group.append(block);
        const container = block.querySelector('.edui-editor');
        const source = block.querySelector('textarea');
        const iframe = block.querySelector('iframe');
        const doc = iframe.contentDocument;
        const body = doc.body;
        body.contentEditable = 'true';
        body.className = 'view';
        const editor = {
            key: source.id, uid: id, isReady: true, container, iframe, body,
            document: doc, window: iframe.contentWindow, textarea: source,
            ready(cb) { cb.call(this); },
            getContent() { return body.innerHTML; },
            setContent(html, append=false) {
                body.innerHTML = (append ? body.innerHTML : '') + html;
                this.sync();
            },
            sync() { source.value = this.getContent(); },
            fireEvent(name) { if (name.toLowerCase() === 'contentchange') this.sync(); },
            focus(toEnd) {
                body.focus();
                if (toEnd) this.selection.getRange().selectNodeContents(body).collapse(false).select();
            },
            selection: {
                getRange() {
                    const sel = doc.getSelection();
                    return wrap(doc, sel.rangeCount ? sel.getRangeAt(0).cloneRange() : doc.createRange());
                }
            }
        };
        editors[source.id] = editor;
        editor.setContent('<p>原有内容' + id + '</p>');
        const tex = block.querySelector('.edui-for-latex .edui-button-body');
        tex.onmousedown = event => event.preventDefault();
        tex.onclick = () => openDialog(editor, id);
    }
}"""


SNAPSHOT = r"""id => {
    const ed = UE.getEditor('answer' + id);
    const html = ed.getContent();
    const saved = document.getElementById('answer' + id).value;
    const preview = document.createElement('div');
    preview.innerHTML = saved;
    const latex = [];
    for (const image of preview.querySelectorAll('img.ans-latex-moudle, img.ans-formula-moudle')) {
        latex.push(image.classList.contains('ans-latex-moudle')
            ? JSON.parse(unescape(image.getAttribute('data'))) : image.dataset.latex);
        image.replaceWith(document.createTextNode('⟦' + latex.length + '⟧'));
    }
    document.body.append(preview);
    const text = preview.innerText;
    preview.remove();
    return {html, saved, text, latex};
}"""


class TexEditorTest(unittest.TestCase):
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
        self.page.set_content(PAGE)
        self.submitter = Submitter(strict=True, timeout=2000)

    def tearDown(self):
        self.assertEqual([], self.page.evaluate("window.wrong"), "误点了提交或页面上的同名确认按钮")

    def install(self, framed=True, fail_at=0, blanks=False, preview=True, wrong_latex=False,
                miss_preview_at=0, rebuild_at=0, late_image_at=0):
        self.page.evaluate(INSTALL, {"framed": framed, "failAt": fail_at, "blanks": blanks,
                                     "preview": preview, "wrongLatex": wrong_latex,
                                     "missPreviewAt": miss_preview_at, "rebuildAt": rebuild_at,
                                     "lateImageAt": late_image_at})

    def fill(self, answers):
        questions = [Question(qid, "简答题", "4", "离线题目") for qid in answers]
        return self.submitter.fill(self.page, questions, answers)

    def check_editor(self, qid, expected, latex):
        row = self.page.evaluate(SNAPSHOT, qid)
        self.assertEqual(row["html"], row["saved"], "编辑器与实际序列化字段不一致")
        self.assertEqual(latex, row["latex"])
        # 浏览器 innerText 对两个相邻段落返回两个换行，BR 返回一个。
        text = re.sub(r"\n(?:[ \t]*\n)*", "\n", row["text"].strip().replace("\xa0", " "))
        self.assertEqual(expected, text, "题中文字、公式顺序或换行不符，可能残留公式源码")
        self.assertEqual([[qid, item] for item in latex],
                         [entry for entry in self.page.evaluate("window.formulas") if entry[0] == qid])

    def test_four_formulas_in_second_question(self):
        self.install()
        original = self.page.evaluate(SNAPSHOT, "1")
        source = r"""哈斯图（覆盖关系）：
(a) \(1\prec2,\ 1\prec3,\ 4\prec2,\ 4\prec3\);
(b) \(1\prec4,\ 1\prec3,\ 2\prec3,\ 2\prec4\);
(c) \(1\prec2\prec3\prec4\);
(d) \(1\prec3\prec4,\ 2\prec4\)。

全序关系为：(c)；良序关系为：(c)。"""
        self.assertEqual(1, self.fill({"2": source}))
        expected = ("哈斯图（覆盖关系）：\n(a) ⟦1⟧;\n(b) ⟦2⟧;\n(c) ⟦3⟧;\n(d) ⟦4⟧。\n"
                    "全序关系为：(c)；良序关系为：(c)。")
        self.check_editor("2", expected, [
            r"1\prec2,\ 1\prec3,\ 4\prec2,\ 4\prec3",
            r"1\prec4,\ 1\prec3,\ 2\prec3,\ 2\prec4",
            r"1\prec2\prec3\prec4",
            r"1\prec3\prec4,\ 2\prec4",
        ])
        self.assertEqual(original, self.page.evaluate(SNAPSHOT, "1"))

    def test_two_editors_with_adjacent_and_boundary_formulas(self):
        self.install()
        answers = {"2": r"\(a^2\)\(b^2\)的和为 \(c^2\)",
                   "1": r"另一题：$\frac{1}{2}$" "\n" r"结果：$\sqrt{2}$。"}
        self.assertEqual(2, self.fill(answers))
        self.check_editor("2", "⟦1⟧⟦2⟧的和为 ⟦3⟧", ["a^2", "b^2", "c^2"])
        self.check_editor("1", "另一题：⟦1⟧\n结果：⟦2⟧。", [r"\frac{1}{2}", r"\sqrt{2}"])

    def test_dialog_input_in_top_document(self):
        self.install(framed=False)
        self.assertEqual(1, self.fill({"2": r"取值范围为 $0 < x < 1$，保留 <b>文字</b>。"}))
        self.check_editor("2", "取值范围为 ⟦1⟧，保留 <b>文字</b>。", ["0 < x < 1"])

    def test_seventh_preview_retries_input_without_repeating_confirm(self):
        self.install(miss_preview_at=7)
        latex = [r"c=\lambda\nu", r"E=h\nu", r"E=\frac{hc}{\lambda}", r"n=2", r"m=3",
                 r"1000\ \text{Å}", r"2000\ \text{Å}", r"\lambda_2=2\lambda_1"]
        source = "，".join(rf"\({formula}\)" for formula in latex) + "。"
        self.assertEqual(1, self.fill({"2": source}))
        self.assertGreaterEqual(self.page.evaluate("previewInputs[7]"), 2)
        self.check_editor("2", "⟦1⟧，⟦2⟧，⟦3⟧，⟦4⟧，⟦5⟧，⟦6⟧，⟦7⟧，⟦8⟧。", latex)

    def test_editor_recreates_earlier_images_when_inserting_next_formula(self):
        self.install(rebuild_at=3)
        self.assertEqual(1, self.fill({"2": r"甲 \(a\)，乙 \(b\)，再用 \(a\)。"}))
        self.check_editor("2", "甲 ⟦1⟧，乙 ⟦2⟧，再用 ⟦3⟧。", ["a", "b", "a"])

    def test_changed_earlier_formula_is_not_a_harmless_rebuild(self):
        self.install(rebuild_at=2)
        self.page.evaluate("""() => {
            const ed = UE.getEditor('answer2');
            ed.fireEvent = () => {
                if (formulas.length === 2)
                    ed.body.querySelector('img').setAttribute('data', escape(JSON.stringify('changed')));
                ed.sync();
            };
        }""")
        before = self.page.evaluate(SNAPSHOT, "2")
        with self.assertRaises(FillError):
            self.fill({"2": r"甲 \(a\)，乙 \(b\)。"})
        self.assertEqual(before, self.page.evaluate(SNAPSHOT, "2"))
        self.assertEqual([["2", "a"], ["2", "b"]], self.page.evaluate("window.formulas"))

    def test_image_becomes_available_after_dialog_closes(self):
        requests = []

        def serve_image(route):
            requests.append(route.request.url)
            if len(requests) == 1:
                return route.fulfill(status=404)
            route.fulfill(content_type="image/svg+xml",
                          body='<svg xmlns="http://www.w3.org/2000/svg" width="48" height="18"/>')

        self.page.route("https://tex.invalid/formula.svg", serve_image)
        self.install(late_image_at=1)
        self.assertEqual(1, self.fill({"2": r"结果 \(a=b\)"}))
        self.assertGreaterEqual(len(requests), 2)
        self.check_editor("2", "结果 ⟦1⟧", ["a=b"])

    def test_second_render_failure_restores_previous_draft(self):
        self.install(fail_at=2)
        before = self.page.evaluate(SNAPSHOT, "2")
        with self.assertRaisesRegex(FillError, r"第\s*2\s*个公式.*图片"):
            self.fill({"2": r"第一式 \(x=1\)，第二式 \(y=2\)。"})
        self.assertEqual([["2", "x=1"], ["2", "y=2"]], self.page.evaluate("window.formulas"))
        self.assertEqual(before, self.page.evaluate(SNAPSHOT, "2"))

    def test_no_svg_preview_never_confirms(self):
        self.install(preview=False)
        before = self.page.evaluate(SNAPSHOT, "2")
        with self.assertRaisesRegex(FillError, r"第\s*1\s*个公式.*预览"):
            self.fill({"2": r"结果 \(x=1\)"})
        self.assertEqual([], self.page.evaluate("window.formulas"))
        self.assertEqual(before, self.page.evaluate(SNAPSHOT, "2"))

    def test_upload_alert_is_reported_without_a_second_confirmation(self):
        self.install(fail_at=1)
        before = self.page.evaluate(SNAPSHOT, "2")
        self.page.evaluate("""() => {
            document.querySelector('#question2 .edui-button-body').addEventListener('click', () => {
                const doc = document.querySelector('.edui-dialog iframe').contentDocument;
                doc.querySelector('.confirmBtn').addEventListener('click',
                    () => setTimeout(() => alert('公式生成失败！'), 50));
            });
        }""")
        with self.assertRaisesRegex(FillError, "第 1 个公式.*生成或上传失败"):
            self.fill({"2": r"结果 \(x=1\)"})
        self.assertEqual([["2", "x=1"]], self.page.evaluate("window.formulas"))
        self.assertEqual(before, self.page.evaluate(SNAPSHOT, "2"))

    def test_dialog_prefilled_before_preview_never_overwrites_existing_formula(self):
        self.install()
        self.page.evaluate("""() => {
            document.querySelector('#question2 .edui-button-body').addEventListener('click', () => {
                const doc = document.querySelector('.edui-dialog iframe').contentDocument;
                doc.querySelector('textarea').value = 'old';
            });
        }""")
        with self.assertRaisesRegex(FillError, "已有公式"):
            self.fill({"2": r"结果 \(x=1\)"})
        self.assertEqual([], self.page.evaluate("window.formulas"))
        field = self.page.frame_locator(".edui-dialog iframe").locator("textarea")
        self.assertEqual("old", field.input_value())

    def test_image_with_wrong_latex_restores_draft(self):
        self.install(wrong_latex=True)
        before = self.page.evaluate(SNAPSHOT, "2")
        with self.assertRaises(FillError):
            self.fill({"2": r"结果 \(x_{new}\)"})
        self.assertEqual([["2", "x_{new}"]], self.page.evaluate("window.formulas"))
        self.assertEqual(before, self.page.evaluate(SNAPSHOT, "2"))

    def test_autosave_during_dialog_does_not_confirm_final_answer(self):
        self.install()
        self.page.evaluate("""() => {
            const status = document.createElement('div');
            status.id = 'saveStatus';
            status.textContent = '自动保存已开启';
            document.body.append(status);
            const ed = UE.getEditor('answer2');
            const fire = ed.fireEvent.bind(ed);
            ed.fireEvent = name => { fire(name); status.textContent = '已自动保存 09:10'; };
        }""")
        guard = DraftGuard(self.page, timeout_ms=350)
        self.assertEqual(guard.detect(), "auto")
        guard.arm()
        count = self.submitter.fill(self.page, [Question("2", "简答题", "4")],
                                    {"2": r"前文 \(a=b\) 后文"}, before_write=guard.before_write)
        self.assertEqual(count, 1)
        self.assertEqual(guard.finish(), "unconfirmed")
        self.check_editor("2", "前文 ⟦1⟧ 后文", ["a=b"])

    def test_previous_formula_is_not_reused(self):
        self.install()
        self.fill({"2": r"原稿 \(\sqrt{2}\)"})
        self.fill({"2": r"新答案 \(1\prec2\)"})
        result = self.page.evaluate(SNAPSHOT, "2")
        self.assertEqual(result["latex"], [r"1\prec2"])
        self.assertEqual(result["text"], "新答案 ⟦1⟧")

    def test_two_rich_text_blanks_only_split_outside_math(self):
        self.install(blanks=True)
        question = Question("7", "填空题", "2", "请填两个空")
        first = "f(x,y)=|x|+\n|y|"
        second = r"P(A|B)=\frac{P(A,B)}{P(B)}"
        source = "甲：\\[" + first + "\\]|乙：\\(" + second + "\\)"
        self.assertEqual(1, self.submitter.fill(self.page, [question], {"7": source}))
        self.check_editor("Editor71", "甲：⟦1⟧", [first])
        self.check_editor("Editor72", "乙：⟦1⟧", [second])

    def check_no_formula_fallback(self):
        # 即使随后恢复原文，也禁止暂时写入公式源码，以免触发页面自动保存。
        self.page.evaluate("""() => {
            window.writes = [];
            const field = document.getElementById('answer2');
            const prop = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value');
            Object.defineProperty(field, 'value', {
                get() { return prop.get.call(this); },
                set(v) { writes.push(v); prop.set.call(this, v); }
            });
        }""")
        before = self.page.locator("#answer2").input_value()
        with self.assertRaises(FillError):
            self.fill({"2": r"结果为 \(\frac{1}{2}\)。"})
        self.assertEqual(before, self.page.locator("#answer2").input_value())
        self.assertFalse(any(r"\frac" in v for v in self.page.evaluate("window.writes")))
        self.assertEqual([], self.page.evaluate("window.formulas"))
        self.assertEqual(1, self.fill({"2": "普通文字"}))

    def test_missing_tex_button_never_uses_a_different_toolbar(self):
        self.install()
        original = self.page.evaluate(SNAPSHOT, "1")
        self.page.locator("#question2 .edui-for-latex").evaluate("el => el.remove()")
        self.check_no_formula_fallback()
        self.assertEqual(original, self.page.evaluate(SNAPSHOT, "1"))
        self.check_editor("2", "普通文字", [])

    def test_missing_ueditor_preserves_draft_but_still_accepts_plain_text(self):
        self.page.evaluate("""() => {
            document.getElementById('edui').innerHTML =
               '<div class="questionLi" id="question2" data="2">' +
               '<textarea id="answer2">原有草稿</textarea></div>';
        }""")
        self.check_no_formula_fallback()
        self.assertEqual("普通文字", self.page.locator("#answer2").input_value())

    def test_an_open_tex_dialog_is_not_replaced_or_confirmed(self):
        self.install()
        original = self.page.evaluate(SNAPSHOT, "2")
        self.page.locator("#question1 .edui-for-latex .edui-button-body").click()
        self.page.evaluate("window.userDialog = document.querySelector('.edui-dialog')")
        field = self.page.frame_locator(".edui-dialog iframe").locator("textarea")
        field.fill("x_{old}")
        with self.assertRaises(FillError):
            self.fill({"2": r"新公式 \(x_{new}\)"})
        self.assertTrue(self.page.evaluate("window.userDialog.isConnected"))
        self.assertTrue(self.page.locator(".edui-dialog").is_visible())
        self.assertEqual(1, self.page.locator(".edui-dialog").count())
        self.assertEqual("x_{old}", field.input_value())
        self.assertEqual([], self.page.evaluate("window.formulas"))
        self.assertEqual(original, self.page.evaluate(SNAPSHOT, "2"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
