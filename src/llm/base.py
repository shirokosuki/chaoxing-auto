# -*- coding: utf-8 -*-
from dataclasses import dataclass, field, asdict
from typing import Optional
import requests
import json
import time


@dataclass
class LLMConfig:
    provider: str = "openai"        # openai / deepseek / custom / local
    api_key: str = field(default="", repr=False)
    base_url: str = ""              # OpenAI-compatible base; overrides default
    model: str = ""
    temperature: float = 0.3        # "思考强度"之一：越低越确定
    top_p: float = 0.95
    max_tokens: int = 8192
    extra: dict = field(default_factory=dict)


class BaseProvider:
    name = "base"
    def __init__(self, config: LLMConfig):
        self.config = config

    def chat(self, messages: list, **kwargs) -> str:
        raise NotImplementedError

    def _payload(self, messages, **kwargs):
        return {
            "model": self.config.model or kwargs.get("model", ""),
            "messages": messages,
            "temperature": self.config.temperature,
            "top_p": self.config.top_p,
            "max_tokens": self.config.max_tokens,
        }


class OpenAICompatProvider(BaseProvider):
    name = "openai-compat"
    DEFAULT_BASE = "https://api.openai.com/v1"

    def __init__(self, config: LLMConfig):
        super().__init__(config)
        self.base_url = (config.base_url or self.DEFAULT_BASE).rstrip("/")

    def chat(self, messages: list, **kwargs) -> str:
        """发一次对话请求，带有限次重试（超时/连接/5xx/429 退避重试，4xx 立即抛）。

        - 超时/网络卡顿/5xx/429 是可重试的瞬态错误，指数退避重试；
        - 重试次数在 config.extra["max_retries"]（默认 3），退避 base 在
          config.extra["retry_backoff"]（默认 2s，每次翻倍）；
        - 超过上限后抛异常（由上层引擎捕获 → 报错停止），绝不无限循环；
        - 4xx（鉴权/参数错误）不重试，立即 raise_for_status。
        """
        url = self.base_url + "/chat/completions"
        payload = self._payload(messages, **kwargs)
        # 本地重试和超时策略不属于模型参数，部分兼容服务会拒绝未知字段。
        local_params = {"timeout", "max_retries", "retry_backoff", "max_empty_retries"}
        payload.update({k: v for k, v in self.config.extra.items() if k not in local_params})
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = "Bearer " + self.config.api_key

        timeout = float(self.config.extra.get("timeout", 120))
        max_retries = int(self.config.extra.get("max_retries", 3))
        backoff_base = float(self.config.extra.get("retry_backoff", 2.0))

        last_exc = None
        empty_retries = int(self.config.extra.get("max_empty_retries", 2))
        empty_done = 0
        for attempt in range(max_retries + 1):
            try:
                r = requests.post(url, headers=headers, json=payload, timeout=timeout)
                r.raise_for_status()
                data = r.json()
                msg = data["choices"][0]["message"]
                content = msg.get("content")
                content = content if isinstance(content, str) else ""
                if content.strip():
                    return content
                # content 为空：若为推理模型 CoT 吃光 token（finish_reason=length），
                # 翻倍 max_tokens 重试（受 empty_retries 上限约束）；否则不重试，标记后抛。
                fr = data["choices"][0].get("finish_reason")
                if fr == "length" and empty_done < empty_retries:
                    empty_done += 1
                    cur = int(payload.get("max_tokens") or 0)
                    payload["max_tokens"] = max(cur * 2, 16384)
                    last_exc = RuntimeError(
                        f"模型空回复（finish_reason=length），max_tokens 提到 {payload['max_tokens']} 重试")
                else:
                    last_exc = RuntimeError(f"模型空回复（finish_reason={fr!r}）")
                    break
            except requests.exceptions.Timeout as e:
                last_exc = e
            except requests.exceptions.ConnectionError as e:
                last_exc = e
            except requests.exceptions.HTTPError as e:
                status = getattr(getattr(e, "response", None), "status_code", None)
                if status in (429, 500, 502, 503, 504):
                    last_exc = e
                else:
                    raise  # 4xx 之类：不重试，直接抛
            if attempt < max_retries:
                time.sleep(backoff_base * (2 ** attempt))
        raise RuntimeError(f"LLM 请求失败（已重试 {max_retries} 次）: {last_exc}")
