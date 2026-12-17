# -*- coding: utf-8 -*-
"""答案回填 + 保存 + 提交（Phase 2.7）。

职责：把 Answerer / AnswerReviewer 生成的答案写回学习通作业页，并触发「暂时保存」
或「提交」。只依赖 Playwright 的 Page 与题目结构，不依赖网络库。

题型判定（学习通 answertype 常见码）：
- 单选 0 / 多选 1；判断题通常是 radio（type_code 3 或 type_name 含「判断」）
- 填空 2（文本框按顺序填）
- 简答/主观 4（UEditor 富文本）

回填策略：
- 选择/判断：按题内选项顺序点击差异项，核对选中状态和页面保存值。
- 填空：按 | ｜ ; ； , ， 、 与换行 切分答案，依次 fill 文本框。
- 主观题：公式通过本题 UEditor 的 TEX 弹窗插入。仅纯文本可回退到 textarea。

提交：点击 a[onclick*='submitValidate']（提交）触发页面自带校验/加密后 POST；
可能弹 #workpop 确认框，可选自动点 #popok。
"""
import re
from time import monotonic
from typing import Dict, List

from playwright.sync_api import Error as PlaywrightError, Page

from src.core.assignment_dom import choice_target, read_block, selected_indices, type_code
from src.core.choice_answers import parse_choice, truth_value
from src.core.fetcher import Question
from src.core.drafts import DraftGuard
from src.core.latex import split_latex
from src.core.tex_editor import TexEditorError, fill_tex


class FillError(RuntimeError):
    """回填/保存/提交时找不到关键元素（页面结构可能已变化）。"""


class Submitter:
    LETTERS = "ABCDEFGHIJ"
    _NON_TEXT_INPUT = {"radio", "checkbox", "hidden", "submit", "button", "reset", "file", "image"}

    def __init__(self, timeout: int = 30000, strict: bool = False):
        self.timeout = timeout
        self.strict = strict

    # ---------- 题型判定 ----------
    @staticmethod
    def is_choice(q: Question) -> bool:
        return type_code(q.type_name, q.type_code) in ("0", "1") or "选择" in (q.type_name or "")

    @staticmethod
    def is_judge(q: Question) -> bool:
        return type_code(q.type_name, q.type_code) == "3"

    @staticmethod
    def is_blank(q: Question) -> bool:
        return ("填空" in (q.type_name or "")) or (q.type_code == "2")

    # ---------- 回填入口 ----------
    def fill(self, page: Page, questions: List[Question], answers: Dict[str, str], *, before_write=None) -> int:
        """回填答案。answers: {qid: answer_text}。返回成功回填的题数。"""
        # 先校验整份作业的客观题答案，避免因后面的答案格式错误而留下半份草稿。
        jobs = []
        for q in questions:
            ans = (answers.get(q.id) or "").strip()
            if not ans:
                continue
            indices = None
            if q.options and (self.is_choice(q) or self.is_judge(q)):
                try:
                    indices = parse_choice(ans, q.options, type_code(q.type_name, q.type_code) or "0")
                except ValueError as error:
                    if self.strict:
                        raise FillError(f"题 {q.id}（{q.type_name}）答案无效：{error}") from error
                    continue
            jobs.append((q, ans, indices))
        return sum(self._fill_question(page, q, ans, before_write, indices) for q, ans, indices in jobs)

    def _fill_question(self, page: Page, q: Question, ans: str, before_write, indices=None) -> bool:
        blk = page.query_selector(
            f"div.questionLi:visible:is([id='question{q.id}'],[id='question_{q.id}'],"
            f"[data='{q.id}'],[data-question-id='{q.id}'])")
        if not blk:
            blk = page.query_selector(
                f"div.questionLi:visible:has(input:is([id='answertype{q.id}'],[name='answertype{q.id}']))")
        if not blk:
            if self.strict:
                raise FillError(
                    f"找不到题目元素 question{q.id}（data={q.id}），页面结构可能已变化")
            return False
        if self.is_choice(q) or self.is_judge(q):
            try:
                self._fill_choice(page, blk, q, ans, indices, before_write)
                return True
            except (ValueError, PlaywrightError) as error:
                if self.strict:
                    reason = str(error) if isinstance(error, ValueError) else "无法点击或读取选项"
                    raise FillError(f"题 {q.id}（{q.type_name}）回填失败：{reason}") from error
                return False
        if before_write:
            before_write()
        try:
            if self.is_blank(q):
                ok = self._fill_blank(page, blk, q.id, ans, before_write)
            else:
                ok = self._fill_editor(page, blk, f"answer{q.id}", split_latex(ans), before_write)
        except TexEditorError as error:
            if self.strict:
                raise FillError(
                    f"题 {q.id} 的 TeX 公式回填失败，{error}。"
                    "请核对网页草稿，原答案可在「本地答案」查看。未点击提交。") from error
            return False
        if not ok and self.strict:
            raise FillError(f"题 {q.id}（{q.type_name or q.type_code}）回填失败：未找到可填写元素")
        return ok

    # ---------- 单选/多选/判断 ----------
    @staticmethod
    def _parse_indices(ans: str) -> set:
        """兼容旧调用。真实回填使用当前题型和实际选项。"""
        try:
            if truth_value(ans or "") is not None:
                return parse_choice(ans, ["对", "错"], "3")
            return parse_choice(ans, [""] * len(Submitter.LETTERS), "1")
        except ValueError:
            return set()

    def _fill_choice(self, page, blk, q, ans, indices, before_write):
        row = read_block(blk)
        code = type_code(q.type_name, q.type_code) or row["code"]
        if row["id"] != q.id or row["code"] != code:
            raise ValueError("页面题号或题型已变化")
        if len(row["options"]) < 2:
            raise ValueError("未找到完整的选项行")
        # 保留旧接口对无标签原生输入框的支持，正文由外部调用方提供。
        bare = row["bareInputs"] and not any(row["options"])
        if not bare and q.stem and q.stem != row["stem"]:
            raise ValueError("题干已变化")
        if q.options and (len(q.options) != len(row["options"]) or (not bare and q.options != row["options"])):
            raise ValueError("选项内容或顺序已变化")
        if indices is None:
            indices = parse_choice(ans, row["options"], code)
        current = selected_indices(row)
        # 学习通的单选重复点击会取消。多选先清掉多余项，再补缺项。
        changes = sorted(current - indices) if code == "1" else []
        changes.extend(sorted(indices - current))
        if not changes and current != indices:
            raise ValueError("单选题存在多个已选项")
        for i in changes:
            target = choice_target(blk, i)
            if target is None:
                raise ValueError("选项已禁用或不可用")
            try:
                if before_write:
                    before_write()
                target.click(timeout=min(self.timeout, 3000))
            finally:
                target.dispose()
            expected = current ^ {i} if code == "1" else {i}
            deadline = monotonic() + min(self.timeout, 1000) / 1000
            while True:
                updated = read_block(blk)
                if any(updated[k] != row[k] for k in ("id", "code", "stem", "options", "keys")):
                    raise ValueError("点击期间题目或选项已变化")
                try:
                    current = selected_indices(updated)
                    if current == expected:
                        break
                except ValueError:
                    if monotonic() >= deadline:
                        raise
                if monotonic() >= deadline:
                    raise ValueError("点击后选中结果与预期不一致")
                page.wait_for_timeout(50)

    # ---------- 填空 ----------
    def _fill_blank(self, page, blk, qid, ans: str, before_write) -> bool:
        # 学习通的富文本填空按 1 起算。只在正文上切分，保护公式中的逗号、竖线和换行。
        parts = split_latex(ans)
        ids = blk.evaluate("""(block, prefix) => Array.from(block.querySelectorAll('textarea[id]'))
            .map(el => el.id).filter(id => id.startsWith(prefix) && /^\\d+$/.test(id.slice(prefix.length)))
        """, f"answerEditor{qid}")
        if ids:
            fields = [parts]
            if len(ids) > 1:
                fields = [[]]
                for kind, value in parts:
                    if kind == "math":
                        fields[-1].append((kind, value))
                        continue
                    for i, chunk in enumerate(re.split(r"[|｜;；,，、\r\n]+", value)):
                        if i and fields[-1]:
                            fields.append([])
                        if chunk.strip():
                            fields[-1].append(("text", chunk))
                fields = [field for field in fields if field]
            if len(fields) != len(ids):
                if self.strict:
                    raise FillError(f"题 {qid} 有 {len(ids)} 个空，识别到 {len(fields)} 个答案，已停止回填。")
                return False
            return all(self._fill_editor(page, blk, key, field, before_write) for key, field in zip(ids, fields))
        if any(kind == "math" for kind, _ in parts):
            raise TexEditorError("该填空题没有支持 TEX 的富文本编辑器")
        inputs = blk.query_selector_all("input")
        text_inputs = [i for i in inputs
                       if (i.get_attribute("type") or "text").lower() not in self._NON_TEXT_INPUT]
        if not text_inputs:
            return False
        parts = []
        for chunk in re.split(r"[|｜;；,，、]+", ans):
            parts.extend(chunk.splitlines())
        parts = [p.strip() for p in parts if p.strip()] or [ans.strip()]
        for i, inp in enumerate(text_inputs):
            val = parts[i] if i < len(parts) else (parts[0] if parts else "")
            try:
                inp.fill(val)
            except Exception:
                continue
        return True

    # ---------- 简答/主观（UEditor） ----------
    @staticmethod
    def _to_html(text: str) -> str:
        import html as _html
        esc = _html.escape(text or "")
        return "".join(f"<p>{p or '&nbsp;'}</p>" for p in esc.splitlines())

    def _fill_editor(self, page, blk, textarea_id, parts, before_write) -> bool:
        if any(kind == "math" for kind, _ in parts):
            fill_tex(page, blk, textarea_id, parts, self.timeout, before_write)
            return True
        ans = "".join(value for _, value in parts)
        html = self._to_html(ans)
        code = """(args) => {
            const id = args.id, text = args.text, html = args.html;
            if (window.UE && window.UE.getEditor) {
                try {
                    const ed = UE.getEditor(id);
                    if (ed && ed.setContent) { ed.setContent(html); ed.sync?.(); return 1; }
                } catch (e) {}
            }
            const ta = document.getElementById(id);
            if (ta && !ta.disabled && !ta.readOnly) {
                ta.value = text;
                ta.dispatchEvent(new Event("input", {bubbles: true}));
                ta.dispatchEvent(new Event("change", {bubbles: true}));
                return 2;
            }
            return 0;
        }"""
        try:
            r = page.evaluate(code, {"id": textarea_id, "text": ans, "html": html})
        except Exception:
            return False
        return bool(r)

    # ---------- 保存 / 提交 ----------
    def save(self, page: Page) -> bool:
        """独立调用只允许明确的手动暂存。自动保存由引擎在回填前开始监听。"""
        guard = DraftGuard(page, timeout_ms=min(self.timeout, 8000))
        ok = guard.detect() == "manual" and guard.finish() == "saved"
        if not ok and self.strict:
            raise FillError("无法确认网页已暂存，请到学习通核对。未点击提交。")
        return ok

    def submit(self, page: Page, confirm: bool = True) -> bool:
        """点击「提交」。confirm=True 时自动点提交确认框 #popok。"""
        btn = page.query_selector("a[onclick*='submitValidate'], a.completeBtn")
        if not btn:
            if self.strict:
                raise FillError("找不到「提交」按钮，页面结构可能已变化")
            return False
        btn.click()
        if confirm:
            self._confirm(page)
        return True

    @staticmethod
    def _confirm(page: Page):
        for sel in ("#workpop #popok", "#popok"):
            try:
                ok = page.query_selector(sel)
                if ok and ok.is_visible():
                    ok.click()
                    return
            except Exception:
                continue
