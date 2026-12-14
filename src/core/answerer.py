# -*- coding: utf-8 -*-
"""答案生成：构造 prompt 调 LLM，为每道题生成答案（题目含配图时走多模态识图）。"""
from src.core.fetcher import Question
from src.llm.base import BaseProvider


SYSTEM = (
    "你是学习通的答题助手。根据题目（含配图）给出简洁、正确的答案。"
    "客观题只返回所选选项的字母（如 'A' 或 'ABC'），不要解释；"
    "主观题直接返回答案正文，保留解题步骤的换行。"
    r"需要数学公式时，每个 LaTeX 公式单独用 \( ... \) 或 \[ ... \] 包围，"
    "说明文字、编号和句末标点写在公式外。不要用代码块包裹答案。"
    "填空题按空的顺序给出答案，多空之间用 | 分隔。"
)


class Answerer:
    def __init__(self, provider: BaseProvider):
        self.provider = provider

    def build_prompt(self, q: Question) -> str:
        parts = [f"题型：{q.type_name or '未知'}"]
        if q.options:
            parts.append("选项：")
            letters = "ABCDEFGHIJ"
            for i, o in enumerate(q.options):
                parts.append(f"  {letters[i] if i < len(letters) else i}. {o}")
        parts.append("题目：")
        parts.append(q.stem)
        return "\n".join(parts)

    def answer_one(self, q: Question) -> str:
        prompt = self.build_prompt(q)
        msgs = [{"role": "system", "content": SYSTEM}]
        images = getattr(q, "image_data", None) or []
        if images:
            # 多模态：user.content 为数组，附图片 data URL（OpenAI 兼容格式）
            content = [{"type": "text", "text": prompt}]
            for img in images:
                content.append({"type": "image_url", "image_url": {"url": img}})
            msgs.append({"role": "user", "content": content})
        else:
            msgs.append({"role": "user", "content": prompt})
        raw = self.provider.chat(msgs)
        return raw.strip()
