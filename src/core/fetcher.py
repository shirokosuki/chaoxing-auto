# -*- coding: utf-8 -*-
"""题目抓取：解析学习通作业页的问题结构（题型/题干/选项/配图）。"""
import re
import base64
from typing import List, Dict, Optional

from src.core.assignment_dom import read_block


class Question:
    def __init__(self, qid="", type_name="", type_code="", stem="", options=None, images=None):
        self.id = qid
        self.type_name = type_name       # 简答题/单选题/多选题/判断题/填空题
        self.type_code = type_code       # answertype 隐藏输入值
        self.stem = stem.strip()
        self.options = options or []     # 选择题选项文本
        self.images = images or []       # 题目配图源地址（绝对 URL，不含 UI 图标）
        self.image_data = []             # 下载后的 base64 data URL（仅内部，供 LLM 识图）

    def to_dict(self) -> Dict:
        return {
            "id": self.id, "type": self.type_name, "type_code": self.type_code,
            "stem": self.stem, "options": self.options, "images": self.images,
        }


def _resolve_image_url(src: str, page_url: str) -> str:
    """把 <img> 的 src/data-original 归一化为绝对 http(s) URL。

    - data: 或空返回 ""
    - 协议相对 //host/... 补 https:
    - 站内相对 /path 基于 page_url 的 scheme+netloc 拼接
    """
    s = (src or "").strip()
    if not s or s.startswith("data:"):
        return ""
    if s.startswith("//"):
        return "https:" + s
    if s.startswith("http://") or s.startswith("https://"):
        return s
    if s.startswith("/") and page_url:
        m = re.match(r"^(https?)://([^/]+)", page_url)
        if m:
            return f"{m.group(1)}://{m.group(2)}{s}"
    return ""


class QuestionFetcher:
    def parse(self, page) -> List[Question]:
        """解析页面中的所有题目块 div.questionLi。"""
        questions: List[Question] = []
        for blk in page.query_selector_all("div.questionLi:visible"):
            # 不能静默漏掉解析失败的题，否则引擎会把部分回填当作全卷成功。
            row = read_block(blk)
            images: List[str] = []
            for src in row["images"]:
                resolved = _resolve_image_url(src, page.url)
                low = resolved.lower()
                if not resolved or "/images/" in low or "popclose" in low or "verify" in low:
                    continue
                if resolved not in images:
                    images.append(resolved)
            questions.append(Question(row["id"], row["name"], row["code"], row["stem"],
                                      row["options"], images))
        return questions

    def fetch_images(self, page, question: Question) -> int:
        """把 question.images 里的配图下载成 base64 data URL，存入 question.image_data。

        返回成功下载的图片张数；单个失败静默跳过（不阻断答题，退化为纯文本）。
        """
        n = 0
        for url in question.images:
            data_url = image_url_to_data_url(page, url)
            if data_url:
                question.image_data.append(data_url)
                n += 1
        return n


def image_url_to_data_url(page, url: str) -> Optional[str]:
    """用当前浏览器上下文（自动携带 cookie）下载图片，转 base64 data URL。失败返回 None。"""
    try:
        referer = page.url or ""
        if not referer.startswith("http"):
            # 本地夹具/非 http 页面时回退到学习通作答页 referer（ananas CDN 校验 referer）
            referer = "https://mooc1.chaoxing.com/"
        headers = {
            "Referer": referer,
            "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                           "AppleWebKit/537.36 (KHTML, like Gecko) "
                           "Chrome/120.0.0.0 Safari/537.36"),
        }
        resp = page.request.get(url, headers=headers, timeout=30000)
        if resp.status != 200:
            return None
        ctype = (resp.headers.get("content-type", "image/png") or "").split(";")[0].strip().lower()
        if not ctype.startswith("image/"):
            return None
        body = resp.body()
        if not body:
            return None
        b64 = base64.b64encode(body).decode("ascii")
        return f"data:{ctype};base64,{b64}"
    except Exception:
        return None
