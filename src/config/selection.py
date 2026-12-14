# -*- coding: utf-8 -*-
"""课程与作业选择。作业的执行范围只由课程名和作业标识组成。"""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QIODevice, QObject, QSaveFile, Signal

from src.config.semester import SemesterCourses
from src.utils.paths import SELECTION_PATH


def assignment_key(course_name: str, assignment: dict) -> tuple[str, str]:
    work_id = assignment.get("work_id")
    identifier = str(work_id).strip() if work_id is not None else ""
    return course_name.strip(), identifier or (assignment.get("title") or "").strip()


def _strings(values) -> list[str]:
    if not isinstance(values, list):
        return []
    return [v.strip() for v in values if isinstance(v, str) and v.strip()]


def _keys(data: dict) -> list[tuple[str, str]]:
    values = data.get("assignment_keys")
    if not isinstance(values, list):
        return []
    return [(pair[0].strip(), pair[1].strip()) for pair in values
            if isinstance(pair, list) and len(pair) == 2 and len(_strings(pair)) == 2]


class SelectionStore(QObject):
    changed = Signal()
    semester_changed = Signal()

    def __init__(self, path: str = str(SELECTION_PATH)):
        super().__init__()
        self.path = Path(path)
        self.semester = SemesterCourses(self.path.parent)

    def set_semester_courses(self, keys):
        self.semester.set_allowed(keys)
        self.semester_changed.emit()
        self.changed.emit()

    def _visible_names(self):
        if self.semester.unavailable:
            return set()
        return self.semester.names if self.semester.active else None

    def load(self) -> dict:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except (ValueError, OSError):
                pass
        return {"courses": [], "assignments": []}

    def save(self, data: dict) -> str:
        """原子替换文件，让工作线程只能读到一次完整的选择。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        f = QSaveFile(str(self.path))
        if (not f.open(QIODevice.WriteOnly) or f.write(payload) != len(payload)
                or not f.commit()):
            raise OSError(f.errorString())
        self.changed.emit()
        return str(self.path)

    def selected_courses(self) -> list:
        names = self._visible_names()
        return [name for name in _strings(self.load().get("courses"))
                if names is None or name in names]

    def selected_assignments(self) -> list:
        """为旧版显示接口保留标题。旧数据缺少归属信息，永远不自动恢复勾选。"""
        data = self.load()
        names = self._visible_names()
        labels = _strings(data.get("assignments"))
        if names is None:
            return labels
        return [title for key, title in zip(_keys(data), labels) if key[0] in names]

    def selected_assignment_keys(self) -> list[tuple[str, str]]:
        names = self._visible_names()
        return [key for key in _keys(self.load()) if names is None or key[0] in names]

    def set_courses(self, names) -> None:
        d = self.load()
        visible = self._visible_names()
        selected = _strings(list(names))
        if visible is not None:
            selected = ([name for name in _strings(d.get("courses")) if name not in visible]
                        + [name for name in selected if name in visible])
        d["courses"] = list(dict.fromkeys(selected))
        if "assignment_keys" in d:
            # 取消选择某门课后，重新勾选时也需要重新确认该课程的作业。
            titles = _strings(d.get("assignments"))
            selected = set(d["courses"])
            pairs = [(key, titles[i] if i < len(titles) else key[1])
                     for i, key in enumerate(_keys(d)) if key[0] in selected]
            d["assignment_keys"] = [key for key, _ in pairs]
            d["assignments"] = [title for _, title in pairs]
        self.save(d)

    def set_assignments(self, titles) -> None:
        """兼容旧标题接口，不将标题推断为可执行的作业标识。"""
        d = self.load()
        d.pop("assignment_keys", None)
        d["assignments"] = _strings(list(titles))
        self.save(d)

    def set_assignment_keys(self, keys, titles=None) -> None:
        d = self.load()
        pairs = list(keys)
        labels = list(titles) if titles is not None else [key[1] for key in pairs]
        if len(pairs) != len(labels):
            raise ValueError("作业标识和标题数量不一致")
        rows = {}
        visible = self._visible_names()
        if visible is not None:
            # 批量操作只影响当前范围，保留其他学期的历史勾选。
            old_titles = _strings(d.get("assignments"))
            for i, key in enumerate(_keys(d)):
                if key[0] not in visible:
                    rows[key] = old_titles[i] if i < len(old_titles) else key[1]
        for (name, identifier), title in zip(pairs, labels):
            key = (name.strip(), str(identifier).strip())
            if all(key) and (visible is None or key[0] in visible):
                rows[key] = str(title).strip() or key[1]
        d["assignment_keys"] = list(rows)
        d["assignments"] = list(rows.values())
        self.save(d)
