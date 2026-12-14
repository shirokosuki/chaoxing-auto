# -*- coding: utf-8 -*-
"""Phase 4.1/4.4 验收：factory 按 provider 正确创建实例、local 可用。"""
import os
import sys
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.llm.base import LLMConfig, OpenAICompatProvider
from src.llm.local_provider import LocalProvider
from src.llm.factory import create_provider, PRESETS

PASS = []
FAIL = []
def check(c, m):
    (PASS if c else FAIL).append(m)
    print(f"  [{'PASS' if c else 'FAIL'}] {m}")

def main():
    # deepseek
    c = LLMConfig(provider="deepseek")
    p = create_provider(c)
    check(type(p) is OpenAICompatProvider, "deepseek → OpenAICompatProvider")
    check(p.base_url == "https://api.deepseek.com/v1", f"deepseek base_url ({p.base_url})")
    check(p.config.model == "deepseek-flash", f"deepseek model ({p.config.model})")

    # openai
    c2 = LLMConfig(provider="openai")
    p2 = create_provider(c2)
    check(p2.base_url == "https://api.openai.com/v1", f"openai base_url ({p2.base_url})")
    check(p2.config.model == "gpt-4o-mini", f"openai model ({p2.config.model})")

    # local / ollama
    c3 = LLMConfig(provider="local", model="qwen2.5")
    p3 = create_provider(c3)
    check(type(p3) is LocalProvider, "local → LocalProvider（chat 可用，不再 NotImplementedError）")
    check(p3.base_url == "http://127.0.0.1:11434/v1", f"local base_url ({p3.base_url})")
    check(p3.config.model == "qwen2.5", f"local 保留显式 model ({p3.config.model})")
    check("local" in PRESETS and "ollama" in PRESETS, "PRESETS 含 local/ollama 预设")

    # 自定义 base_url 优先于预设
    c4 = LLMConfig(provider="deepseek", base_url="http://127.0.0.1:8000/v1")
    p4 = create_provider(c4)
    check(p4.base_url == "http://127.0.0.1:8000/v1", "显式 base_url 覆盖预设")

    # local 继承 OpenAICompatProvider 的 chat（调 /chat/completions）
    check(hasattr(p3, "chat") and getattr(p3.__class__, "chat").__qualname__.startswith("OpenAICompatProvider"),
          "LocalProvider.chat 继承自 OpenAICompatProvider")

    print(f"\n结果: {len(PASS)} 通过, {len(FAIL)} 失败")
    return 1 if FAIL else 0

if __name__ == "__main__":
    sys.exit(main())
