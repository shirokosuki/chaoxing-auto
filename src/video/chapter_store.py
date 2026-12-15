"""章节任务记录。游标、历史草稿、发送凭据各自独立，重扫不清空。"""
import json
import re
from hashlib import sha256

from src.video.models import NeedsUser, QuizUncertain

FEATURES = ("popup", "quiz", "discussion", "auto_submit")
SUMMARY = ("key", "chapter", "title", "type", "state", "reason", "section_id", "item_id")
RECEIPTS = ("submitted", "graded", "passed", "replied")
QUIZ_TEXT_VERSION = 2


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(*parts):
    return sha256(encode(parts).encode()).hexdigest()


def settings(values):
    return {k: values.get(k) is True for k in FEATURES}


class PopupHistory:
    """同一段视频再遇相同弹题也要保留上次发送凭据，仅保存摘要。"""
    def __init__(self, store):
        self.store = store

    def __contains__(self, stamp):
        return bool(self.store.receipt("popup", digest(stamp)))

    def add(self, stamp):
        with self.store.db._lock, self.store.db.conn as con:
            placed = con.execute(
                "INSERT OR IGNORE INTO chapter_sends(scope,kind,target,task,revision,result) "
                "VALUES (?,'popup',?,?,?,'attempted')",
                (self.store.scope, digest(stamp), digest(stamp[0]), digest(stamp[1])))
            if not placed.rowcount:
                raise QuizUncertain("该弹题已有发送记录，未重复提交。")


class ChapterStore:
    def __init__(self, db, scope):
        if not re.fullmatch("[a-f0-9]{64}", scope or ""):
            raise NeedsUser("请重新同步课程，核实账号与班级。")
        self.db, self.scope = db, scope

    def _read(self, sql, *args):
        with self.db._lock:
            row = self.db.conn.execute(sql, (self.scope, *args)).fetchone()
        return json.loads(row[0]) if row else {}

    def options(self):
        return settings(self._read("SELECT settings FROM chapter_preferences WHERE scope=?"))

    def save_options(self, values):
        with self.db._lock, self.db.conn as con:
            con.execute("INSERT OR REPLACE INTO chapter_preferences VALUES (?,?)",
                        (self.scope, encode(settings(values))))

    def migrate_quiz_drafts(self):
        """隔离旧版读题结果，保留原草稿和发送凭据。只迁移本班未核实的测验。"""
        changed = 0
        with self.db._lock, self.db.conn as con:
            rows = con.execute(
                "SELECT task, detail FROM chapter_tasks WHERE scope=?", (self.scope,)
            ).fetchall()
            for key, raw in rows:
                row = json.loads(raw)
                if (row.get("type") != "quiz" or row.get("text_version", 0) >= QUIZ_TEXT_VERSION
                        or row.get("needs_reread")
                        or row.get("state") not in ("pending", "confirm", "unknown", "submitted")):
                    continue
                sent = self.receipt("quiz", row.get("target"))
                if sent in ("graded", "passed"):
                    row.update(state=sent, reason="平台已确认测验结果。")
                elif sent or row["state"] == "submitted":
                    row.update(state="unknown", reason="旧版提交结果待核实，请先复查学习通状态。")
                else:
                    row.update(state="pending", reason="旧版答案已隔离，勾选后重新读取题目并作答。")
                row["needs_reread"] = True
                con.execute("UPDATE chapter_tasks SET detail=? WHERE scope=? AND task=? AND detail=?",
                            (encode(row), self.scope, key, raw))
                changed += 1
        return changed

    def migrate_unsent_discussions(self):
        """1.3.5 读取选做讨论失败时尚未调用模型。只恢复未生成草稿、未尝试发表的记录。"""
        reasons = ("无法核实平台状态，请稍后复查。", "无法核实当前状态，请稍后复查。")
        changed = 0
        with self.db._lock, self.db.conn as con:
            rows = con.execute(
                "SELECT task, detail FROM chapter_tasks WHERE scope=?", (self.scope,)
            ).fetchall()
            for key, raw in rows:
                row = json.loads(raw)
                target = row.get("target")
                if (row.get("type") != "discussion" or row.get("bbs_optional") is not True
                        or row.get("state") != "unknown" or row.get("reason") not in reasons
                        or row.get("revision") or row.get("text") or row.get("bbs_retry_restored")
                        or not row.get("section_id") or not row.get("item_id")
                        or not isinstance(target, str) or not target.strip()
                        or row.get("key") != key or digest("discussion", target) != key):
                    continue
                row.update(state="pending", bbs_retry_restored=True,
                           reason="上次未能读完讨论，未发表。可重新勾选处理。")
                # 旧窗口可能同时写入草稿或发送凭据。将检查与更新放在同一条语句里。
                changed += con.execute(
                    "UPDATE chapter_tasks SET detail=? WHERE scope=? AND task=? AND detail=? "
                    "AND NOT EXISTS (SELECT 1 FROM chapter_drafts WHERE scope=? AND task=?) "
                    "AND NOT EXISTS (SELECT 1 FROM chapter_sends WHERE scope=? "
                    "AND (task=? OR (kind='discussion' AND target=?)))",
                    (encode(row), self.scope, key, raw, self.scope, key, self.scope, key, target)
                ).rowcount
        return changed

    def summaries(self):
        with self.db._lock:
            rows = self.db.conn.execute(
                "SELECT detail FROM chapter_tasks WHERE scope=? ORDER BY rowid", (self.scope,)
            ).fetchall()
        result = []
        for (raw,) in rows:
            item = json.loads(raw)
            summary = {k: item.get(k, "") for k in SUMMARY}
            if item.get("bbs_optional") is True:
                summary["bbs_optional"] = True
                if item.get("recovered_aliases"):
                    summary["recovered_aliases"] = item["recovered_aliases"]
            result.append(summary)
        return result

    def detail(self, key):
        row = self._read("SELECT detail FROM chapter_tasks WHERE scope=? AND task=?", key)
        if row.get("type") == "quiz" and row.get("text_version", 0) < QUIZ_TEXT_VERSION:
            row.pop("questions", None)
            return row
        if row.get("revision"):
            row.update(self.draft(key, row["revision"]))
        return row

    def draft(self, key, revision):
        data = self._read(
            "SELECT content FROM chapter_drafts WHERE scope=? AND task=? AND revision=?", key, revision)
        if "questions" in data and data.get("text_version", 0) < QUIZ_TEXT_VERSION:
            return {}
        return data

    def receipt(self, kind, target):
        if not target:
            return ""
        with self.db._lock:
            row = self.db.conn.execute(
                "SELECT result FROM chapter_sends WHERE scope=? AND kind=? AND target=?",
                (self.scope, kind, target)).fetchone()
        return row[0] if row else ""

    def save(self, row, *, reserve=False, verified_open=False):
        """先提交 unknown 凭据和草稿，只有成功取得唯一凭据的线程能点击。"""
        key, kind, target = row["key"], row["type"], row.get("target", "")
        revision = row.get("revision", "")
        meta = {k: v for k, v in row.items() if k not in ("questions", "text")}
        draft = {k: row[k] for k in ("questions", "text") if k in row}
        if "questions" in draft:
            draft["text_version"] = row.get("text_version", 0)
        with self.db._lock, self.db.conn as con:
            if verified_open:
                # 独立复查确认未提交后，撤销同一次发送的保留位。不能清除其他任务、
                # 更新过的记录或已经确认的新版提交。状态和凭据在同一个事务中更改。
                before = self._read("SELECT detail FROM chapter_tasks WHERE scope=? AND task=?", key)
                if (reserve or not target or kind != "quiz" or row["state"] != "pending"
                        or before.get("state") != "unknown" or before.get("target") != target
                        or before.get("attempt") != row.get("attempt")
                        or before.get("revision", "") != revision):
                    raise NeedsUser("核实期间测验记录已变化，请重新核实。")
                con.execute("DELETE FROM chapter_sends WHERE scope=? AND kind=? AND target=? "
                            "AND task=? AND revision=? AND (result='unknown' OR "
                            "(result='submitted' AND ?))",
                            (self.scope, kind, target, key, revision, bool(before.get("needs_reread"))))
                if self.receipt(kind, target):
                    raise NeedsUser("提交凭据与本次核实不匹配，未重置记录。")
            if reserve:
                if not target or not revision or row["state"] != "unknown":
                    raise NeedsUser("无法确认提交目标，已保留草稿。")
                inserted = con.execute(
                    "INSERT INTO chapter_sends(scope,kind,target,task,revision,result) "
                    "VALUES (?,?,?,?,?,'unknown') ON CONFLICT(scope,kind,target) DO NOTHING",
                    (self.scope, kind, target, key, revision))
                if not inserted.rowcount:
                    raise NeedsUser("已有发送记录，请复查结果。")
            elif target and row["state"] in RECEIPTS:
                con.execute(
                    "UPDATE chapter_sends SET result=? WHERE scope=? AND kind=? AND target=?",
                    (row["state"], self.scope, kind, target))
            if revision and draft:
                con.execute("INSERT OR REPLACE INTO chapter_drafts VALUES (?,?,?,?)",
                            (self.scope, key, revision, encode(draft)))
            con.execute("INSERT INTO chapter_tasks VALUES (?,?,?) ON CONFLICT(scope,task) "
                        "DO UPDATE SET detail=excluded.detail", (self.scope, key, encode(meta)))
