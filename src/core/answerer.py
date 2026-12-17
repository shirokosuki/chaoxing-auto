# -*- coding: utf-8 -*-
"""答案生成：构造 prompt 调 LLM，为每道题生成答案（题目含配图时走多模态识图）。"""
from src.core.choice_answers import option_lines
from src.core.fetcher import Question
from src.llm.base import BaseProvider


SYSTEM = (
    "你是学习通的答题助手。根据题目（含配图）给出简洁、正确的答案。"
    "单选题只返回一个选项字母。多选题按页面顺序连续返回所有正确选项的字母，如 AC。"
    "判断题根据题干判断对错，再按本题选项顺序返回对应的一个字母。"
    "以上题型都不要附上选项内容或解释。"
    "主观题直接返回答案正文，保留解题步骤的换行。"
    r"需要数学公式时，每个 LaTeX 公式单独用 \( ... \) 或 \[ ... \] 包围，"
    "说明文字、编号和句末标点写在公式外。不要用代码块包裹答案。"
    "填空题按空的顺序给出答案，多空之间用 | 分隔。"
)


class Answerer:
    def __init__(self, provider: BaseProvider):
        self.provider = provider

    def build_prompt(self, q: Question) -> str:
        if q.type_code in ("0", "1", "3"):
            if not q.stem and not q.image_data:
                raise ValueError(f"题 {q.id}（{q.type_name}）缺少题干，已停止生成答案。")
            if (not 2 <= len(q.options) <= 26 or (q.type_code == "3" and len(q.options) != 2)
                    or (not all(q.options) and not q.image_data)):
                raise ValueError(f"题 {q.id}（{q.type_name}）未读取到完整选项，已停止生成答案。")
        parts = [f"题型：{q.type_name or '未知'}", "题目：", q.stem]
        if q.options:
            parts.append("选项：")
            parts.extend(f"  {line}" for line in option_lines(q.options))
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
