"""网页层与连播调度共用的最小数据。ID 均为字符串，不用名称关联进度。"""
from dataclasses import dataclass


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


class Blocked(RuntimeError):
    """全课受阻，保留播放页面，等待本人处理。"""


class NeedsUser(RuntimeError):
    """单个视频或小节需要本人处理。"""


class VideoQuiz(NeedsUser):
    """常规连播时暂存，点名重播时保留原页等本人处理。"""


class SessionChanged(RuntimeError):
    """身份不匹配或原播放窗口已关闭，必须终止本轮，不能继续跳节。"""


class AccountChanged(SessionChanged):
    """原账号的课程清单不应再显示。"""
