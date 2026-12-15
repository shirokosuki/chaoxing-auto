"""Shared redaction for persisted logs and the log viewer."""
import re


_URL = re.compile(r"https?://\S+", re.I)
# Headers can contain several credentials separated by whitespace or semicolons.
_HEADER = re.compile(r"""((?<![a-z0-9])(?:cookies?|authorization)["']?\s*[:=：][ \t]*).*""", re.I)
_FIELD = re.compile(
    r"""((?<![a-z0-9])(?:api[ _-]?key|(?:(?:access|refresh)[_-]?)?token|password|"""
    r"""uid|user[_-]?id|cla(?:ss|zz)[_-]?id|j?sessionid|账号|帐号|密码|学号)["']?\s*[:=：][ \t]*)"""
    r"""("[^"\r\n]*"|'[^'\r\n]*'|[^\s,;，；}]+)""", re.I)
_SECRET = re.compile(r"(?<![a-z0-9])(?:sk-|Bearer\s+)[a-z0-9_.+/=-]+", re.I)


def redact_log_text(text: str) -> str:
    """Hide common secrets before storage, display, copying or export."""
    text = _URL.sub("[链接已隐藏]", text)
    text = _HEADER.sub(r"\1***", text)
    text = _FIELD.sub(r"\1***", text)
    return _SECRET.sub("***", text)
