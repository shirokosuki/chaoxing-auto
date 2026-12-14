"""通过当前题的 UEditor 工具栏逐个插入原生 TeX 公式。"""
import re
import time
from contextlib import suppress

from playwright.sync_api import Error as PlaywrightError


class TexEditorError(RuntimeError):
    """无法确认原生公式已写入当前编辑器。"""


# 将编辑器、原始草稿与原生公式保留在页面中。模型输出仅作输入值或文本节点。
_EDITOR = r"""(block, id) => {
    const source = document.getElementById(id);
    if (!source || !block.contains(source) || source.disabled || source.readOnly) return null;
    const ed = window.UE?.getEditor?.(id);
    const body = ed?.body || ed?.document?.body;
    if (!body || ed.isReady === false || !ed.getContent || !ed.setContent) return null;
    const frame = body.ownerDocument.defaultView.frameElement;
    const root = frame?.closest('.edui-editor') || ed.container;
    if (!root || !block.contains(root) || (frame && !root.contains(frame))) return null;
    const buttons = root.querySelectorAll('.edui-for-latex .edui-button-body, .edui-button-body[title="TEX" i]');
    if (buttons.length !== 1) return null;

    const original = ed.getContent();
    const nodes = root => Array.from(root.querySelectorAll(
        'img.ans-latex-moudle,img.ans-formula-moudle,img[data-latex],img[data-tex]'));
    // 原生 TEX 图片将公式以 escape(JSON 字符串) 保存在 data 属性中。
    function matches(image, latex) {
        let value = image.dataset.latex ?? image.dataset.tex;
        if (image.hasAttribute('data')) {
            try {
                const decoded = JSON.parse(unescape(image.getAttribute('data')));
                value = typeof decoded === 'string' ? decoded : decoded.formula;
            } catch { return false; }
        }
        return value === latex;
    }
    const formulas = [];
    let previous;
    return {
        button: buttons[0],
        prepare() {
            // 先保留旧稿，弹窗成功插入后再取出插件实际生成的节点，避免在正文中放占位符。
            previous = new Set(nodes(body));
            ed.focus(true);
            const last = body.lastElementChild;
            const end = last?.matches('p') ? last : body;
            const range = ed.selection.getRange();
            if (end.lastChild?.nodeName === 'BR') range.setStartBefore(end.lastChild).collapse(true);
            else range.selectNodeContents(end).collapse(false);
            range.select();
        },
        capture(latex) {
            const current = nodes(body);
            if (current.length !== previous.size + 1) return false;
            const added = current.filter(el => !previous.has(el));
            if (added.length !== 1) return false;
            const image = added[0];
            if (!image.complete || !image.naturalWidth) return false;
            if (!matches(image, latex)) return 'mismatch';
            formulas.push(image.cloneNode(true));
            return true;
        },
        finish(parts) {
            const output = document.createElement('div');
            let p = output.appendChild(document.createElement('p')), i = 0;
            for (const [kind, value] of parts) {
                if (kind === 'math') {
                    p.append(formulas[i++]);
                    continue;
                }
                value.split(/\r\n?|\n/).forEach((line, lineNo) => {
                    if (lineNo) {
                        if (!p.hasChildNodes()) p.textContent = '\u00a0';
                        p = output.appendChild(document.createElement('p'));
                    }
                    if (line) p.append(line);
                });
            }
            ed.setContent(output.innerHTML);
            ed.sync?.();
            // 确认 UEditor 的输出过滤器和实际表单都保留了公式。
            const expected = parts.filter(([k]) => k === 'math').map(([, v]) => v.replace(/\r\n?/g, '\n'));
            const verify = root => {
                const images = nodes(root);
                return images.length === expected.length && images.every((img, j) => matches(img, expected[j]));
            };
            const serialized = html => {
                const temp = document.createElement('template');
                temp.innerHTML = html;
                return verify(temp.content);
            };
            return verify(body) && serialized(ed.getContent()) && (!ed.sync || serialized(source.value));
        },
        restore() {
            if (ed.getContent() !== original) ed.setContent(original);
            ed.sync?.();
        }
    };
}"""

_TITLE = re.compile(r"^\s*(?:La)?TeX\s*$", re.I)
_CONFIRM = re.compile(r"^\s*确\s*定\s*$")
_INPUT = 'textarea#txta_input:visible, textarea[placeholder*="latex" i]:visible'
_SAFE_BUTTON = r"""el => {
    const b = el.closest('button,input,a,[role=button]') || el.closest('.edui-button-body,.confirmBtn') || el;
    return !(b.form && b.type === 'submit') && !b.closest('#workpop,#popok,.completeBtn') &&
        !/submit|提交|交卷/i.test([b.innerText, b.title, b.getAttribute('href'), b.getAttribute('onclick')].join(' '));
}"""


def _dialog_input(page, dialog, timeout):
    """UEditor 的弹窗外壳在主文档中，输入区也可能在它自己的 iframe 中。"""
    deadline = time.monotonic() + timeout / 1000
    while time.monotonic() < deadline:
        scopes = [dialog]
        for handle in dialog.locator("iframe:visible").element_handles():
            frame = handle.content_frame()
            handle.dispose()
            if frame:
                scopes.append(frame)
        for scope in scopes:
            fields = scope.locator(_INPUT)
            if fields.count() == 1:
                return fields, scope
        page.wait_for_timeout(80)
    raise TexEditorError("未找到 TEX 弹窗的 LaTeX 输入框")


def _insert(page, editor, formula, timeout):
    dialogs = page.locator(".edui-dialog:visible, [role=dialog]:visible, .layui-layer:visible")
    dialog = dialogs.filter(has=page.get_by_text(_TITLE))
    if dialog.count():
        raise TexEditorError("已有 TEX 弹窗打开")
    editor.evaluate("s => s.prepare()")
    button = editor.get_property("button").as_element()
    if not button or not button.evaluate(_SAFE_BUTTON):
        raise TexEditorError("未找到安全的 TEX 工具栏按钮")
    try:
        button.click(timeout=timeout)
    finally:
        button.dispose()
    dialog.wait_for(state="visible", timeout=timeout)
    field, panel = _dialog_input(page, dialog, timeout)
    if panel is not dialog:
        panel.wait_for_load_state("load", timeout=timeout)
    formula = formula.replace("\r\n", "\n").replace("\r", "\n")
    preview = panel.locator("#wrap_output")
    if preview.count() and preview.locator("svg").count():
        # 工具栏应打开空白输入框。已有预览可能表示选中了旧公式。
        raise TexEditorError("TEX 弹窗已有公式预览，已停止以免覆盖")
    field.fill(formula, timeout=timeout)
    # 部分公式工具在 keyup 时刷新预览。使用无文本的按键，不触发回车确认。
    field.press("End", timeout=timeout)
    if field.input_value(timeout=timeout) != formula:
        raise TexEditorError("TEX 弹窗中的公式与待输入内容不一致")
    # 学习通点击确定时即关闭窗口，没有预览 SVG 时不会生成公式图片。
    if preview.count():
        preview.locator("svg").first.wait_for(state="visible", timeout=timeout)
        if preview.locator('.MathJax_Error, mjx-merror, [data-mml-node="merror"], [data-mjx-error]').count():
            raise TexEditorError("TEX 预览提示公式有误")
    confirm = panel.locator(".popBotm .confirmBtn:visible").filter(has_text=_CONFIRM)
    if not confirm.count():
        confirm = dialog.get_by_text(_CONFIRM)
        if not confirm.count() and panel is not dialog:
            confirm = panel.get_by_text(_CONFIRM)
    if confirm.count() != 1 or not confirm.evaluate(_SAFE_BUTTON, timeout=timeout):
        raise TexEditorError("缺少唯一可用的 TEX 确定按钮")
    confirm.click(timeout=timeout)
    dialog.wait_for(state="hidden", timeout=timeout)
    # 弹窗关闭后，图片生成与插入仍在异步进行。
    result = page.wait_for_function("([s, latex]) => s.capture(latex)", arg=[editor, formula], timeout=timeout)
    matched = result.json_value()
    result.dispose()
    if matched is not True:
        raise TexEditorError("插入的图片与本次公式不一致")


def fill_tex(page, block, editor_id, parts, timeout_ms, before_write=None):
    """任一步骤无法验证就停止。绝不回退为把公式源码粘到作答框。"""
    timeout = min(timeout_ms, 10000)
    editor = None
    index = 0
    try:
        editor = block.evaluate_handle(_EDITOR, editor_id)
        if not editor.evaluate("s => !!s"):
            raise TexEditorError("未找到本题可用的 TEX 工具栏或富文本编辑器")
        for kind, value in parts:
            if kind == "math":
                index += 1
                _insert(page, editor, value, timeout)
        if before_write:
            before_write()
        if not editor.evaluate("(s, parts) => s.finish(parts)", parts):
            raise TexEditorError("核对编辑器内容时发现公式丢失")
    except (PlaywrightError, TexEditorError) as exc:
        if editor:
            with suppress(PlaywrightError):
                editor.evaluate("s => s?.restore()")
        if isinstance(exc, TexEditorError):
            raise
        stage = f"第 {index} 个公式的输入或渲染未能确认" if index else "无法连接本题的 TEX 编辑器"
        raise TexEditorError(stage) from exc
    finally:
        if editor:
            with suppress(PlaywrightError):
                editor.dispose()
