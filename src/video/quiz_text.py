"""按当前测验的内嵌字体将题目文字还原成页面上可见的汉字。"""
from __future__ import annotations

import base64
from functools import lru_cache
import hashlib
import json

from src.utils.paths import resource_path
from src.video.glyphs import glyph_hashes
from src.video.models import NeedsUser


@lru_cache(maxsize=1)
def _index():
    data = resource_path("src", "resources", "cx-glyphs.json").read_bytes()
    if hashlib.sha256(data).hexdigest() != "fbc6ae3c795a46ca2bd0994e68e7cb90ca4d9a046f335512657760d9a4fdf875":
        raise ValueError("字形表版本不匹配")
    return json.loads(data)


@lru_cache(maxsize=8)
def font_map(encoded: str) -> dict[str, str]:
    # 不记录字体、原文或课程。仅缓存最近几份测验的转换表，点击前再核对字体。
    try:
        if not encoded or len(encoded) > 3_000_000:
            raise ValueError
        hashes = glyph_hashes(base64.b64decode(encoded, validate=True))
        if not hashes:
            raise ValueError
        codes = _index()
        return {c: chr(codes.get(key, 0xfffd)) for c, key in hashes.items()}
    except (ValueError, OSError) as exc:
        raise NeedsUser("无法核对测验字体，未将题目发送给 AI。请重新读取或在学习通查看。") from exc
