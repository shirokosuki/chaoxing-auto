"""一次课程连播。播放器自然结束、平台达标和目录完整性是三个不同的信号。"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from time import monotonic, sleep

from src.video.batch import (READ_ONLY, STALE, can_rescan, find_item, is_legacy_unknown,
                             pending_without_duplicates, prepare_task)
from src.video.chapter_store import digest
from src.video.models import Blocked, NeedsUser, QuizUncertain, VideoQuiz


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
                 timing=Timing(), clock=monotonic, wait=sleep, *, tasks=None, popup_enabled=False, log=None):
        self.web = browser
        self.log = log or (lambda level, message: None)
        self.store, self.emit, self.scope = store, emit, scope
        self.checkpoint, self.interrupt = checkpoint, interrupt
        self.timing, self.clock, self.wait = timing, clock, wait
        saved = store.load(scope)
        self.records = saved.get("records", {})
        self.cursor = saved.get("cursor", [])
        self.index = {}
        self.tasks, self.popup_enabled = tasks, popup_enabled
        self.ordinary_completed = set(saved.get("ordinary_completed", []))
        self.ordinary_seen = set(saved.get("ordinary_seen", []))
        self.ordinary_attempts = set()
        self.issues = {(row["section_id"], row["item_id"]): row
                       for row in saved.get("pending", [])
                       if isinstance(row, dict) and "section_id" in row and "item_id" in row}
        self.scanned = set()
        self.incomplete = False
        self.complete = False
        self.playing = False
        self._waiting_quiz = False
        self.last_saved = self.last_motion = self.clock()
        self.snapshot = dict(scope=scope, status="读取章节", message="", chapter="", title="",
                             position=0, duration=0, paused=False, finished=False)
        # 只在用户单独重播时沿用上次的全课统计和续播位置。
        self._previous = {k: saved.get(k, self.snapshot[k])
                          for k in ("chapter", "title", "position", "duration", "finished")}
        self._previous.update(done=saved.get("done", 0), total=saved.get("total", 0),
                              complete_scan=saved.get("complete_scan", False))
        self._selective = False

    def log_video(self, level, message):
        # 仅用于视频。章节任务的标题可能就是完整的讨论题干。
        chapter, title = self.snapshot["chapter"], self.snapshot["title"]
        position = int(seconds(self.snapshot["position"]))
        when = f"{position // 60:02d}:{position % 60:02d}" if position else ""
        self.log(level, " · ".join(p for p in (chapter, title, when, message) if p))

    def publish(self, status=None, message="", *, save=True, **changes):
        if self._selective:
            done, total = self._previous["done"], self._previous["total"]
            complete = self._previous["complete_scan"] and not self.incomplete
            pending = list(self.issues.values())
        else:
            done, total = sum(v is True for v in self.index.values()), len(self.index)
            complete = self.complete and not self.incomplete
            pending = [dict(row, counted=key in self.index) for key, row in self.issues.items()]
        tasks = self.tasks.rows if self.tasks else []
        if tasks and pending:
            pending = pending_without_duplicates(pending, tasks)
        self.snapshot.update(changes, status=status or self.snapshot["status"], message=message,
                             done=done, total=total, pending=pending, complete_scan=complete,
                             ordinary_total=len(self.ordinary_seen),
                             ordinary_done=len(self.ordinary_completed & self.ordinary_seen),
                             tasks=tasks)
        if save:
            state = dict(self.snapshot, records=self.records, cursor=self.cursor,
                         ordinary_completed=sorted(self.ordinary_completed),
                         ordinary_seen=sorted(self.ordinary_seen))
            state.pop("tasks")
            if self._selective:
                # 重播中途退出或故障时也不能把常规连播断点改到另一个小节。
                state.update(self._previous)
                state.update(paused=False, complete_scan=complete)
            self.store.save(self.scope, state)
            self.last_saved = self.clock()
        self.emit(self.snapshot.copy())

    def report_pause(self, reason):
        if self.playing or self._waiting_quiz:
            self.web.pause()
            self.log_video("WARN" if reason else "INFO", "已暂停。" + reason)
        else:
            self.log("WARN" if reason else "INFO", "已暂停。" + reason)
        self.publish("已暂停", reason or "已保留当前页面，点击继续播放即可恢复。", paused=True)

    def report_resume(self):
        if self.playing or self._waiting_quiz:
            try:
                if self._waiting_quiz:
                    self.web.resume_after_quiz()
                else:
                    self.web.resume()
            except (VideoQuiz, QuizUncertain) as exc:
                if not self._selective:
                    raise
                self._waiting_quiz = True
                raise Blocked("弹题或答题结果仍在显示，请在播放窗口处理后再继续。") from exc
            self._waiting_quiz = False
            self.log_video("INFO", "已恢复原播放器。")
        else:
            self.log("INFO", "正在恢复任务。")
        self.last_motion = self.clock()
        self.publish("正在恢复", paused=False)

    def _delay(self, duration):
        end = self.clock() + duration
        while self.clock() < end:
            self.checkpoint()
            self.wait(max(0, min(0.25, end - self.clock())))
        self.checkpoint()

    def _call(self, operation, *args, **kwargs):
        while True:
            self.checkpoint()
            try:
                return operation(*args, **kwargs)
            except Blocked as err:
                self.interrupt(str(err))

    def _wait_for_quiz(self, exc):
        if not self._selective:
            raise exc
        reason = ("弹题已有发送记录，助手不会重复提交。" if isinstance(exc, QuizUncertain)
                  else str(exc))
        self._waiting_quiz = True
        try:
            self.interrupt(reason + "请在播放窗口核对并处理提示，再点击「继续播放」。")
            # 只有在原播放器上明确恢复后才能再次轮询，避免中断未生效时空转。
            if self._waiting_quiz:
                raise exc
        finally:
            self._waiting_quiz = False

    def _issue(self, chapter, item, reason, kind):
        key = (chapter.key, item.key if item else "")
        counted = self.issues.get(key, {}).get("counted", False)
        self.issues[key] = dict(section_id=key[0], item_id=key[1],
                                chapter=chapter.title, title=item.title if item else "",
                                reason=reason, kind=kind, counted=counted)
        if item:
            self.issues[key]["task_type"] = item.task_type or item.kind
            if item.kind == "ordinary":
                self.issues[key]["ordinary"] = True
            if kind == "other":
                self.issues[key]["reason"] = ("请在学习通中处理。" if item.task_type in READ_ONLY
                                              else "暂未确认类型，可重新识别。")
        if kind == "unknown":
            self.incomplete = True
        if kind != "other":
            label = "待核实" if kind == "unknown" else "待处理"
            title = item.title if item and item.kind in ("video", "ordinary") else ""
            self.log("WARN", " · ".join(p for p in (chapter.title, title, label, reason) if p))

    def _watch(self, chapter, item, record):
        label = "正在重播" if self._selective else ("正在补播" if record.get("retry") else "正在连播")
        self.log_video("INFO", label)
        try:
            self._call(self.web.play, chapter, item)
        except (VideoQuiz, QuizUncertain) as exc:
            # 续播点可能一打开就显示上次的题。处理后直接读取原播放器，不重开任务。
            self._wait_for_quiz(exc)
        self.playing = True
        prev = None
        started = self.clock()
        self.last_motion = self.clock()
        try:
            while True:
                try:
                    info = self._call(self.web.poll)
                except (VideoQuiz, QuizUncertain) as exc:
                    self._wait_for_quiz(exc)
                    continue
                current = seconds(info.get("position"))
                record["position"] = current
                if self.snapshot["status"] == "处理视频弹题" and (not info.get("paused") or info.get("ended")):
                    self.log_video("INFO", "弹题已关闭，视频已恢复。")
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

    @staticmethod
    def _resource(chapter, item):
        return item.resource or f"local:{chapter.key}:{item.key}"

    def _ordinary(self, chapter, item):
        resource = self._resource(chapter, item)
        self.ordinary_seen.add(resource)
        if resource in self.ordinary_attempts or resource in self.ordinary_completed:
            return
        self.ordinary_attempts.add(resource)
        record = self.records.setdefault(chapter.key, {}).setdefault(item.key, {})
        if record.get("resource") != resource:
            record.clear()
            record.update(resource=resource)
        if record.get("deferred") and not self._selective and not self._recover_popup(record):
            self._issue(chapter, item, record["deferred"], record["kind"])
            return
        if not self._selective:
            self.cursor = [chapter.key, item.key]
        self.publish("普通视频", chapter=chapter.title, title=item.title, position=0, duration=0)
        try:
            self._watch(chapter, item, record)
            self.ordinary_completed.add(resource)
            self.log_video("INFO", "普通视频已在本机播完。")
            record.clear()
        except NeedsUser as exc:
            self.web.pause()
            self._defer(chapter, item, record, exc)

    def _recover_popup(self, record):
        return (self.popup_enabled and not record.get("popup_attempted")
                and record.get("kind", "manual") == "manual"
                and "弹题" in record.get("deferred", ""))

    def _defer(self, chapter, item, record, exc):
        kind = "unknown" if isinstance(exc, QuizUncertain) else "manual"
        record.update(deferred=str(exc), kind=kind)
        if self.popup_enabled:
            record["popup_attempted"] = True
        self._issue(chapter, item, str(exc), kind)

    def _video(self, chapter, item):
        key = (chapter.key, item.key)
        record = self.records.setdefault(chapter.key, {}).setdefault(item.key, {})
        if item.passed is True:
            record.clear()
            self.index[key] = True
            return
        recovering = self._recover_popup(record)
        if not self._selective and record.get("deferred") and not recovering:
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
            if recovering and not self._selective:
                if passed is not False:
                    self._issue(chapter, item, "原弹题视频的完成状态无法确认。", "unknown")
                    return
                record["popup_attempted"] = True
                record.pop("deferred", None)
                self.publish("恢复弹题视频")
            while True:
                if self._selective or not record.get("ended"):
                    self._watch(chapter, item, record)
                    if self._selective:
                        record.clear()
                        record["retry"] = True
                    record["ended"] = True
                passed = self._verify(chapter, item)
                if passed is True:
                    self.log_video("INFO", "平台已确认视频达标。")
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
                self.log_video("WARN", "复查后仍未达标，准备补播一次。")
                self.publish("准备补播", "复查后仍未达标，本视频只自动补播一次。")
        except NeedsUser as err:
            self.web.pause()
            self._defer(chapter, item, record, err)

    def _old_bbs_keys(self, chapter, items):
        """可能的旧讨论提示，不能把有歧义的旧键用于操作当前同编号视频。"""
        keys = set()
        for item in items:
            if not item.bbs or item.kind != "discussion":
                continue
            for alias in item.bbs_aliases:
                row = self.issues.get((chapter.key, alias))
                if row and is_legacy_unknown(row):
                    keys.add(alias)
        return keys

    def _recover_bbs(self, chapter, items, old_keys, selected=None):
        """只把同一插入式讨论的两条旧提示合成一个入口。旧键不能用于作答、发帖或播放。"""
        discussions = [i for i in items if i.kind == "discussion"]
        if not self.tasks or len(discussions) != 1 or len(old_keys) != 2:
            return None
        topic = discussions[0]
        aliases = set(topic.bbs_aliases)
        if (not topic.bbs_optional or not topic.key or not topic.resource or len(topic.bbs_aliases) != 2
                or aliases != old_keys or not all(aliases) or topic.key in aliases):
            return None
        old = {(chapter.key, alias) for alias in aliases}
        if selected is not None and old.isdisjoint(selected):
            return None
        current = chapter.key, topic.key
        reserved = aliases | {topic.key}
        if (current in self.issues or tuple(self.cursor) in (old | {current})
                or not reserved.isdisjoint(self.records.get(chapter.key, {}))
                or any(not reserved.isdisjoint((i.key, i.legacy_key, *i.bbs_aliases))
                       for i in items if i is not topic)):
            return None
        identity = digest("discussion", topic.resource)
        for row in self.tasks.rows:
            location = row.get("section_id"), row.get("item_id")
            if location in old or (row.get("key") == identity) != (location == current):
                return None
        # 先保存真实讨论入口，再撤掉旧提示。任一写入中断后仍能从原清单恢复。
        self._call(self.tasks.process, chapter, topic, action="discover", recovered=True)
        for key in old:
            del self.issues[key]
        return topic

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
        old_bbs = self._old_bbs_keys(chapter, items)
        self._recover_bbs(chapter, items, old_bbs)
        current_ids = {item.key for item in items}
        for key, row in list(self.issues.items()):
            if key[0] == chapter.key and key[1] not in current_ids:
                if key[1] and row.get("kind") != "other":
                    self._unresolved(key, "原任务未找到。" + row.get("original_reason", row.get("reason", "")))
                    self.issues[key].setdefault("original_reason", row.get("reason", ""))
                else:
                    self.issues.pop(key)
        queue = []
        forms = []
        seen = set()
        for item in items:
            if item.key in old_bbs:
                self._unresolved((chapter.key, item.key), "旧讨论提示与其他任务编号冲突，未执行。")
                continue
            if not old_bbs.isdisjoint(item.bbs_aliases):
                continue
            if not item.key or item.key in seen:
                self._issue(chapter, None, "任务标识重复或不完整，需核对本节。", "unknown")
                continue
            seen.add(item.key)
            if item.kind == "video":
                self.index[chapter.key, item.key] = item.passed
                queue.append(item)
            elif item.kind == "ordinary":
                self.ordinary_seen.add(self._resource(chapter, item))
                queue.append(item)
            elif item.kind in ("quiz", "discussion") and self.tasks:
                self.issues.pop((chapter.key, item.key), None)
                forms.append(item)
            elif item.kind == "other":
                self.issues.pop((chapter.key, item.key), None)
                if item.passed is not True:
                    self._issue(chapter, item, "", "other")
            else:
                self._issue(chapter, item, "无法确认任务类型或状态", "unknown")
        start = next((i for i, v in enumerate(queue) if v.key == resume_item), 0)
        for item in queue[start:] + queue[:start]:
            self.checkpoint()
            self.issues.pop((chapter.key, item.key), None)
            if item.kind == "ordinary":
                self._ordinary(chapter, item)
            else:
                self._video(chapter, item)
            self.publish("核对本节进度")
        for item in forms:
            self.publish("核对章节任务", title=item.title, position=0, duration=0)
            self._call(self.tasks.process, chapter, item)
            self.publish("核对本节进度")

    def _unresolved(self, key, reason):
        # 定位失败保留用户原来看到的题名和标识，不能用序号或相似标题替代。
        self.issues[key] = dict(self.issues[key], kind="unknown", reason=reason)
        self.log("WARN", f"{self.issues[key].get('chapter', '')} · 重播待核实 · {reason}")
        self.incomplete = True

    def _retry_item(self, chapter, item):
        key = (chapter.key, item.key)
        row = self.issues[key]
        if item.kind == "ordinary":
            self._ordinary(chapter, item)
            if self._resource(chapter, item) in self.ordinary_completed:
                self.issues.pop(key, None)
            return
        if item.kind in ("quiz", "discussion") and self.tasks:
            self.tasks.process(chapter, item, action="discover")
            self.issues.pop(key, None)
            return
        if item.kind == "other":
            if item.passed is True:
                self.issues.pop(key)
            else:
                self._issue(chapter, item, "", "other")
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
        self._retry_items(chapter, keys, items)

    def _retry_items(self, chapter, keys, items):
        by_id = {}
        for item in items:
            if not item.key or item.key in by_id:
                for key in keys:
                    self._unresolved(key, "小节任务标识缺失或重复，无法准确定位。")
                return set()
            by_id[item.key] = item

        old_bbs = self._old_bbs_keys(chapter, items)
        recovered = self._recover_bbs(chapter, items, old_bbs, keys)
        merged = set()
        if recovered:
            merged = keys.intersection((chapter.key, alias) for alias in recovered.bbs_aliases)
            keys = keys - merged
        section_key = (chapter.key, "")
        if section_key in keys:
            # 旧清单只知道小节时，本次仅核实，新增视频留给用户下次明确选择。
            self.issues.pop(section_key)
            self._previous["complete_scan"] = False
            for item in items:
                if item is recovered or (chapter.key, item.key) in self.issues or item.passed is True:
                    continue
                if item.kind == "other":
                    self._issue(chapter, item, "", "other")
                elif item.kind in ("quiz", "discussion") and self.tasks:
                    self.tasks.process(chapter, item, action="discover")
                else:
                    reason = "已定位视频，可勾选重播。" if item.kind in ("video", "ordinary") else "仍无法确认任务类型。"
                    self._issue(chapter, item, reason, "unknown")
        for key in keys:
            if key[1] and key[1] not in by_id:
                self._unresolved(key, "本节未找到原任务，请到学习通核实。")
        for item in items:
            if (chapter.key, item.key) in keys:
                self.checkpoint()
                if item.key in old_bbs:
                    self._unresolved((chapter.key, item.key), "旧讨论提示与其他任务编号冲突，未执行。")
                    continue
                self._retry_item(chapter, item)
                self.publish("核对重播结果")
        return merged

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

    @staticmethod
    def _describe_item(row, item):
        category = item.task_type or item.kind
        reason = ("勾选后可处理。" if category in ("quiz", "discussion") else
                  "未找到明确的章节测验标记，请在学习通中核对。" if category == "homework" else
                  "请在学习通中处理。" if category in READ_ONLY else "暂未确认类型，可重新识别。")
        row.update(task_type=category, reason=reason)
        if item.title and not item.title.startswith("其他任务"):
            row["title"] = item.title
        return category

    def _classify_legacy(self, chapter, items):
        """同节其他旧记录也可刷新分类，只有明确勾选的编号会执行。"""
        for (section, key), row in self.issues.items():
            if section != chapter.key or row["kind"] != "other":
                continue
            try:
                item = find_item(items, key)
            except NeedsUser:
                continue
            if item.kind not in ("video", "ordinary"):
                self._describe_item(row, item)

    def _rescan_item(self, items, entry):
        """只改旧清单的分类。关闭或开启课程 AI 都不进入任何答题、播放或发帖入口。"""
        old = entry.section, entry.item
        row = self.issues.get(old)
        if not row or not can_rescan(row):
            raise NeedsUser(STALE)
        item = find_item(items, entry.item)
        if item.kind in ("ordinary", "video"):
            raise NeedsUser("原编号对应视频，未自动播放，请核对原任务。")
        if item.passed is True:
            self.issues.pop(old)
            return "passed"
        category = self._describe_item(row, item)
        return category if category in ("quiz", "discussion", "homework") else "other"

    def _batch_item(self, chapter, items, entry):
        item = find_item(items, entry.item)
        self.publish("核对所选任务", chapter=chapter.title, title=item.title, position=0, duration=0)
        if entry.action == "legacy":
            old = (entry.section, entry.item)
            row = self.issues.get(old)
            if not row or row["kind"] != "other":
                raise NeedsUser(STALE)
            if entry.kind in ("quiz", "discussion") and item.kind != entry.kind:
                raise NeedsUser("任务类型已变化，请重新核实后再勾选。")
            if item.kind not in ("quiz", "discussion"):
                if item.passed is True:
                    self.issues.pop(old)
                    return "passed"
                if item.kind in ("video", "ordinary"):
                    self.issues.pop(old)
                    self._issue(chapter, item, "已识别为视频，请勾选重播。", "manual")
                return "other"
            # 新识别的测验沿用正常章节策略，不改变已经留给用户的草稿或确认。
            key = digest(item.kind, item.resource or [chapter.key, item.key])
            self._call(self.tasks.process, chapter, item)
            self.issues.pop(old, None)
        else:
            key = entry.key
            request = dict(action=entry.action, key=key, type=entry.kind, state=entry.state,
                           revision=entry.revision, answers=dict(entry.answers))
            if entry.action == "verify" and item.kind != entry.kind:
                raise NeedsUser("已找到原入口，暂未识别到对应的测验或讨论页面。请稍后核实。")
            if (item.kind != entry.kind or item.key != entry.item or chapter.key != entry.section
                    or prepare_task(request, self.tasks.store, self.tasks.options) != entry):
                raise NeedsUser(STALE)
            self._call(self.tasks.process, chapter, item, key=key, action=entry.action,
                       revision=entry.revision, answers=dict(entry.answers))
        return self.tasks.store.detail(key).get("state", "unknown")

    def _batch_error(self, entry, reason):
        key = entry.section, entry.item
        if entry.action == "replay":
            if key in self.issues:
                self._unresolved(key, reason)
            return
        elif entry.action in ("legacy", "rescan"):
            row = self.issues.get(key, {})
            if key in self.issues:
                self.issues[key]["reason"] = reason
        else:
            row = self.tasks.store.detail(entry.key)
            if (row and row["state"] == entry.state and row.get("revision", "") == entry.revision
                    and row["section_id"] == entry.section and row["item_id"] == entry.item):
                self.tasks.store.save(dict(row, reason=reason))
                self.tasks.rows = self.tasks.store.summaries()
        self.log("WARN", f"{row.get('chapter', '')} · 所选任务未处理 · {reason}")

    def _batch_items(self, chapter, entries):
        # 页签切换和多卷加载有时晚于目录高亮。仅在分派任务之前补读一次，不重试提交。
        if any(e.action == "replay" for e in entries):
            return self._call(self.web.items, chapter)
        tabs = {e.item.partition(":")[0] if ":" in e.item else "" for e in entries}
        kwargs = {"tabs_for": tabs} if "" not in tabs else {}
        try:
            items = self._call(self.web.items, chapter, **kwargs)
        except NeedsUser:
            pass
        else:
            keys = {key for i in items for key in (i.key, i.legacy_key) if key}
            if all(e.item in keys for e in entries):
                return items
        self.publish("重新核对本节", "首次读取未找到全部入口，正在复查原任务编号。")
        return self._call(self.web.items, chapter, **kwargs)

    def batch(self, selections):
        """按目录顺序处理所选入口，同一节只读一次，保留常规连播断点。"""
        self._selective = True
        wanted = {}
        for entry in selections:
            wanted.setdefault(entry.section, []).append(entry)
        if not wanted:
            raise NeedsUser("未选中任务。")
        rescan = any(e.action == "rescan" for e in selections)
        if rescan and not all(e.action == "rescan" for e in selections):
            raise NeedsUser("重新识别不能与播放或答题同时进行。")
        results = []
        try:
            self.publish("读取所选章节", "按目录核对任务编号，只处理勾选项。", save=False)
            chapters = self._call(self.web.chapters)
            counts = Counter(c.key for c in chapters)
            for chapter in chapters:
                entries = wanted.pop(chapter.key, None)
                if not entries:
                    continue
                self.publish("识别任务类型", f"已核对 {len(results)}/{len(selections)} 项。",
                             chapter=chapter.title, title="", position=0, duration=0)
                try:
                    if chapter.locked or counts[chapter.key] != 1:
                        raise NeedsUser("章节尚未解锁或编号重复。")
                    items = self._batch_items(chapter, entries)
                except NeedsUser as exc:
                    for entry in entries:
                        self._batch_error(entry, str(exc))
                        results.append("missing")
                    self.publish("已保留未能定位的任务")
                    continue
                if rescan:
                    for entry in entries:
                        self.checkpoint()
                        try:
                            results.append(self._rescan_item(items, entry))
                        except NeedsUser as exc:
                            self._batch_error(entry, str(exc))
                            results.append("missing")
                    self.publish("正在重新识别", f"已核对 {len(results)}/{len(selections)} 项，仅更新本机分类。")
                    continue
                self._classify_legacy(chapter, items)
                replay = {(e.section, e.item) for e in entries if e.action == "replay"}
                if replay:
                    if any(key not in self.issues or self.issues[key]["kind"] == "other" for key in replay):
                        raise NeedsUser(STALE)
                    merged = self._retry_items(chapter, replay, items)
                    if merged:
                        results.append("discussion")
                        if len(merged) > 1:
                            results.append("merged")
                    results.extend("pending" if key in self.issues else "replayed" for key in replay - merged)
                for entry in entries:
                    if entry.action == "replay":
                        continue
                    self.checkpoint()
                    try:
                        results.append(self._batch_item(chapter, items, entry))
                    except NeedsUser as exc:
                        self._batch_error(entry, str(exc))
                        results.append("missing")
                    self.publish("核对所选任务", f"已核对 {len(results)}/{len(selections)} 项。")
            for entries in wanted.values():
                for entry in entries:
                    self._batch_error(entry, "未找到原小节，请重新核实课程目录。")
                    results.append("missing")
        finally:
            self.snapshot.update(self._previous, paused=False)
        counts = Counter(results)
        summary = "，".join(f"{label} {counts[key]}" for key, label in (
            ("quiz", "章节测验"), ("discussion", "章节讨论"), ("merged", "合并重复提示"), ("homework", "保留为作业"),
            ("replayed", "已核对视频"), ("passed", "已达标"), ("submitted", "已提交"),
            ("graded", "已批阅"), ("replied", "已发表"), ("confirm", "待确认"),
            ("pending", "待处理"), ("unknown", "待核实"), ("off", "未开启"),
            ("other", "其他类型"), ("closed", "已关闭"), ("missing", "未定位")
        ) if counts[key])
        if rescan:
            hint = "。可点「只选测验」再处理所选。" if counts["quiz"] else "。未播放或提交。"
            self.publish(f"已重新识别 {len(results)} 项", summary + hint)
        elif all(e.action == "verify" for e in selections):
            verified = sum(counts[s] for s in ("passed", "submitted", "graded", "replied"))
            unresolved = counts["unknown"] + counts["missing"]
            kinds = {e.kind for e in selections}
            label = ("测验已提交" if kinds == {"quiz"} else
                     "讨论已发表" if kinds == {"discussion"} else "已提交或发表")
            title = f"核实完毕 · {label} {verified} 项" if verified else "核实结束"
            if unresolved:
                title += f" · 仍待核实 {unresolved} 项"
            self.publish(title, summary + "。本次仅核实，未重复发送。")
        else:
            title = f"已处理所选 {len(results)} 项"
            if counts["unknown"]:
                title += f" · 待核实 {counts['unknown']} 项"
            elif counts["missing"]:
                title += f" · 未定位 {counts['missing']} 项"
            elif counts["confirm"]:
                title += f" · 待确认 {counts['confirm']} 项"
            self.publish(title, summary)

    def task_action(self, key, selection=None, **request):
        """单项操作仅定位原入口，不播放视频、不执行相邻任务。"""
        self._selective = True
        if selection is None:
            row = self.tasks.store.detail(key)
            request.update(key=key, type=row.get("type"), state=row.get("state"))
            selection = prepare_task(request, self.tasks.store, self.tasks.options)
        if selection.key != key:
            raise NeedsUser(STALE)
        try:
            chapters = [c for c in self._call(self.web.chapters)
                        if c.key == selection.section and not c.locked]
            if len(chapters) != 1:
                raise NeedsUser("找不到原小节，请重新扫描。")
            chapter = chapters[0]
            items = self._batch_items(chapter, [selection])
            state = self._batch_item(chapter, items, selection)
        finally:
            self.snapshot.update(self._previous, paused=False)
        title = {"submitted": "测验已提交", "graded": "测验已批阅", "passed": "任务已达标",
                 "replied": "回复已发表", "confirm": "已保存草稿 · 待确认", "pending": "待处理",
                 "off": "未开启", "closed": "已关闭"}.get(state)
        uncertain = "未确认提交" if selection.kind == "quiz" else "未确认发表"
        self.publish(title or f"待核实 · {uncertain}", self.tasks.store.detail(key).get("reason", ""))

    def run(self):
        self.publish("正在读取章节", save=False)
        chapters = self._call(self.web.chapters)
        if not chapters:
            raise NeedsUser("未读取到章节目录，请检查登录和课程开放情况。")
        self.ordinary_seen.clear()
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
        for key, row in list(self.issues.items()):
            if key[0] not in valid:
                if row.get("kind") == "other":
                    self.issues.pop(key)
                else:
                    self._unresolved(key, "原章节未找到，请核对课程目录。")
        self.records = {k: v for k, v in self.records.items() if k in valid}
        self.cursor = []
        total, done = len(self.index), sum(v is True for v in self.index.values())
        if (total or self.ordinary_seen) and total == done and self.complete and not self.incomplete:
            self.publish("核对章节范围")
            if {c.key for c in self._call(self.web.chapters)} != valid:
                self._issue(chapters[0], None, "章节目录已变化，请重新扫描。", "unknown")
        if self.incomplete or not self.complete:
            label, detail = "仍有待核实项", "未能完整确认全部任务，请查看待核实清单。"
        elif self.ordinary_seen - self.ordinary_completed:
            label, detail = "本轮已结束", "仍有普通视频未播完，请查看待处理清单。"
        elif not total and self.ordinary_seen:
            label, detail = "普通视频已播完", "仅统计本机播放记录，其他任务请查看章节清单。"
        elif not total:
            label, detail = "未发现视频任务点", "本轮没有需要连播的视频。"
        elif total == done:
            label, detail = "视频已全部达标", "已由学习通确认。课程中仍可能有非视频任务。"
        else:
            label, detail = "本轮已结束", f"还有 {total-done} 个视频未达标，请查看待处理清单。"
        self.publish(label, detail, finished=True, chapter="", title="", position=0, duration=0)
