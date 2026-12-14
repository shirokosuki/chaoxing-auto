"""只静音本次播放上下文的网页媒体，保留播放器本来的静音设置。"""
from contextlib import suppress

from playwright.sync_api import Error


# 学习通的播放器在独立 iframe 内。同一页面换视频、插入新播放器或恢复播放
# 都会触发媒体事件。撤销时仅恢复本模块实际修改过的媒体，不改音量。
_APPLY = """enabled => {
    const key = Symbol.for("chaoxing_auto.playbackAudio");
    if (!document[key]) {
        const changed = new WeakSet();
        const update = media => {
            if (!(media instanceof HTMLMediaElement)) return;
            if (document[key].enabled) {
                if (!media.muted) {
                    changed.add(media);
                    media.muted = true;
                }
            } else if (changed.delete(media)) {
                media.muted = false;
            }
        };
        document[key] = {update, enabled};
        for (const type of ["loadstart", "loadedmetadata", "play", "volumechange"]) {
            document.addEventListener(type, event => update(event.target), true);
        }
    }
    document[key].enabled = enabled;
    document.querySelectorAll("video, audio").forEach(document[key].update);
}"""


class PlaybackAudio:
    def __init__(self, context, muted):
        self.context = context
        self.initial = self.muted = bool(muted)
        # 早于站点脚本安装，首次自动播放和跨域子帧也会遵循设置。
        context.add_init_script(script=f"({_APPLY})({str(self.initial).lower()})")
        context.on("page", self._attach)
        for page in context.pages:
            self._attach(page)

    def _attach(self, page):
        page.on("framenavigated", self._navigated)
        for frame in page.frames:
            self._apply(frame)

    def _navigated(self, frame):
        if self.muted != self.initial:
            self._apply(frame)

    def _apply(self, frame):
        # 切换小节时原 iframe 可能已经卸载，新文档沿用当前开关。
        with suppress(Error):
            frame.evaluate(_APPLY, self.muted)

    def set_muted(self, muted):
        self.muted = bool(muted)
        for page in self.context.pages:
            for frame in page.frames:
                self._apply(frame)
