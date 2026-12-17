"""通过当前题的 UEditor 工具栏逐个插入原生 TeX 公式。"""
import re
import time
from contextlib import contextmanager, suppress

from playwright.sync_api import Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError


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
    // UEditor 可能在插入时重建整个段落。比较原有图片的来源和公式数据，
    // 不依赖 DOM 对象的引用，也不能把旧稿中碰巧相同的公式当成这次的结果。
    const signature = img => JSON.stringify(['src','data','data-latex','data-tex'].map(k => img.getAttribute(k)));
    const formulas = [];
    let previous, retryAt;
    return {
        button: buttons[0],
        prepare() {
            // 先保留旧稿，弹窗成功插入后再取出插件实际生成的节点，避免在正文中放占位符。
            previous = nodes(body).map(signature);
            retryAt = null;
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
            if (current.length < previous.length + 1) return 'pending';
            if (current.length !== previous.length + 1 ||
                previous.some((key, i) => signature(current[i]) !== key)) return 'changed';
            const image = current[previous.length];
            if (!matches(image, latex)) return 'mismatch';
            if (!image.getAttribute('src') || !image.complete) return 'loading';
            if (!image.naturalWidth || !image.naturalHeight) {
                // 上传刚完成时图片地址可能暂时不可用。只重新加载同一张图片一次。
                if (retryAt === null) retryAt = performance.now() + 350;
                if (performance.now() >= retryAt && /^https?:/i.test(image.src)) {
                    retryAt = Infinity;
                    image.setAttribute('src', image.getAttribute('src'));
                }
                return 'broken';
            }
            formulas.push(image.cloneNode(true));
            return 'ok';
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
            return ed.getContent() === original;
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


@contextmanager
def _stage(name):
    """只报告出错环节，不把含公式、网页内容和地址的 Playwright 调用记录写入日志。"""
    try:
        yield
    except PlaywrightTimeoutError as exc:
        raise TexEditorError(f"{name}超时") from exc
    except PlaywrightError as exc:
        raise TexEditorError(f"{name}失败") from exc


def _open_dialog(page, editor, timeout):
    dialogs = page.locator(".edui-dialog:visible, [role=dialog]:visible, .layui-layer:visible")
    dialog = dialogs.filter(has=page.get_by_text(_TITLE))
    if dialog.count():
        raise TexEditorError("已有 TEX 弹窗打开")
    editor.evaluate("s => s.prepare()")
    button = editor.get_property("button").as_element()
    if not button:
        raise TexEditorError("未找到 TEX 工具栏按钮")
    try:
        if not button.evaluate(_SAFE_BUTTON):
            raise TexEditorError("未找到安全的 TEX 工具栏按钮")
        button.click(timeout=timeout)
    finally:
        button.dispose()
    dialog.wait_for(state="visible", timeout=timeout)
    field, panel = _dialog_input(page, dialog, timeout)
    if panel is not dialog:
        panel.wait_for_load_state("load", timeout=timeout)
    return dialog, panel, field


def _fill_input(field, panel, formula, timeout):
    preview = panel.locator("#wrap_output")
    # 编辑旧公式时 initLatex 会先回显源码，预览可能还没出现。
    if field.input_value(timeout=timeout).strip() or preview.locator("svg").count():
        raise TexEditorError("TEX 弹窗已有公式，已停止以免覆盖")
    field.fill(formula, timeout=timeout)
    field.press("End", timeout=timeout)
    if field.input_value(timeout=timeout) != formula:
        raise TexEditorError("TEX 弹窗中的公式与待输入内容不一致")
    return preview


def _preview(field, preview, formula, timeout):
    if not preview.count():
        return  # 旧版无独立预览区，仍需核对插入的图片。
    svg = preview.locator("svg").first
    errors = preview.locator('.MathJax_Error, mjx-merror, [data-mml-node="merror"], [data-mjx-error]')
    # iframe 刚打开时预览脚本可能尚未监听输入。仅在确认前重发一次同值事件。
    first_wait = max(1, min(3000, timeout // 2))
    try:
        svg.wait_for(state="visible", timeout=first_wait)
    except PlaywrightTimeoutError:
        if errors.count():
            raise TexEditorError("TEX 预览提示公式有误")
        if field.input_value(timeout=timeout) != formula:
            raise TexEditorError("等待预览时公式内容已变化")
        if not svg.count():
            field.dispatch_event("input", timeout=timeout)
            field.press("End", timeout=timeout)
        svg.wait_for(state="visible", timeout=max(1, timeout - first_wait))
    if errors.count():
        raise TexEditorError("TEX 预览提示公式有误")
    if field.input_value(timeout=timeout) != formula:
        raise TexEditorError("等待预览时公式内容已变化")


def _confirm(dialog, panel, timeout):
    confirm = panel.locator(".popBotm .confirmBtn:visible").filter(has_text=_CONFIRM)
    if not confirm.count():
        confirm = dialog.get_by_text(_CONFIRM)
        if not confirm.count() and panel is not dialog:
            confirm = panel.get_by_text(_CONFIRM)
    if confirm.count() != 1 or not confirm.evaluate(_SAFE_BUTTON, timeout=timeout):
        raise TexEditorError("缺少唯一可用的 TEX 确定按钮")
    confirm.click(timeout=timeout)
    dialog.wait_for(state="hidden", timeout=timeout)


def _insert(page, editor, formula, timeout):
    formula = formula.replace("\r\n", "\n").replace("\r", "\n")
    with _stage("打开 TEX 弹窗"):
        dialog, panel, field = _open_dialog(page, editor, timeout)
    with _stage("填写 TEX 输入框"):
        preview = _fill_input(field, panel, formula, timeout)
    with _stage("等待 TEX 预览"):
        _preview(field, preview, formula, timeout)

    # 确定后弹窗立即隐藏，PNG 转换和上传成功后才会异步插入图片。
    # 再开一次会重建 iframe 并干扰上一次上传。只回读当前编辑器，不重发确认。
    failed = False

    def on_dialog(alert):
        nonlocal failed
        if alert.type == "alert" and alert.message.strip().rstrip("!！") == "公式生成失败":
            failed = True
        with suppress(PlaywrightError):
            alert.dismiss()

    page.on("dialog", on_dialog)
    try:
        with _stage("确认 TEX 弹窗"):
            _confirm(dialog, panel, timeout)
        with _stage("回读公式图片"):
            deadline = time.monotonic() + timeout / 1000
            while True:
                state = editor.evaluate("(s, value) => s.capture(value)", formula)
                if failed:
                    raise TexEditorError("页面提示公式图片生成或上传失败")
                if state == "ok":
                    return
                if state == "mismatch":
                    raise TexEditorError("插入的图片与本次公式不一致")
                if state == "changed":
                    raise TexEditorError("插入时原有公式图片发生变化或新增了多张图片")
                if time.monotonic() >= deadline:
                    reason = {"pending": "等待公式图片插入超时", "loading": "公式图片加载超时",
                              "broken": "公式图片已插入但加载失败"}
                    raise TexEditorError(reason[state])
                page.wait_for_timeout(100)
    finally:
        page.remove_listener("dialog", on_dialog)


def fill_tex(page, block, editor_id, parts, timeout_ms, before_write=None):
    """任一步骤无法验证就停止。绝不回退为把公式源码粘到作答框。"""
    timeout = max(1, timeout_ms)
    editor = None
    index = 0
    try:
        editor = block.evaluate_handle(_EDITOR, editor_id)
        if not editor.evaluate("s => !!s"):
            raise TexEditorError("未找到本题可用的 TEX 工具栏或富文本编辑器")
        for kind, value in parts:
            if kind == "math":
                index += 1
                try:
                    _insert(page, editor, value, timeout)
                except TexEditorError as exc:
                    raise TexEditorError(f"第 {index} 个公式，{exc}") from exc
        if before_write:
            before_write()
        if not editor.evaluate("(s, parts) => s.finish(parts)", parts):
            raise TexEditorError("核对编辑器内容时发现公式丢失")
    except (PlaywrightError, TexEditorError) as exc:
        error = str(exc) if isinstance(exc, TexEditorError) else (
            "核对最终答案失败" if index else "无法连接本题的 TEX 编辑器")
        if editor and index:
            restored = False
            with suppress(PlaywrightError):
                restored = editor.evaluate("s => s.restore()")
            if not restored:
                error += "，未能确认原草稿已恢复"
        raise TexEditorError(error) from exc
    finally:
        if editor:
            with suppress(PlaywrightError):
                editor.dispose()
