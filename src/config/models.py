# -*- coding: utf-8 -*-
"""Pydantic 配置模型。"""
from typing import Dict, Any
from pydantic import BaseModel, Field


class LLMSettings(BaseModel):
    provider: str = "deepseek"          # deepseek / openai / local / custom
    # 密钥只在编辑或发起请求时使用，所有 JSON 导出路径都必须排除。
    api_key: str = Field(default="", exclude=True, repr=False)
    base_url: str = ""
    model: str = "deepseek-flash"
    temperature: float = 0.3            # "思考强度"：越低越确定
    top_p: float = 0.95
    max_tokens: int = 8192
    extra: Dict[str, Any] = Field(default_factory=dict)


class ScheduleSettings(BaseModel):
    enabled: bool = False
    interval_minutes: int = Field(default=30, ge=1, le=1440)
    auto_start: bool = False


class Settings(BaseModel):
    llm: LLMSettings = Field(default_factory=LLMSettings)
    schedule: ScheduleSettings = Field(default_factory=ScheduleSettings)
