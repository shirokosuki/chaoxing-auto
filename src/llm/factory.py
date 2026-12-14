# -*- coding: utf-8 -*-
from src.llm.base import LLMConfig, OpenAICompatProvider
from src.llm.local_provider import LocalProvider


PRESETS = {
    "deepseek": {"base_url": "https://api.deepseek.com/v1", "model": "deepseek-flash"},
    "openai": {"base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
    "local": {"base_url": "http://127.0.0.1:11434/v1", "model": ""},
    "ollama": {"base_url": "http://127.0.0.1:11434/v1", "model": ""},
}


def create_provider(config: LLMConfig):
    """根据 config.provider 返回对应 provider 实例。

    - deepseek/openai/custom → OpenAICompatProvider（OpenAI 兼容 HTTP API）
    - local/ollama → LocalProvider（本地 OpenAI 兼容服务）
    """
    preset = PRESETS.get(config.provider, {})
    if preset.get("base_url") and not config.base_url:
        config.base_url = preset["base_url"]
    if preset.get("model") and not config.model:
        config.model = preset["model"]
    if config.provider in ("local", "ollama"):
        return LocalProvider(config)
    return OpenAICompatProvider(config)
