"""本地 Chromium 混合课程。默认两轮，--hours 8 做实际长测并按轮输出计数。"""
import argparse
from pathlib import Path
import sys
import tempfile
from time import monotonic
import tracemalloc
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_chapter_forms import CARDS, QUIZ, TOPIC, CHAPTER, HOST
from test_video_media import RECORD
from src.db.db import Database
from src.video.browser import ChaoxingBrowser
from src.video.chapter_store import ChapterStore, PopupHistory
from src.video.chapter_ai import ChapterAI
from src.video.chapters import ChapterTasks
from src.video.runner import VideoRun, Timing
from src.video.storage import VideoStore, make_scope


PLAYER = """
<div class="video-js">
<video id="player" width="320" height="180" objectid="recording" muted src="__CLIP__"></video>
<button class="vjs-play-control" onclick="player.play()">播放</button>
<div class="ans-videoquiz" id="box" hidden>
  <div>判断题</div><p class="tkTopic">弹题示例</p>
  <label><input type="radio" name="q">A、错</label>
  <label><input type="radio" name="q">B、对</label>
  <button id="videoquiz-submit" onclick="if (box.querySelectorAll('input')[1].checked){
    localStorage.popup=Number(localStorage.popup||0)+1;box.hidden=true;player.play()}">提交</button>
</div>
</div>
<script>
let asked=false;
player.ontimeupdate=()=>{
 if(!asked && player.currentTime>0.35){asked=true;player.pause();box.hidden=false}
}
</script>
"""


class Provider:
    calls = 0

    def chat(self, msgs):
        self.calls += 1
        prompt = msgs[-1]["content"]
        assert "不应当读取" not in prompt
        if prompt == "怎样运用？":
            return "举例分析具体情境，再对照原理检验结论。"
        for key, answer in (("多选题", "AC"), ("判断题", "正确"), ("单选题", "B"),
                            ("填空题", "甲|乙"), ("简答题", "简短回答")):
            if key in prompt:
                return answer
        raise AssertionError(prompt)


def main(hours):
    started = monotonic()
    tracemalloc.start()
    course = dict(course_id="1", clazzid="2")
    scope = make_scope("42", course)
    provider = Provider()
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        path = Path(tmp) / "test.db"
        with pw.chromium.launch() as recorder:
            clip = recorder.new_context(offline=True).new_page().evaluate(RECORD, "video/webm;codecs=vp8")

        def serve(route):
            pages = {
                "/mycourse/studentstudy": PLAYER.replace("__CLIP__", clip) + CARDS,
                "/ananas/modules/work/index.html": QUIZ.replace("window.sent++;",
                    "localStorage.quiz=Number(localStorage.quiz||0)+1;window.sent++;"),
                "/topicdetail": TOPIC.replace("window.sent++;",
                    "localStorage.topic=Number(localStorage.topic||0)+1;window.sent++;")
            }
            body = pages.get(urlsplit(route.request.url).path)
            if body is None:
                return route.abort()
            route.fulfill(content_type="text/html; charset=utf-8", body=body)

        count = 0
        while count < 2 or monotonic()-started < hours*3600:
            with pw.chromium.launch() as browser:
                ctx = browser.new_context(offline=True, service_workers="block")
                ctx.route("**/*", serve)
                ctx.add_cookies([dict(name="_uid",url=HOST,value="42")])
                web = ChaoxingBrowser(ctx,course,lambda:None,timeout_ms=3500)
                web.current = CHAPTER.key
                web.page.goto(HOST+"/mycourse/studentstudy?chapterId=101")
                web.chapters = lambda: [CHAPTER]
                db = Database(path)
                try:
                    store = ChapterStore(db, scope)
                    if not count:
                        store.save_options(dict(popup=True, quiz=True, discussion=True, auto_submit=True))
                    ai = ChapterAI(lambda: None, provider)
                    web.quiz_handler = ai.answer
                    web.popup_history = PopupHistory(store)
                    tasks = ChapterTasks(web,store,store.options(),ai,lambda:None)
                    def interrupt(reason):
                        raise AssertionError(reason)
                    run = VideoRun(web,scope,VideoStore(db),lambda s:None,lambda:None,interrupt,
                                   timing=Timing(poll=0.1),tasks=tasks,popup_enabled=True)
                    run.run()
                    sends = web.page.evaluate("[localStorage.popup,localStorage.quiz,localStorage.topic]")
                    actual = [int(x or 0) for x in sends]
                    snapshot = run.snapshot
                    print(f"round={count+1} seconds={monotonic()-started:.1f} "
                          f"pythonMiB={tracemalloc.get_traced_memory()[0]/2**20:.1f} pages={len(ctx.pages)} "
                          f"calls={provider.calls} pending={len(snapshot['pending'])} "
                          f"cursor={run.cursor} clicks={actual} states={[r['state'] for r in tasks.rows]}",
                          flush=True)
                    assert not snapshot["pending"] and snapshot["ordinary_done"] == 1, snapshot
                    assert {row["state"] for row in tasks.rows} == {"submitted","replied"}, tasks.rows
                    assert provider.calls == 7 and len(ctx.pages) == 1 and not run.cursor
                    assert actual == ([1,1,1] if count == 0 else [0,0,0])
                    assert not web.page.evaluate("window.wrong")
                    assert not ChapterStore(db,make_scope("43",course)).summaries()
                finally:
                    db.close()
                count += 1
                if count >= 2 and monotonic()-started < hours*3600:
                    web.page.wait_for_timeout(min(30000, max(0,int((hours*3600-monotonic()+started)*1000))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--hours", type=float, default=0)
    main(parser.parse_args().hours)
