# -*- coding: utf-8 -*-
"""SQLite 数据持久化：课程/作业/题目(去重缓存)/答案库/日志 表与 CRUD。

Phase 3.1~3.3 合一实现（单一 Database 类）：
- 表结构：courses / assignments / questions / answers / logs
- 题目缓存去重：按 (type_code, stem, options) 的 md5 作为唯一 hash
- 答案库 CRUD：按题目 hash 查询命中最新答案
"""
import json
import hashlib
import sqlite3
import threading
from contextlib import closing
from uuid import uuid4
from pathlib import Path
from typing import Optional, List, Dict

from src.core.fetcher import Question
from src.utils.paths import DB_PATH


SCHEMA = """
CREATE TABLE IF NOT EXISTS courses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    url TEXT DEFAULT '',
    raw TEXT,
    created_at TEXT DEFAULT (datetime('now', 'localtime')),
    UNIQUE(name, url)
);
CREATE TABLE IF NOT EXISTS assignments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id INTEGER NOT NULL REFERENCES courses(id),
    title TEXT NOT NULL,
    status TEXT DEFAULT '',
    relation_id TEXT DEFAULT '',
    raw TEXT,
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    qid TEXT DEFAULT '',
    hash TEXT NOT NULL UNIQUE,
    type_name TEXT DEFAULT '',
    type_code TEXT DEFAULT '',
    stem TEXT DEFAULT '',
    options TEXT DEFAULT '[]',
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS answers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    question_hash TEXT NOT NULL,
    answer TEXT NOT NULL,
    provider TEXT DEFAULT '',
    model TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_answers_hash ON answers(question_hash);
CREATE INDEX IF NOT EXISTS idx_assignments_course ON assignments(course_id);
CREATE TABLE IF NOT EXISTS logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    level TEXT DEFAULT 'INFO',
    message TEXT NOT NULL,
    created_at TEXT DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS video_progress (
    scope TEXT PRIMARY KEY NOT NULL,
    state TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chapter_preferences (
    scope TEXT PRIMARY KEY NOT NULL, settings TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chapter_tasks (
    scope TEXT NOT NULL, task TEXT NOT NULL, detail TEXT NOT NULL,
    PRIMARY KEY(scope, task)
);
CREATE TABLE IF NOT EXISTS chapter_drafts (
    scope TEXT NOT NULL, task TEXT NOT NULL, revision TEXT NOT NULL, content TEXT NOT NULL,
    PRIMARY KEY(scope, task, revision)
);
CREATE TABLE IF NOT EXISTS chapter_sends (
    scope TEXT NOT NULL, kind TEXT NOT NULL, target TEXT NOT NULL,
    task TEXT NOT NULL, revision TEXT NOT NULL, result TEXT NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY(scope, kind, target)
);
"""


def question_hash(q: Question) -> str:
    """题目内容指纹：题型码 + 题干 + 选项 JSON 的 md5。"""
    payload = "\x1f".join([
        q.type_code or "",
        q.stem or "",
        json.dumps(q.options or [], ensure_ascii=False),
    ])
    return hashlib.md5(payload.encode("utf-8")).hexdigest()


def _row(d) -> Dict:
    return dict(d) if d is not None else None


class Database:
    def __init__(self, db_path: str = str(DB_PATH)):
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self._lock:
            tables = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if tables and "chapter_sends" not in tables and self.db_path != ":memory:":
                backup = Path(self.db_path + ".pre-1.3.0.bak")
                if backup.exists():
                    backup = backup.with_name(backup.name + "." + uuid4().hex)
                with closing(sqlite3.connect(backup)) as destination:
                    self.conn.backup(destination)
            self.conn.executescript(SCHEMA)
            self.conn.commit()

    def close(self):
        with self._lock:
            self.conn.close()

    # ---------------- 题目缓存与去重 (3.2) ----------------
    def upsert_question(self, q: Question) -> int:
        """按内容 hash 去重：已存在返回其 id，否则插入并返回新 id。"""
        h = question_hash(q)
        with self._lock:
            row = self.conn.execute("SELECT id FROM questions WHERE hash=?", (h,)).fetchone()
            if row:
                return row["id"]
            cur = self.conn.execute(
                "INSERT INTO questions(qid, hash, type_name, type_code, stem, options) "
                "VALUES(?,?,?,?,?,?)",
                (q.id, h, q.type_name, q.type_code, q.stem,
                 json.dumps(q.options or [], ensure_ascii=False)),
            )
            self.conn.commit()
            return cur.lastrowid

    def get_question_by_hash(self, h: str) -> Optional[Dict]:
        with self._lock:
            return _row(self.conn.execute(
                "SELECT * FROM questions WHERE hash=?", (h,)).fetchone())

    def get_question(self, q: Question) -> Optional[Dict]:
        return self.get_question_by_hash(question_hash(q))

    def list_questions(self) -> List[Dict]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM questions ORDER BY id").fetchall()
            return [_row(r) for r in rows]

    # ---------------- 答案库 CRUD (3.3) ----------------
    def save_answer(self, q: Question, answer: str, provider: str = "", model: str = "") -> int:
        h = question_hash(q)
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO answers(question_hash, answer, provider, model) VALUES(?,?,?,?)",
                (h, answer, provider, model),
            )
            self.conn.commit()
            return cur.lastrowid

    def get_answer(self, q: Question) -> Optional[str]:
        """按题目 hash 取最新一条答案。"""
        h = question_hash(q)
        with self._lock:
            row = self.conn.execute(
                "SELECT answer FROM answers WHERE question_hash=? ORDER BY id DESC LIMIT 1",
                (h,)).fetchone()
            return row["answer"] if row else None

    def get_answer_row(self, q: Question) -> Optional[Dict]:
        """取最新一条答案的完整记录（含 provider/model）。"""
        h = question_hash(q)
        with self._lock:
            return _row(self.conn.execute(
                "SELECT * FROM answers WHERE question_hash=? ORDER BY id DESC LIMIT 1",
                (h,)).fetchone())

    def list_answers(self) -> List[Dict]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM answers ORDER BY id").fetchall()
            return [_row(r) for r in rows]

    def list_answer_history(self, query: str = "", limit: int = 40, offset: int = 0) -> List[Dict]:
        """以答案为主表，兼容旧版本没有保存题目的记录，支持按字面内容检索。"""
        sql = """
            SELECT a.id, a.created_at, a.provider, a.model, a.answer,
                   q.type_name, q.stem, q.options
            FROM answers a LEFT JOIN questions q ON q.hash = a.question_hash
        """
        params = []
        query = query.strip()
        if query:
            sql += """ WHERE instr(lower(q.stem), lower(?)) > 0
                          OR instr(lower(a.answer), lower(?)) > 0
                          OR instr(lower(a.model), lower(?)) > 0 """
            params.extend([query] * 3)
        sql += " ORDER BY a.id DESC LIMIT ? OFFSET ?"
        with self._lock:
            rows = self.conn.execute(sql, [*params, limit, offset]).fetchall()
            return [_row(row) for row in rows]

    def update_answer(self, answer_id: int, new_answer: str) -> bool:
        with self._lock:
            cur = self.conn.execute(
                "UPDATE answers SET answer=? WHERE id=?", (new_answer, answer_id))
            self.conn.commit()
            return cur.rowcount > 0

    def delete_answer(self, answer_id: int) -> bool:
        with self._lock:
            cur = self.conn.execute("DELETE FROM answers WHERE id=?", (answer_id,))
            self.conn.commit()
            return cur.rowcount > 0

    # ---------------- 课程 / 作业 ----------------
    def save_course(self, name: str, url: str = "", raw=None) -> int:
        raw_s = json.dumps(raw, ensure_ascii=False) if raw is not None else None
        with self._lock:
            row = self.conn.execute(
                "SELECT id FROM courses WHERE name=? AND url=?", (name, url)).fetchone()
            if row:
                return row["id"]
            cur = self.conn.execute(
                "INSERT INTO courses(name, url, raw) VALUES(?,?,?)", (name, url, raw_s))
            self.conn.commit()
            return cur.lastrowid

    def list_courses(self) -> List[Dict]:
        with self._lock:
            rows = self.conn.execute("SELECT * FROM courses ORDER BY id").fetchall()
            return [_row(r) for r in rows]

    def save_assignment(self, course_id: int, title: str, status: str = "",
                        relation_id: str = "", raw=None) -> int:
        raw_s = json.dumps(raw, ensure_ascii=False) if raw is not None else None
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO assignments(course_id, title, status, relation_id, raw) "
                "VALUES(?,?,?,?,?)",
                (course_id, title, status, relation_id, raw_s))
            self.conn.commit()
            return cur.lastrowid

    def list_assignments(self, course_id: Optional[int] = None) -> List[Dict]:
        with self._lock:
            if course_id is None:
                rows = self.conn.execute("SELECT * FROM assignments ORDER BY id").fetchall()
            else:
                rows = self.conn.execute(
                    "SELECT * FROM assignments WHERE course_id=? ORDER BY id", (course_id,)).fetchall()
            return [_row(r) for r in rows]

    # ---------------- 视频连播 ----------------
    def read_video_progress(self, scope: str) -> Optional[str]:
        with self._lock:
            row = self.conn.execute(
                "SELECT state FROM video_progress WHERE scope = ?", (scope,)).fetchone()
            return row["state"] if row else None

    def write_video_progress(self, scope: str, state: str) -> None:
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT INTO video_progress(scope, state) VALUES (?, ?) "
                "ON CONFLICT(scope) DO UPDATE SET state = excluded.state", (scope, state))

    # ---------------- 日志 ----------------
    def add_log(self, level: str, message: str) -> int:
        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO logs(level, message) VALUES(?,?)", (level, message))
            self.conn.commit()
            return cur.lastrowid

    def list_logs(self, limit: int = 100) -> List[Dict]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT * FROM logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [_row(r) for r in rows]
