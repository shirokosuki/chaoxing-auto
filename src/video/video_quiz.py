"""播放器内弹题。仅操作本播放器可见的控件，读回所选项后至多提交一次。"""
from __future__ import annotations

import time

from playwright.sync_api import Error

from src.core.fetcher import Question
from src.video import dom
from src.video.models import QuizUncertain, VideoQuiz

_CODES = {"单选题": "0", "多选题": "1", "判断题": "3"}


# 每次操作前都从视频重新找弹题并比对内容。仅返回仍对应同一道题的按钮句柄，
# 不通过全页的文本、提交按钮下标或页面隐藏的答案字段匹配。
_READ = r"""
(video, {expect, action}) => {
    const box = (__QUIZ_ROOT__)(video);
    if (!box) return null;
    const visible = n => !!n?.getClientRects().length && getComputedStyle(n).visibility !== 'hidden'
        && !n.closest('[hidden], [aria-hidden=true], [inert]');
    const clean = s => String(s || '').replace(/\s+/g,' ').trim();
    const get = sel => [...box.querySelectorAll(sel)].filter(visible);
    const buttons = get('button, [role=button], a, input[type=button], input[type=submit], ' +
                        '#videoquiz-submit, .ans-videoquiz-submit, .ans-videoquiz-continue');
    function button(pattern) {
        const list = buttons.filter(b => pattern.test(clean(b.innerText || b.value || b.title ||
            b.getAttribute('aria-label')).replace(/\s+/g,'')));
        return list.length === 1 ? list[0] : null;
    }
    if (action === 'continue' || action === 'result') {
        if (/回答错误|答错|回答不正确|重新学习|重新观看/.test(box.innerText) ||
            buttons.some(b=>/提交/.test(b.innerText || b.value || b.title || b.getAttribute('aria-label'))))
            return null;
        if (action === 'result' && (buttons.length !== 1 ||
            get('input[type=radio],input[type=checkbox],textarea,.ans-videoquiz-opt,[role=radio],[role=checkbox]').length ||
            !/回答正确|答对了|已通过|提交成功/.test(box.innerText))) return null;
        return button(/^(继续学习|继续播放|继续观看)$/);
    }
    if (get('img, canvas, math, textarea, input[type=text], [contenteditable=true]').length) return null;

    const native = [...box.querySelectorAll('input[type=radio],input[type=checkbox]')];
    let entries = native.map(el => {
        const wrap = el.closest('label, .ans-videoquiz-opt, li, [role=radio], [role=checkbox]');
        const label = [...el.labels].find(n=>box.contains(n) && visible(n)) || wrap;
        const text = label && clean(label.innerText) ? label : el.parentElement;
        if (!box.contains(text) || text.querySelectorAll('input').length > 1) return null;
        const target = visible(el) && getComputedStyle(el).pointerEvents !== 'none' ? el : label;
        if (!visible(target) || !box.contains(target) || !visible(text)) return null;
        return {target, text:text.innerText, checked:el.checked, kind:el.type, group:el.name};
    });
    if (!native.length) {
        let options = get('[role=radio], [role=checkbox], .ans-videoquiz-opt label');
        if (!options.length) options = get('.ans-videoquiz-opt, .video-quiz-option');
        entries = options.map(el=>({
            target:el, text:el.innerText, kind:el.getAttribute('role'),
            checked:el.matches('[aria-checked=true], .selected, .checked, .active') ||
                !!el.closest('.ans-videoquiz-opt')?.matches('.selected,.checked,.active')
        }));
    }
    if (entries.length < 2 || entries.length > 10 || entries.some(e=>!e) ||
        new Set(entries.map(e=>e.kind)).size > 1 ||
        (entries[0].kind === 'radio' && new Set(entries.map(e=>e.group)).size > 1)) return null;
    const options = entries.map(e=>clean(e.text).replace(/^[A-J][.．、：:\s]+/,'')
        .replace(/^[AB](?=正确$|错误$|对$|错$)/,'').trim());
    if (options.some(s=>!s) || new Set(options).size !== options.length) return null;
    const kinds = [...new Set(box.innerText.match(/单选题|多选题|判断题|填空题|简答题/g))];
    if (kinds.length > 1) return null;
    const control = entries[0].kind;
    const judgement = options.length === 2 && options.every(
        s=>/^(正确|错误|对|错|是|否|√|×|✓|✗|true|false)$/i.test(s));
    const type = kinds[0] || (control === 'checkbox' ? '多选题' : judgement ? '判断题'
        : control === 'radio' ? '单选题' : '');
    if (!['单选题','多选题','判断题'].includes(type) || (type === '判断题' && !judgement) ||
        (control === 'radio' && type === '多选题') || (control === 'checkbox' && type !== '多选题'))
        return null;
    let titles = get('.tkTopic,.ans-videoquiz-title,.ans-videoquiz-tit,.videoquiz-title,' +
        '.question-stem,.question-title,.title,[data-question-stem],h3');
    const strip = s => clean(s).replace(/^[（(【\[]?(单选题|多选题|判断题)[）)】\]：:\s]*/,'').trim();
    titles = titles.filter(el=>strip(el.innerText) && !entries.some(e=>el.contains(e.target)));
    titles = titles.filter(el=>!titles.some(child=>child!==el && el.contains(child)));
    if (titles.length > 1) return null;
    const first = entries[0].target.closest('label, .ans-videoquiz-opt, li') || entries[0].target;
    const before = document.createRange();
    before.selectNodeContents(box);
    before.setEndBefore(first);
    const stem = strip(titles[0]?.innerText || before.toString());
    if (!stem) return null;
    const id = box.getAttribute('data-question-id') || '';
    const signature = JSON.stringify([id, type, stem, options]);
    if (expect && signature !== expect) return null;
    if (action === 'submit') return button(/^(提交|提交答案)$/);
    if (Number.isInteger(action)) return entries[action].target;
    const selected = entries.flatMap((e,i)=>e.checked?[i]:[]);
    return {type, stem, options, selected, signature};
}
""".replace("__QUIZ_ROOT__", dom.QUIZ_ROOT)


def _control(media, action, signature=""):
    return media.evaluate_handle(_READ, {"action": action, "expect": signature}).as_element()


def _snapshot(media, signature="", checkpoint=None):
    for attempt in range(6):
        row = media.evaluate(_READ, {"expect": signature})
        if row:
            return row
        if not checkpoint or attempt == 5:
            raise VideoQuiz("弹题已变化、含图片或无法完整识别，请本人处理。")
        # 弹层先于题目呈现时等候片刻。作答开始后不再等待或切到另一道题。
        checkpoint()
        time.sleep(0.12)


def _feedback(media, checkpoint, *, continued=False):
    deadline = time.monotonic() + 3
    while True:
        checkpoint()
        state = media.evaluate(dom.VIDEO_STATE)
        if not state["quiz"] and (not state["paused"] or state["ended"]):
            return state
        if state["quiz"] and not continued:
            button = _control(media, "continue")
            if button:
                continued = True
                button.click(timeout=1500)
        if time.monotonic() >= deadline:
            raise QuizUncertain("弹题已点击提交，但未确认恢复播放，请核实，未重复提交。")
        time.sleep(0.12)


def answer_popup(media, answer, verify, checkpoint, sent, target):
    """answer 返回规范选项字母。用户停止、身份变化、模型错误按原有路径传递。"""
    submitted = False
    try:
        # 重开时可能只剩成功反馈，已经没有可识别的题干或选项。
        if _control(media, "result"):
            verify()
            button = _control(media, "result")
            if button and button.is_enabled():
                button.click(timeout=1500)
                return _feedback(media, checkpoint, continued=True)
        row = _snapshot(media, checkpoint=checkpoint)
        signature = row["signature"]
        stamp = (target, signature)
        if stamp in sent:
            raise QuizUncertain("该弹题已有发送记录，请核实，未重复提交。")
        question = Question(type_name=row["type"], type_code=_CODES[row["type"]],
                            stem=row["stem"], options=row["options"])
        letters = answer(question)
        if (not isinstance(letters, str) or not letters or len(set(letters)) != len(letters)
                or any(c not in "ABCDEFGHIJ"[:len(row["options"])] for c in letters)
                or (len(letters) > 1) != (row["type"] == "多选题")):
            raise VideoQuiz("弹题答案与当前选项不匹配，请本人处理。")
        wanted = {ord(c) - 65 for c in letters}
        checkpoint()
        seen = set(_snapshot(media, signature)["selected"])
        if seen and seen != wanted:
            raise VideoQuiz("弹题已有不同选择，已保留原选项，请本人处理。")
        for index in sorted(wanted - seen):
            checkpoint()
            button = _control(media, index, signature)
            if not button or not button.is_enabled():
                raise VideoQuiz("弹题选项已变化或不可用，未提交。")
            button.click(timeout=1500)
        # checkpoint 可能阻塞至用户从暂停状态恢复。在它返回后再核对当前
        # 课程、视频和题目，最后一次核对与点击之间不能再次挂起等待。
        checkpoint()
        verify()
        if set(_snapshot(media, signature)["selected"]) != wanted:
            raise VideoQuiz("弹题选项回读不一致，未提交。")
        submit = _control(media, "submit", signature)
        if not submit or not submit.is_enabled():
            raise VideoQuiz("没有找到唯一可用的弹题提交按钮，未提交。")
        sent.add(stamp)
        submitted = True
        submit.click(timeout=1500)
        return _feedback(media, checkpoint)
    except Error as exc:
        if submitted:
            raise QuizUncertain("弹题提交结果不明，请核实，未重复提交。") from exc
        raise VideoQuiz("弹题页面变化，未提交，请本人处理。") from exc
