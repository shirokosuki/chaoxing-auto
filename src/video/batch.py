"""从当前班级的持久清单取得批量选择。标题和页签提示只用于显示。"""
from __future__ import annotations

from dataclasses import dataclass
import re

from src.video.chapter_ai import normalize_reply
from src.video.chapter_store import QUIZ_TEXT_VERSION, digest
from src.video.models import NeedsUser

READ_ONLY = {"document", "audio", "reading", "exam", "homework"}
STALE = "所选任务或课程设置已变化，请重新同步后再选择。"


def can_rescan(row):
    """旧版可能把章节测验当成作业。重新识别只接受有原始编号的记录。"""
    return (row.get("kind") == "other"
            and row.get("task_type") in (None, "", "other", "unknown", "homework")
            and all(isinstance(row.get(k), str) and row[k].strip() for k in ("section_id", "item_id")))


def pending_without_duplicates(pending, tasks):
    """中断时章节草稿可能先于连播清单落盘。相同入口以章节任务状态为准。"""
    typed = {(row["section_id"], row["item_id"]) for row in tasks
             if row.get("type") in ("quiz", "discussion") and row.get("section_id") and row.get("item_id")}
    # 讨论已落盘后，旧版本可能再写回上一份连播清单。只接受先前核实过的完整一对。
    for task in tasks:
        aliases = task.get("recovered_aliases")
        section = task.get("section_id")
        if (task.get("type") != "discussion" or not task.get("bbs_optional") or not section
                or not isinstance(aliases, list) or len(aliases) != 2 or aliases[0] == aliases[1]
                or not all(isinstance(a, str) and a for a in aliases)):
            continue
        pair = [r for r in pending if r.get("section_id") == section and r.get("item_id") in aliases]
        if (len(pair) == 2 and pair[0]["item_id"] != pair[1]["item_id"]
                and all(is_legacy_unknown(r) and (section, r["item_id"]) not in typed for r in pair)):
            pending = [r for r in pending if r not in pair]
    return [row for row in pending if not (
        row.get("kind") == "other" and row.get("task_type") not in ("video", "ordinary")
        and not row.get("ordinary") and not row.get("counted")
        and (row.get("section_id"), row.get("item_id")) in typed)]


def is_legacy_unknown(row):
    return (row.get("kind") == "unknown" and not row.get("counted") and not row.get("ordinary")
            and row.get("task_type") in (None, "", "unknown"))


def legacy_hint(row):
    """1.2.3 只保存了小节、标题和带页签的摘要。不能据此授权交卷或发帖。"""
    name = f"{row.get('chapter', '')} {row.get('title', '')}"
    for pattern, label in ((r"考试|作业", "疑似考试或作业"), (r"讨论|话题", "疑似章节讨论"),
                           (r"测验|测试|习题|练习|自测", "疑似章节测验"),
                           (r"文档|课件|\.pdf\b|\.pptx?\b", "疑似文档")):
        if re.search(pattern, name, re.I):
            return label
    tab = re.match(r"^dct([1-9]\d{0,2}):", str(row.get("item_id", "")))
    return f"第 {tab[1]} 页签 · 待识别" if tab else "待识别"


@dataclass(frozen=True)
class Selection:
    action: str
    section: str
    item: str
    key: str = ""
    kind: str = ""
    state: str = ""
    revision: str = ""
    answers: tuple = ()


def prepare_task(req, store, options):
    """单项和批量共用同一份校验，固定标识、状态、草稿版本和手动确认内容。"""
    key, action = req.get("key"), req.get("action")
    if not isinstance(key, str) or not key.strip() or action not in ("retry", "confirm", "verify"):
        raise NeedsUser(STALE)
    row = store.detail(key)
    kind, state = row.get("type"), row.get("state")
    section, item = row.get("section_id"), row.get("item_id")
    if (row.get("key") != key or kind not in ("quiz", "discussion")
            or not all(isinstance(v, str) and v.strip() for v in (section, item))
            or req.get("state") != state or req.get("type") != kind):
        raise NeedsUser(STALE)
    revision = row.get("revision", "")
    if req.get("revision") and req["revision"] != revision:
        raise NeedsUser(STALE)
    if action == "verify":
        if state != "unknown":
            raise NeedsUser(STALE)
    else:
        stored = store.options()
        if not stored[kind] or options.get(kind) is not True:
            raise NeedsUser(STALE)
        if action == "retry" and state not in ("pending", "off") and not (
                state == "confirm" and stored["auto_submit"] and options.get("auto_submit") is True):
            raise NeedsUser(STALE)
    answers = req.get("answers")
    if action != "confirm" and answers:
        raise NeedsUser(STALE)
    if state == "confirm":
        if not revision:
            raise NeedsUser(STALE)
        if kind == "discussion":
            if (not row.get("topic") or not row.get("target") or not normalize_reply(row.get("text"))
                    or digest(row["target"], row["topic"]) != revision):
                raise NeedsUser(STALE)
        elif row.get("text_version") != QUIZ_TEXT_VERSION or not row.get("questions"):
            raise NeedsUser(STALE)
    if action == "confirm":
        if (state != "confirm" or req.get("revision") != revision
                or not isinstance(answers, dict) or not answers):
            raise NeedsUser(STALE)
        if kind == "discussion":
            if set(answers) != {"text"} or not normalize_reply(answers["text"]):
                raise NeedsUser(STALE)
        else:
            ids = {q["id"] for q in row["questions"]}
            if (len(ids) != len(row["questions"]) or ids != set(answers)
                    or any(not isinstance(v, str) or not v.strip() for v in answers.values())):
                raise NeedsUser(STALE)
    return Selection(action, section, item, key, kind, state, revision, tuple(sorted((answers or {}).items())))


def prepare_batch(requests, issues, store, options):
    """点击按钮和工作线程启动时分别校验。仅接收清单内的任务，不接受链接或位置序号。"""
    result = {}
    for req in requests:
        if not isinstance(req, dict):
            raise NeedsUser(STALE)
        action = req.get("action")
        if action in ("legacy", "replay", "rescan"):
            section, item = req.get("section_id"), req.get("item_id")
            if not isinstance(section, str) or not section.strip() or not isinstance(item, str):
                raise NeedsUser(STALE)
            row = issues.get((section, item))
            if not row:
                raise NeedsUser(STALE)
            if action == "rescan":
                if not can_rescan(row):
                    raise NeedsUser(STALE)
            elif action == "legacy":
                if not item.strip() or row["kind"] != "other" or row.get("task_type") in READ_ONLY:
                    raise NeedsUser(STALE)
            elif row["kind"] not in ("unknown", "manual", "failed") or (not item and row["kind"] != "unknown"):
                raise NeedsUser(STALE)
            entry = Selection(action, section, item, kind=row.get("task_type", ""))
        else:
            entry = prepare_task(req, store, options)
        previous = result.setdefault((entry.section, entry.item), entry)
        if previous != entry:
            raise NeedsUser(STALE)
    if not result:
        raise NeedsUser("请先勾选需要处理的任务。")
    actions = {entry.action for entry in result.values()}
    if "rescan" in actions and len(actions) > 1:
        raise NeedsUser("重新识别不能与播放或答题同时进行。")
    return tuple(result.values())


def find_item(items, key):
    """跨版本只认可唯一的任务键，绝不按同名、同一页签或第几项猜测。"""
    candidates = [v for v in items if key and key in (v.key, v.legacy_key)]
    if len(candidates) != 1:
        raise NeedsUser("原任务未找到或编号重复，已保留记录，请重新核实。")
    return candidates[0]
