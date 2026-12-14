"""本机学期名单。课程名只负责展示，筛选使用已核实的账号和教学班。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile

from src.video.storage import normalize_courses


def account_key(uid: str) -> str:
    return hashlib.sha256(f"semester:{uid}".encode()).hexdigest() if uid else ""


def cookie_account(cookies):
    ids = {c["value"] for c in cookies if isinstance(c, dict) and c.get("name") in ("_uid", "UID")
           and isinstance(c.get("value"), str) and c["value"].isdigit() and int(c["value"]) > 0}
    return ids.pop() if len(ids) == 1 else ""


def account_id(context):
    return cookie_account(context.cookies("https://mooc1.chaoxing.com/"))


def course_key(row):
    """兼容网页链接、数据库 url 和不带登录参数的本地课程目录。"""
    if not isinstance(row, dict):
        return None
    url = row.get("href") or row.get("url")
    if url:
        normalized = normalize_courses([dict(row, href=url)])
        if not normalized:
            return None
        row = normalized[0]
    ids = tuple(str(row.get(k, "")).strip().lstrip("0") for k in ("course_id", "clazzid"))
    return ids if all(i.isascii() and i.isdigit() for i in ids) else None


def catalog_rows(rows):
    """名单文件不保存教学链接、签名、题目、教师或登录数据。"""
    result = {}
    for row in rows:
        key = course_key(row)
        name = (row.get("name") or "").strip() if key else ""
        if name:
            result[key] = dict(course_id=key[0], clazzid=key[1], name=name)
    return list(result.values())


class SemesterCourses:
    def __init__(self, directory):
        self.path = Path(directory) / "semester_courses.json"
        self.owner = self.label = ""
        self.catalog = []
        self.allowed = frozenset()
        self.error = ""
        self._account = ""
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
            self.owner, self.label = raw["owner"], raw["label"]
            self.catalog = catalog_rows(raw["catalog"])
            self.allowed = frozenset(tuple(k) for k in raw["allowed"])
            if (not isinstance(self.owner, str) or len(self.owner) != 64
                    or not isinstance(self.label, str) or not self.label or not self.allowed
                    or not self.allowed.issubset({course_key(r) for r in self.catalog})):
                raise ValueError("invalid scope")
        except (KeyError, ValueError, OSError, TypeError, AttributeError):
            self.error = "学期课程范围文件异常，请检查 data/semester_courses.json。"
            return
        try:
            data = json.loads(self.path.with_name("auth.json").read_text(encoding="utf-8"))
            self._account = account_key(cookie_account(data["cookies"]))
        except (KeyError, OSError, ValueError, TypeError):
            pass

    @property
    def active(self):
        return bool(not self.error and self.owner and self.owner == self._account)

    @property
    def configured(self):
        return bool(self.owner or self.error)

    @property
    def unavailable(self):
        return bool(self.error or (self.owner and not self._account))

    @property
    def names(self):
        return {row["name"] for row in self.catalog if course_key(row) in self.allowed}

    def accepts(self, row):
        if self.unavailable:
            return False
        return not self.active or course_key(row) in self.allowed

    def filter(self, rows):
        if not self.configured:
            return list(rows)
        result, seen = [], set()
        for row in rows:
            if not self.accepts(row):
                continue
            key = course_key(row)
            if key and key in seen:
                continue
            result.append(row)
            if key:
                seen.add(key)
        return result

    def bind(self, uid, rows):
        """每次同步核对账号。其他账号不套用此名单，未知账号不能回退到全部课程。"""
        if not self.configured:
            return False
        if self.error:
            raise RuntimeError(self.error)
        if not uid:
            raise RuntimeError("无法核实学期名单所属账号，请重新登录。")
        old = self._account
        self._account = account_key(uid)
        if self.active:
            current = catalog_rows(rows)
            if current:
                # 刷新时保留暂时缺失的旧班号，防止网络不完整造成名单缩水。
                updated = catalog_rows([*self.catalog, *current])
                if updated != self.catalog:
                    self._write(updated, self.allowed)
        return old != self._account

    def _write(self, catalog, allowed):
        data = dict(owner=self.owner, label=self.label, catalog=catalog, allowed=sorted(allowed))
        payload = json.dumps(data, ensure_ascii=False, indent=2).encode()
        out = QSaveFile(str(self.path))
        if not out.open(QIODevice.WriteOnly) or out.write(payload) != len(payload) or not out.commit():
            raise OSError(out.errorString())
        self.allowed = frozenset(allowed)
        self.catalog = catalog

    def set_allowed(self, keys):
        if not self.active:
            raise ValueError("当前账号没有可编辑的学期名单。")
        keys = frozenset(keys)
        if not keys or not keys.issubset({course_key(c) for c in self.catalog}):
            raise ValueError("请至少保留一个已同步的教学班。")
        self._write(self.catalog, keys)
