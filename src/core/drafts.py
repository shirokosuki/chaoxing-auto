"""Detect explicit draft controls and observe fresh save feedback. Never submit a form."""
from __future__ import annotations

import time
from urllib.parse import urlsplit

from playwright.sync_api import Error as PlaywrightError

# Keep detection and the final re-check identical. Do not treat an arbitrary
# "保存" (e.g. file download), a form submit button, or a hidden template as a draft.
_DISCOVER = r"""() => {
    const visible = el => {
        const css = getComputedStyle(el);
        return el.getClientRects().length && css.visibility !== "hidden" &&
            css.display !== "none" && !el.closest('[hidden],[aria-hidden="true"],[inert]');
    };
    const compact = text => (text || "").replace(/\s+/g, "");
    const controls = document.querySelectorAll('a,button,input[type=button],[role=button],[onclick]');
    const candidates = [];
    for (const el of controls) {
        if (el.closest('.questionLi,[contenteditable=true],.edui-editor') || !visible(el) ||
            el.matches(':disabled,[disabled],.disabled,.completeBtn') ||
            el.closest('[aria-disabled=true]') || (el.form && el.type !== 'button')) continue;
        const label = compact(el.innerText || el.value || el.getAttribute("aria-label") || el.title);
        const handler = el.getAttribute('onclick') || "";
        const href = el.getAttribute("href") || "";
        const attributes = [handler, href, el.id, el.className, el.name,
            el.getAttribute('aria-label'), el.title, el.getAttribute('data-action')].join(" ");
        if (/submit|completeBtn|提交|交卷|交作业|结束作答|确认交/i.test(attributes + label)) continue;
        if (href && !/^(?:#|javascript:\s*(?:;|void\s*\(0\);?|saveWork\s*\(\s*\);?)?)$/i.test(href)) continue;
        const saveWork = /\bsaveWork\s*\(/i.test(handler + href);
        if (/^(?:暂时保存|临时保存|暂存|暂存草稿|保存草稿|暂存答案|暂时保存答案)$/.test(label)
            || (saveWork && (!label || /^(?:保存|保存答案)$/.test(label)))) {
            candidates.push(el);
        }
    }
    const indicator = document.querySelectorAll(
        '#submitFocus,.subNav,.status,.workStatus,[role=status],[aria-live],[id*=save i],[class*=save i],.toast,span,p,div');
    let automatic = false, readonly = false;
    for (const el of indicator) {
        if (el.childElementCount > 3 || el.closest('.questionLi,[contenteditable=true],.edui-editor')) continue;
        const value = compact(el.textContent);
        if (!value || value.length > 60 || !/保存|已交|已提交|待批阅|已批阅|已截止|只读|已结束/.test(value) || !visible(el)) continue;
        if (/^(?:已提交|已交|待批阅|已批阅|已截止|作业已截止|已结束|只读|作业已提交)[。！!]*$/.test(value)) readonly = true;
        if (/自动保存/.test(value) && !/未开启|无法|不支持|关闭|禁用|不会|失败|未启用|不自动/.test(value)) automatic = true;
    }
    return {readonly, automatic, candidates};
}"""

# Observe only changes after arming. Existing "saved" badges are not proof of a new save.
_OBSERVE = r"""() => {
    const selector = '#ariaHtmlEnd,#dialogToast,[role=status],[role=alert],[aria-live],.toast,' +
        '[class*=toast i],[class*=save i],[id*=save i],.status,span,p,div';
    const state = {result: null};
    const check = node => {
        const el = node.nodeType === 1 ? node : node.parentElement;
        if (!el || !el.matches(selector) || el.closest('.questionLi,[contenteditable=true],.edui-editor')) return;
        const aria = el.getAttribute("aria-label") || "";
        if (el.id !== "ariaHtmlEnd" && (!el.getClientRects().length ||
            getComputedStyle(el).visibility === 'hidden' || el.closest('[hidden],[aria-hidden=true]'))) return;
        const value = (aria + (el.innerText || "")).replace(/\s+/g,"");
        if (value.length > 150) return;
        if (/(?:暂存|保存)(?:草稿)?(?:失败|出错|异常|未成功)|未能保存|无法保存/.test(value)) state.result = "failed";
        else if (state.result !== "failed" &&
            /(?:保存|暂存)(?:草稿)?成功|已(?:自动)?(?:保存|暂存)(?!失败)|自动保存(?:完成|于|\d{1,2}:\d{2})/.test(value))
            state.result = "saved";
    };
    const observer = new MutationObserver(records => {
        for (const record of records) {
            if (record.type === "childList" && record.addedNodes.length) {
                for (const child of record.addedNodes) {
                    check(child);
                    if (child.querySelectorAll) child.querySelectorAll(selector).forEach(check);
                }
            } else if (record.type !== "childList") check(record.target);
        }
    });
    observer.observe(document.documentElement, {childList:true, subtree:true, characterData:true,
        attributes:true, attributeFilter:["aria-label","aria-hidden","hidden"]});
    state.stop = () => observer.disconnect();
    return state;
}"""


class DraftGuard:
    """Single-page draft operation. The page owner closes it on every exit path."""

    def __init__(self, page, timeout_ms=5000):
        self.page = page
        self.timeout_ms = timeout_ms
        self.mode = "local"
        self._watchers = []

    def _frames(self):
        origin = urlsplit(self.page.url)[:2]
        for frame in self.page.frames:
            if (frame == self.page.main_frame or frame.url in ("about:blank", "about:srcdoc")
                    or urlsplit(frame.url)[:2] == origin):
                yield frame

    def _scan(self):
        candidates = []
        automatic = False
        for frame in self._frames():
            try:
                result = frame.evaluate_handle(_DISCOVER)
                readonly, auto, count = result.evaluate(
                    "r => [r.readonly, r.automatic, r.candidates.length]")
                if readonly:
                    result.dispose()
                    return "readonly", None
                automatic = automatic or auto
                if count > 1:
                    result.dispose()
                    return "local", None
                if count == 1:
                    candidates.append(result.evaluate_handle("r => r.candidates[0]").as_element())
                result.dispose()
            except PlaywrightError:
                if frame == self.page.main_frame:
                    return "local", None
        if len(candidates) == 1:
            return "manual", candidates[0]
        if automatic and not candidates:
            return "auto", None
        return "local", None

    def detect(self):
        deadline = time.monotonic() + min(self.timeout_ms, 3000) / 1000
        while True:
            self.mode, btn = self._scan()
            if btn:
                btn.dispose()
            if self.mode != "local" or time.monotonic() >= deadline:
                return self.mode
            self.page.wait_for_timeout(120)

    def _observe(self):
        for frame in self._frames():
            try:
                self._watchers.append(frame.evaluate_handle(_OBSERVE))
            except PlaywrightError:
                if frame == self.page.main_frame:
                    raise

    def arm(self):
        if self.mode == "auto":
            self._observe()

    def before_write(self):
        """早于下一次写入的自动保存提示不能证明整份草稿已保存。保留明确失败。"""
        for watcher in self._watchers:
            watcher.evaluate("s => { if (s.result === 'saved') s.result = null; }")

    def finish(self):
        if self.mode not in ("manual", "auto"):
            return "local"
        try:
            if self.mode == "manual":
                mode, button = self._scan()
                if mode != "manual" or button is None:
                    return "local"
                self._observe()
                button.click(timeout=self.timeout_ms)
            else:
                self.page.evaluate("() => document.activeElement?.blur()")
            deadline = time.monotonic() + self.timeout_ms / 1000
            while True:
                outcomes = [w.evaluate("s => s.result") for w in self._watchers]
                if "failed" in outcomes:
                    return "failed"
                if "saved" in outcomes:
                    return "saved"
                if time.monotonic() >= deadline:
                    return "unconfirmed"
                self.page.wait_for_timeout(100)
        except PlaywrightError:
            # A page navigation or detached frame cannot be treated as a successful save.
            return "unconfirmed"
        finally:
            for watcher in self._watchers:
                try:
                    watcher.evaluate("s => s.stop()")
                    watcher.dispose()
                except PlaywrightError:
                    pass
            self._watchers.clear()
