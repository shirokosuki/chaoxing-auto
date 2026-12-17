"""将普通作业的客观题答案映射到本题的选项下标。"""
import re
from string import ascii_uppercase
import unicodedata


_PREFIX = re.compile(
    r"^(?:(?:(?:正确|参考|最终)?答案|answer\b)\s*(?:是|为)?\s*:?\s*)?"
    r"(?:选项|选择?|应选)?\s*:?\s*", re.I)
_TRUTH = {
    **dict.fromkeys(("对", "正确", "是", "√", "✓", "✔", "true", "t", "yes", "y"), True),
    **dict.fromkeys(("错", "错误", "否", "×", "✗", "✘", "false", "f", "no", "n"), False),
}


def _text(raw: str) -> str:
    plain = " ".join(unicodedata.normalize("NFKC", raw).split())
    return plain.removesuffix(".").removesuffix("。").strip()


def truth_value(text: str) -> bool | None:
    """整段文字明确表示对或错时返回真值，其他内容返回 None。"""
    return _TRUTH.get(_text(text).lower())


def option_lines(options: list[str]) -> list[str]:
    """模型和本地答案显示相同的字母顺序，兼容旧记录自带的标号。"""
    if all(re.match(rf"^{letter}(?:[.．、:：]|$)", text) for letter, text in zip(ascii_uppercase, options)):
        return options
    return [f"{ascii_uppercase[i] if i < 26 else i+1}. {text}" for i, text in enumerate(options)]


def _indices(value: str, labels: list[str], code: str) -> list[int]:
    # 只有判断题才把 F 等看作真假值。即使选项颠倒也按页面文字选择。
    if code == "3" and (truth := truth_value(value)) is not None:
        order = [truth_value(label) for label in labels]
        if set(order) != {True, False}:
            raise ValueError("无法从判断题选项确定对错顺序")
        return [order.index(truth)]

    # 按提示返回的多选字母串优先，即使某个选项的内容恰好也是「AC」。
    if re.fullmatch(r"[A-Za-z]+|[A-Za-z](?:[ ,、;|]+[A-Za-z])+", value):
        indices = [ord(c) - ord("A") for c in value.upper() if c.isalpha()]
        if value not in labels or len(indices) == 1 or (code == "1" and max(indices) < len(labels)):
            return indices

    # 完整选项可能含数字和逗号，先整体匹配，再考虑多选的分隔符。
    parts = [value] if value in labels else re.split(r"\s*[,、;|]\s*", value)
    if all(p and p in labels and not re.fullmatch("[A-Za-z]", p) for p in parts):
        if any(labels.count(p) != 1 for p in parts):
            raise ValueError("答案匹配到多个同名选项")
        return [labels.index(p) for p in parts]

    # “B. 选项正文”需要字母与正文同时匹配，不能从解释文字中猜选项。
    match = re.fullmatch(r"([A-Za-z])[.、: ]\s*(.+)", value)
    if match:
        i = ord(match[1].upper()) - ord("A")
        if i < len(labels) and match[2] == labels[i]:
            return [i]
    if re.fullmatch(r"[0-9]{1,2}(?:[ ,、;|]+[0-9]{1,2})*", value):
        # 保留旧版从 0 开始的数字下标，仅接受完整的下标列表。
        return [int(n) for n in re.split(r"[ ,、;|]+", value)]

    raise ValueError("答案无法匹配本题选项")


def parse_choice(ans: str, options: list[str], code: str) -> set[int]:
    """返回从 0 开始的选中下标。任一选项不合法时拒绝整题，避免部分回填。"""
    if code not in ("0", "1", "3") or not 2 <= len(options) <= 26:
        raise ValueError("选择题题型或选项数量异常")
    if code == "3" and len(options) != 2:
        raise ValueError("判断题应有两个选项")
    labels = [_text(o) for o in options]
    value = _text(ans) if isinstance(ans, str) else ""
    if value not in labels:
        value = _PREFIX.sub("", value, count=1)
        if value.startswith("**") and value.endswith("**"):
            value = value[2:-2].strip()
    if not value:
        raise ValueError("答案为空")
    indices = _indices(value, labels, code)
    selected = set(indices)
    if max(selected) >= len(labels):
        raise ValueError("答案包含超出本题范围的选项")
    if len(selected) != len(indices):
        raise ValueError("答案包含重复选项")
    if code != "1" and len(selected) != 1:
        raise ValueError("单选题或判断题只能选择一个选项")
    return selected
