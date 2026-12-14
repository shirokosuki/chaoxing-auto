# -*- coding: utf-8 -*-
"""Phase 4.5 验收：答案生成 → 缓存 → 预览/复核。"""
import os
import sys
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.db.db import Database
from src.core.fetcher import Question
from src.llm.base import LLMConfig
from src.llm.review_answer import AnswerReviewer

PASS = []
FAIL = []
def check(c, m):
    (PASS if c else FAIL).append(m)
    print(f"  [{'PASS' if c else 'FAIL'}] {m}")

class FakeProvider:
    """能返回固定答案、但不发起真网络请求的 provider。"""
    def __init__(self):
        self.config = LLMConfig(provider="fake", model="fake-model")
    def chat(self, messages, **kwargs):
        return "FakeAnswer"

def main():
    db = Database(":memory:")
    try:
        q = Question("q1", "单选题", "0", "1+1=?", ["A.1", "B.2"])
        reviewer = AnswerReviewer(FakeProvider(), db=db)

        # 生成 + 缓存
        recs = reviewer.answer_and_cache([q])
        check(len(recs) == 1, "生成 1 条复核记录")
        r = recs[0]
        check(r.answer == "FakeAnswer", f"答案内容正确 ({r.answer})")
        check(r.provider == "fake" and r.model == "fake-model", f"provider/model 记录正确 ({r.provider}/{r.model})")

        # 从缓存加载复核
        recs2 = reviewer.load_review([q])
        check(len(recs2) == 1 and recs2[0].answer == "FakeAnswer", "load_review 命中缓存答案")

        # 未缓存的题 → answer 为空
        q2 = Question("q2", "简答题", "4", "未生成的题", [])
        recs3 = reviewer.load_review([q2])
        check(recs3[0].answer == "", "未缓存题目预览 answer 为空")

        # 预览文本
        txt = reviewer.preview(recs)
        check("FakeAnswer" in txt and "1+1=?" in txt, "preview 文本包含题目与答案")

        print()
        print(txt)
        print(f"\n结果: {len(PASS)} 通过, {len(FAIL)} 失败")
        return 1 if FAIL else 0
    finally:
        db.close()

if __name__ == "__main__":
    sys.exit(main())
