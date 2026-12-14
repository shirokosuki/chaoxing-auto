# -*- coding: utf-8 -*-
"""端到端：抓题(本地样本页) → Answerer 调 DeepSeek → 预览答案。

运行: python tests/test_answerer.py
"""
import os
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv
from playwright.sync_api import sync_playwright

from src.core.fetcher import QuestionFetcher
from src.core.answerer import Answerer
from src.llm.base import LLMConfig
from src.llm.factory import create_provider

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def block_non_document(route):
    if route.request.resource_type == "document":
        route.continue_()
    else:
        route.abort()


def main():
    # 1) 抓题：加载本地样本页并解析
    html_path = Path(__file__).resolve().parent / "fixtures/sample_task.html"
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.route("**/*", block_non_document)
        page.goto(html_path.as_uri(), wait_until="domcontentloaded", timeout=15000)
        page.wait_for_selector("div.questionLi", timeout=10000)
        questions = QuestionFetcher().parse(page)
        browser.close()

    print(f"抓取到 {len(questions)} 道题")
    if not questions:
        print("没有题目，退出")
        return 1
    q = questions[0]
    print(f"题目 [{q.id}] {q.type_name}: {q.stem}\n")

    # 2) 答题：构造 LLM provider 并生成答案
    config = LLMConfig(
        provider=os.environ.get("LLM_PROVIDER", "deepseek"),
        api_key=os.environ.get("DEEPSEEK_API_KEY", ""),
        model=os.environ.get("LLM_MODEL", "deepseek-flash"),
    )
    provider = create_provider(config)
    answerer = Answerer(provider)
    answer = answerer.answer_one(q)

    # 3) 预览答案
    print("=" * 60)
    print("生成答案预览:")
    print(answer)
    print("=" * 60)

    ok = bool(answer and answer.strip())
    print(f"\n结果: {'通过' if ok else '失败'}（答案非空）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
