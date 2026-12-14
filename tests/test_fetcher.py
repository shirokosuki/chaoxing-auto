# -*- coding: utf-8 -*-
"""测试 QuestionFetcher.parse 对 tests/fixtures/sample_task.html 的解析结果。

该页面为「第6章 Kruskal算法练习」作业，含 1 道简答题。
运行: python tests/test_fetcher.py
"""
import os
import sys
import json
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from playwright.sync_api import sync_playwright
from src.core.fetcher import QuestionFetcher

PASS = []
FAIL = []


def check(cond, msg):
    if cond:
        PASS.append(msg)
        print(f"  [PASS] {msg}")
    else:
        FAIL.append(msg)
        print(f"  [FAIL] {msg}")


def block_non_document(route):
    # 只放行主文档；拦截其余所有子资源（脚本/样式/图片/iframe/xhr）。
    # 关键：本地离线页里的协议相对 URL(//host/...) 会被解析成 file://host/...，
    # 在 Windows 上可能被当成 UNC 网络路径而挂起，必须在这里直接 abort。
    if route.request.resource_type == "document":
        route.continue_()
    else:
        route.abort()


def main():
    html_path = Path(__file__).resolve().parent / "fixtures/sample_task.html"
    uri = html_path.as_uri()
    print(f"加载页面: {uri}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context()
        page = context.new_page()
        page.route("**/*", block_non_document)

        page.goto(uri, wait_until="domcontentloaded", timeout=15000)
        page.wait_for_selector("div.questionLi", timeout=10000)

        fetcher = QuestionFetcher()
        questions = fetcher.parse(page)
        browser.close()

    print(f"\n解析到 {len(questions)} 道题\n")

    check(len(questions) == 1, f"题目数量为 1（实际 {len(questions)}）")

    if questions:
        q = questions[0]
        print(json.dumps(q.to_dict(), ensure_ascii=False, indent=2))
        print()
        check(q.id == "900000", f"题目 id == '900000'（实际 {q.id!r}）")
        check(q.type_name == "简答题", f"题型 == '简答题'（实际 {q.type_name!r}）")
        check(q.type_code == "4", f"type_code == '4'（实际 {q.type_code!r}）")
        check("邻接表" in q.stem and "克鲁斯卡尔" in q.stem,
              f"题干包含关键词 '邻接表' 和 '克鲁斯卡尔'（实际 stem={q.stem!r}）")
        check(q.options == [], f"选项为空列表（实际 {q.options!r}）")
    else:
        check(False, "没有解析到任何题目")

    print(f"\n结果: {len(PASS)} 通过, {len(FAIL)} 失败")
    if FAIL:
        sys.exit(1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
