"""网页层与连播调度共用的最小数据。ID 均为字符串，不用名称关联进度。"""
from dataclasses import dataclass
from hashlib import sha256


def task_resource(kind: str, raw_id) -> str:
    """仅为可靠的资源编号生成标识。教学班隔离由调用者负责。"""
    value = str(raw_id or "").strip()
    if value.lower() in {"", "0", "-1", "null", "undefined", "false", "none"}:
        return ""
    return sha256(f"{kind}:{value}".encode()).hexdigest()[:24]


@dataclass(frozen=True)
class Chapter:
    key: str
    title: str
    locked: bool = False


@dataclass(frozen=True)
class Item:
    key: str
    title: str
    kind: str = "video"
    passed: bool | None = None
    resource: str = ""
    task_type: str = ""
    legacy_key: str = ""
    review: bool = False
    bbs: bool = False
    bbs_optional: bool = False
    bbs_aliases: tuple[str, ...] = ()


class Blocked(RuntimeError):
    """全课受阻，保留播放页面，等待本人处理。"""


class NeedsUser(RuntimeError):
    """单个视频或小节需要本人处理。"""


class VideoQuiz(NeedsUser):
    """常规连播时暂存，点名重播时保留原页等本人处理。"""


class QuizUncertain(NeedsUser):
    """播放器已收到提交操作，但没有明确的后续反馈。"""


class SessionChanged(RuntimeError):
    """身份不匹配或原播放窗口已关闭，必须终止本轮，不能继续跳节。"""


class AccountChanged(SessionChanged):
    """原账号的课程清单不应再显示。"""
