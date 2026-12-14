"""按账号、课程和班级隔离连播进度，不使用课程名称或临时链接作为存储键。"""
from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import parse_qsl, urljoin, urlsplit

from src.db.db import Database


_COURSES_URL = "https://mooc2-ans.chaoxing.com/visit/interaction"
_SCOPE = re.compile(r"[0-9a-f]{64}")


def _number(value) -> str:
    text = str(value).strip()
    return text.lstrip("0") if text.isascii() and text.isdecimal() else ""


def _course_link(href: str) -> tuple[str, str, str] | None:
    """只接受能从学习通链接唯一确定课程和班级的条目。"""
    if not isinstance(href, str) or not href.strip() or "\\" in href:
        return None
    try:
        url = urljoin(_COURSES_URL, href.strip().replace("&amp;", "&"))
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (parts.scheme != "https" or parts.username is not None
                or parts.port not in (None, 443)
                or not re.fullmatch(r"(?:[a-z0-9-]+\.)*chaoxing\.com", host)):
            return None
        values = parse_qsl(parts.query, keep_blank_values=True)
    except ValueError:
        return None
    course_ids = {_number(v) for k, v in values if k.lower() == "courseid"}
    classes = {_number(v) for k, v in values if k.lower() in ("clazzid", "classid")}
    if len(course_ids) != 1 or len(classes) != 1 or "" in course_ids or "" in classes:
        return None
    return url, course_ids.pop(), classes.pop()


def normalize_courses(courses: list[dict]) -> list[dict]:
    """保留同名班级和原有字段，不改变作业模块使用的课程数据。"""
    result = []
    seen = set()
    for course in courses:
        if not isinstance(course, dict):
            continue
        link = _course_link(course.get("href"))
        if link is None:
            continue
        url, course_id, clazzid = link
        if ((course.get("course_id") and _number(course["course_id"]) != course_id)
                or (course.get("clazzid") and _number(course["clazzid"]) != clazzid)):
            continue
        key = course_id, clazzid
        if key not in seen:
            result.append(dict(course, href=url, course_id=course_id, clazzid=clazzid))
            seen.add(key)
    return result


def make_scope(account: str, course: dict) -> str:
    """由调用方提供已核验的账号标识。缺少任一标识时禁用本地恢复。"""
    if not isinstance(account, str) or not account.strip() or not isinstance(course, dict):
        return ""
    course_id = _number(course.get("course_id"))
    clazzid = _number(course.get("clazzid"))
    if not course_id or not clazzid:
        return ""
    if course.get("href"):
        link = _course_link(course["href"])
        if link is None or link[1:] != (course_id, clazzid):
            return ""
    key = json.dumps([account.strip(), course_id, clazzid], separators=(",", ":"))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


class VideoStore:
    def __init__(self, db: Database):
        self.db = db

    def load(self, scope: str) -> dict:
        if not isinstance(scope, str) or not _SCOPE.fullmatch(scope):
            return {}
        raw = self.db.read_video_progress(scope)
        if raw is None:
            return {}
        try:
            state = json.loads(raw)
        except (ValueError, RecursionError):
            return {}
        return state if isinstance(state, dict) else {}

    def save(self, scope: str, state: dict) -> None:
        if not isinstance(scope, str) or not _SCOPE.fullmatch(scope):
            raise ValueError("无法确认账号、课程和班级，未保存连播进度。")
        if not isinstance(state, dict):
            raise TypeError("连播进度必须是字典。")
        raw = json.dumps(state, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        self.db.write_video_progress(scope, raw)
