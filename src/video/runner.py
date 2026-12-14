"""一次课程连播。播放器自然结束、平台达标和目录完整性是三个不同的信号。"""
from __future__ import annotations

import math
from dataclasses import dataclass
from time import monotonic, sleep

from src.video.models import Blocked, Chapter, Item, NeedsUser, VideoQuiz


@dataclass(frozen=True)
class Timing:
    poll: float = 0.5
    stall: float = 60
    save: float = 15
    # 给页面足够时间同步。最后一次重新读取任务卡，避免仅凭旧标记补播。
    checks: tuple = (2, 4, 8)


def seconds(value):
    try:
        n = float(value)
        return n if math.isfinite(n) and n > 0 else 0
    except (ValueError, TypeError):
        return 0


class VideoRun:
    """在同一工作线程内按小节扫描并播放，避免为统计总数预先打开整门课程。"""

    def __init__(self, browser, scope, store, emit, checkpoint, interrupt,
                 timing=Timing(), clock=monotonic, wait=sleep):
        self.web = browser
        self.store, self.emit, self.scope = store, emit, scope
        self.checkpoint, self.interrupt = checkpoint, interrupt
        self.timing, self.clock, self.wait = timing, clock, wait
        saved = store.load(scope)
        self.records = saved.get("records", {})
        self.cursor = saved.get("cursor", [])
        self.index = {}
        self.issues = {(row["section_id"], row["item_id"]): row
                       for row in saved.get("pending", [])
                       if isinstance(row, dict) and "section_id" in row and "item_id" in row}
        self.scanned = set()
        self.incomplete = False
        self.complete = False
        self.playing = False
        self.last_saved = self.last_motion = self.clock()
        self.snapshot = dict(scope=scope, status="读取章节", message="", chapter="", title="",
                             position=0, duration=0, paused=False, finished=False)
        # 只在用户单独重播时沿用上次的全课统计和续播位置。
        self._previous = {k: saved.get(k, self.snapshot[k])
                          for k in ("chapter", "title", "position", "duration", "finished")}
        self._previous.update(done=saved.get("done", 0), total=saved.get("total", 0),
                              complete_scan=saved.get("complete_scan", False))
        self._selective = False

    def publish(self, status=None, message="", *, save=True, **changes):
        if self._selective:
            done, total = self._previous["done"], self._previous["total"]
            complete = self._previous["complete_scan"] and not self.incomplete
            pending = list(self.issues.values())
        else:
            done, total = sum(v is True for v in self.index.values()), len(self.index)
            complete = self.complete and not self.incomplete
            pending = [dict(row, counted=key in self.index) for key, row in self.issues.items()]
        self.snapshot.update(changes, status=status or self.snapshot["status"], message=message,
                             done=done, total=total, pending=pending, complete_scan=complete)
        if save:
            state = dict(self.snapshot, records=self.records, cursor=self.cursor)
            if self._selective:
                # 重播中途退出或故障时也不能把常规连播断点改到另一个小节。
                state.update(self._previous)
                state.update(paused=False, complete_scan=complete)
            self.store.save(self.scope, state)
            self.last_saved = self.clock()
        self.emit(self.snapshot.copy())

    def report_pause(self, reason):
        if self.playing:
            self.web.pause()
        self.publish("已暂停", reason or "已保留当前页面，点击继续播放即可恢复。", paused=True)

    def report_resume(self):
        self.last_motion = self.clock()
        self.publish("正在恢复", paused=False)
        if self.playing:
            self.web.resume()

    def _delay(self, duration):
        end = self.clock() + duration
        while self.clock() < end:
            self.checkpoint()
            self.wait(max(0, min(0.25, end - self.clock())))
        self.checkpoint()

    def _call(self, action, *args, **kwargs):
        while True:
            self.checkpoint()
            try:
                return action(*args, **kwargs)
            except VideoQuiz:
                if not self._selective:
                    raise
                self.interrupt("重播遇到弹题，请在播放窗口作答后点击「继续播放」。")
            except Blocked as err:
                self.interrupt(str(err))

    def _issue(self, chapter, item, reason, kind):
        key = (chapter.key, item.key if item else "")
        counted = self.issues.get(key, {}).get("counted", False)
        self.issues[key] = dict(section_id=key[0], item_id=key[1],
                                chapter=chapter.title, title=item.title if item else "",
                                reason=reason, kind=kind, counted=counted)
        if kind == "unknown":
            self.incomplete = True

    def _watch(self, chapter, item, record):
        self._call(self.web.play, chapter, item)
        self.playing = True
        prev = None
        started = self.clock()
        self.last_motion = self.clock()
        try:
            while True:
                info = self._call(self.web.poll)
                current = seconds(info.get("position"))
                record["position"] = current
                label = "正在重播" if self._selective else ("正在补播" if record.get("retry") else "正在连播")
                self.publish(label,
                             position=current, duration=seconds(info.get("duration")),
                             save=self.clock() - self.last_saved >= self.timing.save)
                if info.get("ended"):
                    return
                if info.get("paused"):
                    if current == 0 and prev is None and self.clock() - started < 5:
                        self._delay(self.timing.poll)
                        continue
                    if info.get("background"):
                        self.interrupt("后台播放已暂停，请点击「查看播放窗口」，按课程要求在前台继续。")
                    else:
                        self.interrupt("播放已暂停。请查看播放窗口，处理页面提示后继续。")
                elif prev is None or current - prev >= 0.05:
                    self.last_motion = self.clock()
                    prev = current
                elif self.clock() - self.last_motion >= self.timing.stall:
                    if info.get("background"):
                        self.interrupt("后台播放进度停滞，请点击「查看播放窗口」检查后继续。")
                    else:
                        raise NeedsUser("视频长时间没有播放进度，请检查网络或播放器。")
                self._delay(self.timing.poll)
        finally:
            self.playing = False
            self.web.pause()

    def _verify(self, chapter, item):
        self.publish("复查任务点", "视频已播放结束，等待学习通确认。")
        checks = self.timing.checks
        passed = None
        for i, delay in enumerate(checks):
            self._delay(delay)
            passed = self._call(self.web.passed, chapter, item, refresh=i == len(checks)-1)
            if passed is True:
                break
        return passed

    def _video(self, chapter, item):
        key = (chapter.key, item.key)
        record = self.records.setdefault(chapter.key, {}).setdefault(item.key, {})
        if item.passed is True:
            record.clear()
            self.index[key] = True
            return
        if not self._selective and record.get("deferred"):
            self._issue(chapter, item, record["deferred"], record.get("kind", "manual"))
            return
        if not self._selective:
            self.cursor = list(key)
        self.publish("正在核对", chapter=chapter.title, title=item.title, position=0, duration=0)
        try:
            # 扫描和轮到该视频之间，平台可能已经更新了完成标记。
            passed = self._call(self.web.passed, chapter, item)
            if passed is True:
                self.index[key] = True
                record.clear()
                return
            while True:
                if self._selective or not record.get("ended"):
                    self._watch(chapter, item, record)
                    if self._selective:
                        record.clear()
                        record["retry"] = True
                    record["ended"] = True
                passed = self._verify(chapter, item)
                if passed is True:
                    self.index[key] = True
                    record.clear()
                    return
                if passed is not False:
                    self._issue(chapter, item, "未读取到完成标记，请稍后核对。", "unknown")
                    return
                if record.get("retry"):
                    record.update(deferred="重播后仍未达标" if self._selective else "补播后仍未达标", kind="failed")
                    self._issue(chapter, item, record["deferred"], "failed")
                    return
                record.update(retry=True, ended=False)
                self.publish("准备补播", "复查后仍未达标，本视频只自动补播一次。")
        except NeedsUser as err:
            self.web.pause()
            record.update(deferred=str(err), kind="manual")
            self._issue(chapter, item, str(err), "manual")

    def _section(self, chapter, resume_item):
        self.publish("扫描章节", chapter=chapter.title, title="", position=0, duration=0)
        if chapter.locked:
            self._issue(chapter, None, "章节尚未解锁", "unknown")
            return
        try:
            items = self._call(self.web.items, chapter)
        except NeedsUser as err:
            self._issue(chapter, None, str(err), "unknown")
            return
        self.scanned.add(chapter.key)
        current_ids = {item.key for item in items}
        self.issues = {k: v for k, v in self.issues.items()
                       if k[0] != chapter.key or k[1] in current_ids}
        queue = []
        seen = set()
        for item in items:
            if not item.key or item.key in seen:
                self._issue(chapter, None, "任务标识重复或不完整，需核对本节。", "unknown")
                continue
            seen.add(item.key)
            if item.kind == "video":
                self.index[chapter.key, item.key] = item.passed
                queue.append(item)
            elif item.kind == "other":
                self.issues.pop((chapter.key, item.key), None)
                if item.passed is not True:
                    self._issue(chapter, item, "非视频任务，已跳过", "other")
            else:
                self._issue(chapter, item, "无法确认任务类型或状态", "unknown")
        start = next((i for i, v in enumerate(queue) if v.key == resume_item), 0)
        for item in queue[start:] + queue[:start]:
            self.checkpoint()
            self.issues.pop((chapter.key, item.key), None)
            self._video(chapter, item)
            self.publish("核对本节进度")

    def _unresolved(self, key, reason):
        # 定位失败保留用户原来看到的题名和标识，不能用序号或相似标题替代。
        self.issues[key] = dict(self.issues[key], kind="unknown", reason=reason)
        self.incomplete = True

    def _retry_item(self, chapter, item):
        key = (chapter.key, item.key)
        row = self.issues[key]
        if item.kind == "other":
            if item.passed is True:
                self.issues.pop(key)
            else:
                self._issue(chapter, item, "非视频任务，已跳过", "other")
            return
        if item.kind != "video":
            self._unresolved(key, "仍无法确认任务类型，请到学习通核实。")
            return
        # 1.2.1 及以前的清单没有 counted。被暂存或播完后待核实的视频已计入原统计。
        record = self.records.get(chapter.key, {}).get(item.key, {})
        counted = row.get("counted", row["kind"] in ("manual", "failed") or
                          bool(record.get("deferred") or record.get("ended")))
        if not counted or self._previous["total"] <= self._previous["done"]:
            self._previous["total"] += 1
            self._previous["complete_scan"] = False
        row["counted"] = True
        self.index[key] = item.passed
        # 直到平台确认才移出清单。中断时用户仍可重新勾选同一项。
        self._video(chapter, item)
        if self.index[key] is True:
            self.issues.pop(key)
            self._previous["done"] += 1

    def _retry_section(self, chapter, keys):
        self.publish("核对所选任务", chapter=chapter.title, title="", position=0, duration=0)
        try:
            if chapter.locked:
                raise NeedsUser("章节尚未解锁。")
            items = self._call(self.web.items, chapter)
        except NeedsUser as exc:
            for key in keys:
                self._unresolved(key, str(exc))
            return
        by_id = {}
        for item in items:
            if not item.key or item.key in by_id:
                for key in keys:
                    self._unresolved(key, "小节任务标识缺失或重复，无法准确定位。")
                return
            by_id[item.key] = item

        section_key = (chapter.key, "")
        if section_key in keys:
            # 旧清单只知道小节时，本次仅核实，新增视频留给用户下次明确选择。
            self.issues.pop(section_key)
            self._previous["complete_scan"] = False
            for item in items:
                if (chapter.key, item.key) in self.issues or item.passed is True:
                    continue
                if item.kind == "other":
                    self._issue(chapter, item, "非视频任务，已跳过", "other")
                else:
                    reason = "已定位视频，可勾选重播。" if item.kind == "video" else "仍无法确认任务类型。"
                    self._issue(chapter, item, reason, "unknown")
        for key in keys:
            if key[1] and key[1] not in by_id:
                self._unresolved(key, "本节未找到原任务，请到学习通核实。")
        for item in items:
            if (chapter.key, item.key) in keys:
                self.checkpoint()
                self._retry_item(chapter, item)
                self.publish("核对重播结果")

    def retry(self, targets):
        """只定位当前班级待处理清单中的指定任务，按课程目录顺序执行一次。"""
        self._selective = True
        wanted = {tuple(key) for key in targets}
        available = {key for key, row in self.issues.items() if key[0] and row.get("kind") != "other"}
        if not wanted or not wanted.issubset(available):
            self.snapshot.update(self._previous)
            raise NeedsUser("所选任务已变化，请同步课程后重新勾选。")
        try:
            self.publish("正在读取章节", "仅处理勾选项，保留原连播位置。", save=False)
            chapters = self._call(self.web.chapters)
            if not chapters:
                raise NeedsUser("未读取到章节目录，请检查登录和课程开放情况。")
            by_section = {}
            for key in wanted:
                by_section.setdefault(key[0], set()).add(key)
            for chapter in chapters:
                keys = by_section.pop(chapter.key, None)
                if keys:
                    self.checkpoint()
                    self._retry_section(chapter, keys)
                    self.publish("已核对所选小节")
            for keys in by_section.values():
                for key in keys:
                    self._unresolved(key, "原小节未找到，请确认课程目录是否有变动。")
        finally:
            self.snapshot.update(self._previous, paused=False)
        remaining = len(wanted.intersection(self.issues))
        detail = (f"所选 {len(wanted)} 项中仍有 {remaining} 项需处理。" if remaining
                  else f"已处理所选 {len(wanted)} 项。")
        if self.cursor:
            detail += "已保留原连播位置。"
        self.publish("所选任务已核对", detail)

    def run(self):
        self.publish("正在读取章节", save=False)
        chapters = self._call(self.web.chapters)
        if not chapters:
            raise NeedsUser("未读取到章节目录，请检查登录和课程开放情况。")
        resume, item = self.cursor if len(self.cursor) == 2 else ("", "")
        start = next((i for i, c in enumerate(chapters) if c.key == resume), 0)
        order = chapters[start:] + chapters[:start]
        for i, chapter in enumerate(order):
            self.checkpoint()
            if chapter.locked and all(c.locked for c in order[i:]):
                # 前置任务可能在本轮刚完成。先重读目录，再决定是否需要人工介入。
                while True:
                    fresh = {c.key: c for c in self._call(self.web.chapters)}
                    if set(fresh) != {c.key for c in chapters}:
                        self._issue(chapter, None, "章节目录已变化，请重新扫描。", "unknown")
                        break
                    order[i:] = [fresh.get(c.key, c) for c in order[i:]]
                    chapter = order[i]
                    if not all(c.locked for c in order[i:]):
                        break
                    self.interrupt("后续章节尚未解锁，请检查前置任务，处理后继续。")
            if chapter.key in self.scanned:
                self._issue(chapter, None, "章节标识重复，无法核实任务范围。", "unknown")
                continue
            self._section(chapter, item if chapter.key == resume else "")
        self.complete = len(self.scanned) == len(chapters)
        valid = {c.key for c in chapters}
        self.issues = {k: v for k, v in self.issues.items() if k[0] in valid}
        self.records = {k: v for k, v in self.records.items() if k in valid}
        self.cursor = []
        total, done = len(self.index), sum(v is True for v in self.index.values())
        if total and total == done and self.complete and not self.incomplete:
            self.publish("核对章节范围")
            if {c.key for c in self._call(self.web.chapters)} != valid:
                self._issue(chapters[0], None, "章节目录已变化，请重新扫描。", "unknown")
        if self.incomplete or not self.complete:
            label, detail = "仍有待核实项", "未能完整确认全部任务，请查看待核实清单。"
        elif not total:
            label, detail = "未发现视频任务点", "本轮没有需要连播的视频。"
        elif total == done:
            label, detail = "视频已全部达标", "已由学习通确认。课程中仍可能有非视频任务。"
        else:
            label, detail = "本轮已结束", f"还有 {total-done} 个视频未达标，请查看待处理清单。"
        self.publish(label, detail, finished=True, chapter="", title="", position=0, duration=0)
