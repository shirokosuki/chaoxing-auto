# -*- coding: utf-8 -*-
"""Phase 3.1~3.3 验收：表结构 / 题目去重 / 答案 CRUD。"""
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.db.db import Database, question_hash
from src.core.fetcher import Question

PASS = []
FAIL = []


def check(c, m):
    (PASS if c else FAIL).append(m)
    print(f"  [{'PASS' if c else 'FAIL'}] {m}")


def main():
    db = Database(":memory:")
    try:
        # ---- 3.1 表结构 ----
        tables = {r["name"] for r in db.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        for t in ["questions", "answers", "courses", "assignments", "logs"]:
            check(t in tables, f"表 {t} 存在")
        db.add_log("INFO", "表结构检验")
        check(len(db.list_logs()) == 1, "logs 表可写可读")

        # ---- 3.2 题目缓存去重 ----
        a = Question("q1", "单选题", "0", "1+1=?", ["A.1", "B.2"])
        a2 = Question("qX", "单选题", "0", "1+1=?", ["A.1", "B.2"])  # 同内容、不同 qid
        id1 = db.upsert_question(a)
        id2 = db.upsert_question(a2)
        check(id1 == id2, f"重复题目命中同一条记录 (id1={id1}, id2={id2})")
        b = Question("q2", "简答题", "4", "克鲁斯卡尔算法步骤", [])
        db.upsert_question(b)
        check(len(db.list_questions()) == 2, "不同题目各存一条（共 2 条）")
        check(question_hash(a) == question_hash(a2), "hash 只由内容决定，与 qid 无关")

        # ---- 3.3 答案库 CRUD（按 hash 命中）----
        aid1 = db.save_answer(a, "B", "deepseek", "deepseek-chat")
        aid2 = db.save_answer(a, "选B吧", "deepseek", "deepseek-chat")
        check(db.get_answer(a) == "选B吧", "get_answer 返回最新答案")
        check(len(db.list_answers()) == 2, "答案库有 2 条记录")
        db.update_answer(aid1, "B（最终）")
        check(db.get_answer(a) == "选B吧", "更新旧记录不影响最新答案")
        db.delete_answer(aid2)
        check(db.get_answer(a) == "B（最终）", "删除最新后回退到上一条")

        # ---- 3.1 课程/作业表可用 ----
        cid = db.save_course("数据结构", "http://x/1")
        db.save_course("数据结构", "http://x/1")  # 重复课程去重
        check(len(db.list_courses()) == 1, "课程表可去重写入")
        db.save_assignment(cid, "第6章 Kruskal算法练习", "未提交", "123")
        check(len(db.list_assignments(cid)) == 1, "作业表可写入/按课程查询")

        print(f"\n结果: {len(PASS)} 通过, {len(FAIL)} 失败")
        return 1 if FAIL else 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
