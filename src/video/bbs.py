"""章节内嵌讨论卡片的地址与归属。附件编号并不是话题编号。"""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlsplit

from src.video.models import task_resource


def _location(url, course):
    try:
        parts = urlsplit(url)
        if (parts.scheme != "https" or parts.username is not None or parts.port not in (None, 443)
                or not re.fullmatch(r"(?:[a-z0-9-]+\.)*chaoxing\.com", parts.hostname or "")):
            return None
        params = {}
        for key, value in parse_qsl(parts.query, keep_blank_values=True):
            key = key.lower()
            key = {"classid": "clazzid", "chapterid": "knowledgeid"}.get(key, key)
            if params.setdefault(key, value) != value:
                return None
    except ValueError:
        return None
    if any(not course.get(field) or params.get(key) != str(course[field])
           for key, field in (("courseid", "course_id"), ("clazzid", "clazzid"))):
        return None
    return parts.path, params


def bbs_resource(url: str, course: dict) -> str:
    """只有选定教学班的唯一话题详情页可用于核对回复。"""
    location = _location(url, course)
    if not location:
        return ""
    match = re.fullmatch(r"/course/topic/v3/bbs/([a-fA-F0-9]{32}/[a-fA-F0-9]{32})/replysList", location[0])
    return task_resource("discussion", "bbs:" + match[1]) if match else ""


def chapter_card(url, course, section, mid):
    location = _location(url, course)
    if not location:
        return None
    path, params = location
    if (not path.endswith("/bbscircle/chapter") or params.get("knowledgeid") != section
            or not mid or params.get("mtopicid") != mid):
        return None
    return params
