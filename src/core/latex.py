"""将模型回复拆为正文和公式，不改写正文，也不执行 TeX。"""
from __future__ import annotations

import re


_CLOSE = {r"\(": r"\)", r"\[": r"\]", "$": "$", "$$": "$$"}
_TOKEN = re.compile(
    r"^[ \t]{0,3}(?P<fence>`{3,}|~{3,})(?P<lang>[^`\r\n]*)\r?\n"
    r"|(?P<code>`+)|<(?P<html>code|pre)\b[^>]*>|(?P<opening>\\[(\[]|\$\$?)",
    re.M | re.I,
)
_END = {
    r"\(": re.compile(r"\\[()]|`"),
    r"\[": re.compile(r"\\[\[\]]|`"),
    "$": re.compile(r"[$\r\n`]"),
    "$$": re.compile(r"\$\$|`"),
}
_COMMAND = re.compile(
    r"(?<!\\)\\(?:[dt]?frac|sqrt|sum|prod|i{1,3}nt|oint|lim|log|ln|sin|cos|tan|exp|"
    r"prec|succ|preceq|succeq|leq?|geq?|ne[q]?|approx|equiv|infty|pm|times|"
    r"cdot|div|in|notin|(?:sub|sup)set(?:eq)?|cup|cap|forall|exists|to|rightarrow|"
    r"alpha|beta|gamma|delta|epsilon|theta|lambda|mu|pi|rho|sigma|phi|omega|"
    r"vec|hat|bar|overline|binom|mathbb|mathbf|mathcal|mathrm)(?![a-zA-Z])", re.I)
_LINE = re.compile(r"[^\r\n]+")


def _escaped(text: str, index: int) -> bool:
    start = index
    while start and text[start - 1] == "\\":
        start -= 1
    return (index - start) % 2 == 1


def _end_math(text: str, start: int, opening: str) -> int | None:
    """遇到另一个起始符时放弃残缺公式，不吞掉后面的完整公式。"""
    for match in _END[opening].finditer(text, start):
        end = match.start()
        if _escaped(text, end):
            continue
        if match.group() != _CLOSE[opening]:
            return None
        if opening == "$":
            # 单个美元符号既可能是货币，也可能是公式。金额之间的正文不能转为公式。
            value = text[start:end].strip()
            after = text[end + 1:end + 2]
            if (after.isdigit()
                    or re.match(r"\d[\d,.]*\s*(?:[a-zA-Z]{2,}|[\u4e00-\u9fff，。！？；、：])", value)
                    or (re.fullmatch(r"\d[\d,.]*", value) and text[end - 1].isspace()
                        and after and not after.isspace() and not text[start].isspace())):
                return None
        return end
    return None


def _bare_formula(line: str) -> bool:
    """只识别独立成行、含明确数学指令的表达式，避免误判段落和文件路径。"""
    if not _COMMAND.search(line) or re.search(r"[$`]|\\[()\[\]]|[a-zA-Z]:\\", line):
        return False
    stripped = re.sub(r"\\(?:text|operatorname|mathrm|begin|end)\{[^{}]*\}", "", line)
    stripped = re.sub(r"\\[a-zA-Z]+", "", stripped)
    if re.search(r"[\u3400-\u9fff]|[a-zA-Z]{3,}|[。；！？]", stripped):
        return False
    depth = 0
    for brace in re.finditer(r"(?<!\\)[{}]", stripped):
        depth += 1 if brace.group() == "{" else -1
        if depth < 0:
            return False
    return depth == 0


def _fenced_formula(source: str) -> str:
    inner = source.strip()
    for opening, closing in _CLOSE.items():
        if inner.startswith(opening) and _end_math(inner, len(opening), opening) == len(inner) - len(closing):
            return inner[len(opening):-len(closing)].strip()
    return inner


def split_latex(text: str) -> list[tuple[str, str]]:
    """返回按原顺序排列的 (text / math, 内容)。仅 math 移除定界符与外围空白。"""
    parts = []

    # 仅在确认公式后才切开正文，代码片段和残缺标记会原样保留。
    text_start = 0

    def emit_math(start, end, formula):
        nonlocal text_start
        if text_start < start:
            parts.append(("text", text[text_start:start]))
        parts.append(("math", formula))
        text_start = end

    def plain(start, end):
        # 切分定界公式后，剩下的半行不是独立公式。
        for line in _LINE.finditer(text, start, end):
            if ((line.start() and text[line.start() - 1] not in "\r\n")
                    or (line.end() < len(text) and text[line.end()] not in "\r\n")):
                continue
            if "\\" not in line.group():
                continue
            raw = line.group().lstrip(" \t")
            body = raw.rstrip(" \t.,;!?。，、；：！？")
            if _bare_formula(body):
                begin = line.end() - len(raw)
                emit_math(begin, begin + len(body), body)

    pos = pending = 0
    while token := _TOKEN.search(text, pos):
        start, pos = token.span()
        if _escaped(text, start):
            continue
        formula = ""
        if opening := token["opening"]:
            end = _end_math(text, pos, opening)
            if end is None:
                continue
            formula = text[pos:end].strip()
            pos = end + len(_CLOSE[opening])
        elif marker := token["fence"]:
            end = re.compile(rf"^[ \t]*{marker[0]}{{{len(marker)},}}[ \t]*(?=\r?$)", re.M).search(text, pos)
            if end and token["lang"].strip().lower() in {"math", "latex", "tex"}:
                formula = _fenced_formula(text[pos:end.start()])
                start = token.start("fence")
            pos = end.end() if end else len(text)
        elif code := token["code"]:
            close = re.compile(rf"(?<!`){code}(?!`)").search(text, pos)
            pos = close.end() if close else len(text)
        else:
            close = re.compile(rf"</{token['html']}\s*>", re.I).search(text, pos)
            pos = close.end() if close else len(text)
        plain(pending, start)
        if formula:
            emit_math(start, pos, formula)
        pending = pos
    plain(pending, len(text))
    if text_start < len(text):
        parts.append(("text", text[text_start:]))
    return parts
