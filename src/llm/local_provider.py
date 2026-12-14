# -*- coding: utf-8 -*-
"""本地模型（Ollama / vLLM）provider：走 OpenAI 兼容 /v1/chat/completions 端点。"""
from src.llm.base import OpenAICompatProvider


class LocalProvider(OpenAICompatProvider):
    name = "local"
    DEFAULT_BASE = "http://127.0.0.1:11434/v1"
