# -*- coding: utf-8 -*-
"""答案复核与缓存（Phase 4.5）：生成答案后缓存到答案库，提交前可预览/复核。"""
from dataclasses import dataclass, field
from typing import List, Optional

from src.core.fetcher import Question
from src.core.answerer import Answerer
from src.db.db import Database, question_hash


@dataclass
class AnswerRecord:
    question: dict = field(default_factory=dict)
    answer: str = ""
    provider: str = ""
    model: str = ""
    hash: str = ""

    def to_dict(self) -> dict:
        return {
            "question_id": self.question.get("id", ""),
            "type": self.question.get("type", ""),
            "type_code": self.question.get("type_code", ""),
            "stem": self.question.get("stem", ""),
            "options": self.question.get("options", []),
            "answer": self.answer,
            "provider": self.provider,
            "model": self.model,
            "hash": self.hash,
        }


class AnswerReviewer:
    """串联 Answerer 与答案缓存，产出可预览/复核的记录列表。"""

    def __init__(self, provider, db: Optional[Database] = None,
                 provider_name: str = "", model: str = ""):
        self.db = db or Database()
        self.answerer = Answerer(provider)
        self.provider_name = provider_name or getattr(provider.config, "provider", "")
        self.model = model or getattr(provider.config, "model", "")

    def answer_and_cache(self, questions: List[Question]) -> List[AnswerRecord]:
        """对每题生成答案并缓存，返回复核记录。"""
        records = []
        for q in questions:
            ans = self.answerer.answer_one(q)
            self.db.upsert_question(q)
            self.db.save_answer(q, ans, self.provider_name, self.model)
            records.append(AnswerRecord(
                q.to_dict(), ans, self.provider_name, self.model, question_hash(q)))
        return records

    def load_review(self, questions: List[Question]) -> List[AnswerRecord]:
        """从缓存构建复核记录（未缓存的题 answer 为空）。"""
        records = []
        for q in questions:
            row = self.db.get_answer_row(q)
            if row:
                records.append(AnswerRecord(
                    q.to_dict(), row["answer"], row["provider"], row["model"], row["question_hash"]))
            else:
                records.append(AnswerRecord(
                    q.to_dict(), "", "", "", question_hash(q)))
        return records

    def preview(self, records: List[AnswerRecord]) -> str:
        """返回可打印的预览文本。"""
        lines = []
        for i, r in enumerate(records, 1):
            t = r.question.get("type", "")
            stem = r.question.get("stem", "")
            lines.append(f"[{i}] {t} | {stem}")
            lines.append(f"    答案: {r.answer or '(未生成)'}  ({r.provider or '-'}/{r.model or '-'})")
        return "\n".join(lines)
