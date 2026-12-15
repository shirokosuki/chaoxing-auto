"""课程内测验和讨论的调度。网页适配层只操作当前任务，发送资格由此处决定。"""
from __future__ import annotations

import re
from playwright.sync_api import Error

from src.video.chapter_ai import normalize, normalize_reply, supported
from src.video.chapter_store import QUIZ_TEXT_VERSION, RECEIPTS, digest
from src.video.models import NeedsUser

STATUS = dict(submitted="平台已收到，尚未确认任务达标。", graded="已批阅，未确认任务达标。",
              replied="已确认本人回复。", passed="平台已确认任务达标。", closed="已截止或没有可用次数。")
UNCERTAIN = "发送结果不明，仅复查平台状态，不重复发送。"


def _form(web, chapter, item):
    from src.video.chapter_quiz import ChapterQuiz
    from src.video.discussion import Discussion
    return (ChapterQuiz if item.kind == "quiz" else Discussion)(web, chapter, item)


def _question(q):
    return dict(id=q.id, type=q.type_name, stem=q.stem, options=list(q.options),
                fingerprint=digest(q.id, q.type_code, q.type_name, q.stem, q.options,
                                   q.images, q.image_data), answer="")


def _revision(info):
    return digest(QUIZ_TEXT_VERSION, info["id"], info.get("attempt"), info.get("remaining"), info.get("total"),
                  [_question(q)["fingerprint"] for q in info["questions"]])


class ChapterTasks:
    def __init__(self, web, store, options, ai, guard, factory=_form, *, log=None):
        self.web, self.store, self.options = web, store, options
        self.log = log or (lambda level, message: None)
        self.ai, self.guard, self.factory = ai, guard, factory
        self.rows = store.summaries()
        self.visited = set()
        self.progress = lambda message: None

    def _save(self, row, state, reason="", *, reserve=False):
        row.update(state=state, reason=reason or STATUS.get(state, ""))
        self.store.save(row, reserve=reserve)
        if reserve:
            self._log_task(row, "INFO", "已记录发送凭据，正在等待平台确认。")

    def _log_task(self, row, level, message):
        label = "章节讨论" if row["type"] == "discussion" else "章节测验"
        self.log(level, f"{row['chapter']} · {label} · {message}")

    def _check(self, kind):
        self.guard()
        if not self.options[kind] or not self.store.options()[kind]:
            raise NeedsUser("本课程对应的 AI 功能已关闭。")

    def _auto_submit(self):
        return self.options.get("auto_submit") is True and self.store.options()["auto_submit"]

    def _send(self, row, form, send, action):
        def reserve():
            self._check(row["type"])
            if action != "confirm" and not self._auto_submit():
                raise NeedsUser("自动提交已关闭，请重新核对并确认。")
            self._save(row, "unknown", UNCERTAIN, reserve=True)

        form.before_send = reserve
        result = send()
        if result in RECEIPTS:
            self._save(row, result)

    def _quiz(self, row, form, info, action, revision, answers):
        qs = info["questions"]
        current = _revision(info)
        stale = row.get("needs_reread") or row.get("text_version") != QUIZ_TEXT_VERSION
        if action == "confirm" and (stale or not revision or revision != row.get("revision")
                                    or revision != current or row["state"] != "confirm"):
            raise NeedsUser("测验题目、次数或轮次已变化，请重新补答并预览。")
        if not qs or any(not q.id for q in qs) or len({q.id for q in qs}) != len(qs):
            raise NeedsUser("题号缺失或重复，请核对试卷。")
        existing = dict(info.get("existing", {}))
        attempt = digest(info["id"], info.get("attempt"))
        previous = row.get("questions", []) if not stale and row.get("attempt") == attempt else []
        old = {v["fingerprint"]: v["answer"] for v in previous}
        data = [_question(q) for q in qs]
        # 老版曾把误读后的答案写进网页草稿。独立重答核对，绝不静默覆盖网页内容。
        check_existing = bool(existing and (stale or row.get("check_existing")))
        row.pop("needs_reread", None)
        row.update(questions=data, revision=current, attempt=attempt, text_version=QUIZ_TEXT_VERSION,
                   check_existing=check_existing,
                   remaining=info.get("remaining"), total=info.get("total"))
        if action == "confirm" and set(answers or {}) != {q.id for q in qs}:
            raise NeedsUser("确认内容与当前测验不一致，请重新预览。")
        conflict = False
        for q, part in zip(qs, data):
            saved = old.get(part["fingerprint"], "")
            value = answers[q.id] if action == "confirm" else saved
            if q.id in existing and not check_existing:
                manual = normalize(q, existing[q.id])
                if not manual or (value and manual != normalize(q, value)):
                    conflict = True
                value = manual
            part["answer"] = normalize(q, value)
        self._save(row, "pending", "已保存部分答案，可继续补答。")
        for index, (q, part) in enumerate(zip(qs, data), 1):
            if (part["answer"] or (q.id in existing and not check_existing)
                    or action == "confirm" or not supported(q)):
                continue
            self._check("quiz")
            self.progress(f"正在补答第 {index}/{len(qs)} 题，已生成的答案会逐题保存。")
            try:
                answer = self.ai.answer(q)
            except NeedsUser:
                continue
            self._check("quiz")
            part["answer"] = normalize(q, answer)
            self.store.save(row)
        filled = {v["id"]: v["answer"] for v in data if v["answer"]}
        total = info.get("total")
        if total != len(qs) or len(filled) != len(qs):
            issue = ("部分题目含图片或暂不支持。" if any(not supported(q) for q in qs)
                     else "网页题量无法核对。" if total != len(qs) else "仍有题目未答出，可稍后补答。")
            self._save(row, "pending", f"已保存 {len(filled)}/{total or '?'} 题，" + issue)
            return
        if check_existing:
            conflict = any(filled.get(k) != v for k, v in existing.items())
        if conflict or (action != "confirm" and not self._auto_submit()):
            reason = ("网页已有不同答案，请先在学习通核对。" if conflict else "自动提交已关闭。")
            self._save(row, "confirm", reason + "请预览后确认提交。")
            return
        self._check("quiz")
        latest = form.read()
        if (latest.get("status") != "open" or _revision(latest) != current
                or latest.get("existing", {}) != existing):
            raise NeedsUser("试卷或已有答案发生变化，请重新核对。")
        form.fill(filled)
        form.confirmed_last_attempt = action == "confirm" or self._auto_submit()
        self._send(row, form, form.submit, action)

    def _discussion(self, row, form, info, action, revision, answers):
        topic = info.get("topic", "").strip()
        if not topic or len(topic) > 2000 or re.search(r"https?://|<[^>]+>", topic):
            raise NeedsUser("无法可靠提取置顶话题。")
        current = digest(info["id"], topic)
        if action == "confirm":
            if (revision != current or row.get("revision") != current or row.get("topic") != topic
                    or row.get("state") != "confirm"):
                raise NeedsUser("置顶话题已变化，请重新生成回复并预览。")
            text = normalize_reply(answers.get("text")) if isinstance(answers, dict) and set(answers) == {"text"} else ""
            if not text:
                raise NeedsUser("回复内容不符合要求，请重新核对。")
            row["text"] = text
            self._save(row, "confirm", "已保存修改，正在核对话题。")
        elif current != row.get("revision") or not row.get("text"):
            row.update(topic=topic, revision=current, text="")
            self._check("discussion")
            self.progress("已核实置顶话题和本人回复，正在生成简短回复。")
            try:
                reply = self.ai.discussion(topic)
            except NeedsUser as exc:
                self._save(row, "pending", f"{exc}本次未发表，可重试。")
                return
            self._check("discussion")
            row["text"] = normalize_reply(reply)
            self._save(row, "pending", "已生成回复，正在核实话题。")
        row["topic"] = topic
        if not normalize_reply(row["text"]):
            self._save(row, "pending", "未生成可用回复，请稍后重试。")
            return
        if action != "confirm" and not self._auto_submit():
            self._save(row, "confirm", "已生成讨论回复，请预览后确认发表。")
            return
        fresh = form.read()
        if fresh.get("id") != info["id"] or fresh.get("topic", "").strip() != topic:
            raise NeedsUser("置顶话题发生变化，已停止发表。")
        if fresh.get("status") != "open":
            state = fresh.get("status")
            if state in STATUS:
                self._save(row, state)
            elif fresh.get("reason") and not self.store.receipt("discussion", row["target"]):
                self._save(row, "pending", "未发表，已保留草稿。" + fresh["reason"])
            else:
                self._save(row, "unknown", "无法核实本人回复，请稍后复查。")
            return
        self._send(row, form, lambda: form.reply(row["text"]), action)

    def _inspect(self, row, info, verify, *, explicit_verify=False):
        kind = row["type"]
        target, state = info.get("id"), info.get("status")
        unbound = kind == "quiz" and row.get("needs_reread") and row.get("state") == "unknown" and not row.get("target")
        if unbound or not target or row.get("target") and row["target"] != target:
            self._save(row, "unknown", "无法唯一核对原任务身份，未进行操作。")
            return False
        same_target = row.get("target") == target
        row["target"] = target
        sent = self.store.receipt(kind, target)
        if state in RECEIPTS:
            if kind == "quiz":
                if (info.get("review") and row.get("attempt")
                        and row["attempt"] != digest(target, info.get("attempt"))):
                    self._save(row, "unknown", "批阅页与原作答轮次不一致，已保留待核实记录。")
                    return False
                row.pop("needs_reread", None)
                row["text_version"] = QUIZ_TEXT_VERSION
            self._save(row, state)
        elif (kind == "quiz" and row.get("state") == "unknown"
              and (sent == "unknown" or row.get("needs_reread") and sent in ("", "submitted"))):
            # 点击后立即读回的旧 DOM 不能证明提交失败。仅允许另一次明确的核实操作
            # 根据同一份测验的“未提交”状态释放凭据，本次仍不作答。
            same_attempt = not row.get("attempt") or row["attempt"] == digest(target, info.get("attempt"))
            if (explicit_verify and same_target and same_attempt and state == "open"
                    and info.get("verified_open") is True and info.get("remaining") != 0):
                row.update(state="pending", reason="已确认尚未提交，可重新作答。")
                self.store.save(row, verified_open=True)
            elif not same_attempt:
                self._save(row, "unknown", "测验作答轮次与原记录不一致，未重置提交记录。")
            else:
                self._save(row, "unknown", "请核实平台是否已收到测验，暂不重复提交。")
        elif sent in RECEIPTS:
            self._save(row, sent)
        elif sent:
            self._save(row, "unknown", UNCERTAIN)
        elif state == "closed":
            self._save(row, "closed")
        elif kind == "discussion" and state == "unknown" and info.get("reason") and not verify:
            self._save(row, "pending", "本次未发表。" + info["reason"])
        elif state != "open":
            self._save(row, "unknown", "无法核实平台状态，请稍后复查。")
        elif kind == "quiz" and info.get("remaining") == 0:
            self._save(row, "closed")
        elif verify:
            self._save(row, "pending", "已确认尚未完成，可选择补答。")
        else:
            return True
        return False

    def process(self, chapter, item, *, action="auto", key="", revision="", answers=None, recovered=False):
        kind = item.kind
        if kind not in ("quiz", "discussion"):
            raise NeedsUser("任务类型不匹配。")
        identity = digest(kind, item.resource or [chapter.key, item.key])
        if key and key != identity:
            raise NeedsUser("选定任务的身份已变化。")
        row = self.store.detail(identity)
        if action not in ("auto", "discover") and (
                not row or (row["section_id"], row["item_id"]) != (chapter.key, item.key)):
            raise NeedsUser("原任务入口已变化，请同步后重试。")
        if not row and kind == "quiz":
            row["text_version"] = QUIZ_TEXT_VERSION
        if action == "auto" and identity in self.visited:
            return
        row.update(key=identity, type=kind, section_id=chapter.key, item_id=item.key,
                   title=item.title, chapter=chapter.title)
        if kind == "discussion" and item.bbs:
            row["bbs_optional"] = item.bbs_optional
        row.setdefault("target", item.resource)
        prior = row.get("state")
        explicit_verify = action == "verify"
        verify = explicit_verify or prior == "unknown"
        if prior == "unknown" and action in ("confirm", "retry"):
            # 暂停恢复时若上一次点击已有发送记录，只能继续读回状态。
            action = "verify"
        if action == "confirm" and prior != "confirm":
            raise NeedsUser("这项任务当前无需确认。")
        if action == "retry" and prior not in ("pending", "off") and not (
                prior == "confirm" and self._auto_submit()):
            raise NeedsUser("请先核对任务状态。")
        if item.passed is True and kind == "quiz" and not (item.review and verify):
            self._save(row, "passed")
        elif action == "discover":
            if not prior:
                if recovered and item.bbs_optional:
                    row["recovered_aliases"] = list(item.bbs_aliases)
                    self._save(row, "off", "选做讨论，本次仅核对入口。可按需勾选处理。")
                else:
                    self._save(row, "off", "仅核实本节，本次未处理。")
        elif action == "auto" and prior == "off" and item.bbs_optional and row.get("recovered_aliases"):
            # 仅核实旧提示不会在下次连播时变成公开发表的操作。
            return
        elif prior in RECEIPTS and not (prior == "submitted" and self.options[kind]):
            return
        elif prior == "submitted":
            try:
                self.guard()
                with self.factory(self.web, chapter, item) as form:
                    info = form.read()
                    if info.get("id") == row["target"] and info.get("status") in ("graded", "passed"):
                        self._save(row, info["status"])
            except (NeedsUser, Error):
                pass
        elif action == "auto" and not self.options[kind]:
            if prior not in ("pending", "confirm", "unknown", "closed"):
                self._save(row, "off", "本次未开启对应的 AI 功能。")
        elif action == "auto" and prior in ("pending", "confirm"):
            # 已留给用户处理的草稿不会因为下一轮连播被自动交出。
            return
        else:
            def inspect(read_only):
                self.guard()
                self._log_task(row, "INFO", "仅核实平台结果。" if read_only else "正在读取任务。")
                with self.factory(self.web, chapter, item) as form:
                    info = form.read()
                    if not self._inspect(row, info, read_only, explicit_verify=explicit_verify):
                        return
                    self._check(kind)
                    if kind == "quiz":
                        self._quiz(row, form, info, action, revision, answers)
                    else:
                        self._discussion(row, form, info, action, revision, answers)

            try:
                inspect(verify)
            except (NeedsUser, Error) as exc:
                if row.get("state") not in RECEIPTS:
                    if self.store.receipt(kind, row.get("target")):
                        self._save(row, "unknown", UNCERTAIN)
                    elif item.bbs and kind == "discussion" and not verify:
                        detail = str(exc) if isinstance(exc, NeedsUser) else "页面加载中断，请重试。"
                        self._save(row, "pending", "本次未发表。" + detail)
                    elif verify or kind == "discussion" and not row.get("text"):
                        self._save(row, "unknown", "无法核实当前状态，请稍后复查。")
                    else:
                        self._save(row, "pending", str(exc) if isinstance(exc, NeedsUser) else "页面中断，已保留草稿。")
            if not verify and row.get("state") == "unknown" and self.store.receipt(kind, row.get("target")):
                try:
                    inspect(True)
                except (NeedsUser, Error):
                    pass
        self.visited.add(identity)
        self.rows = self.store.summaries()
        state = row.get("state")
        if state != prior or action not in ("auto", "discover") or state in ("pending", "unknown"):
            level = "WARN" if state in ("pending", "unknown") else "INFO"
            self._log_task(row, level, row.get("reason") or "本次未获得明确的处理结果。")
