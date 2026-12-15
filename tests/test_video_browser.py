"""在完全离线的 Chromium 中验证章节、卡片、播放器与任务图标的对应关系。"""
from pathlib import Path
import os
import sys
import unittest
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.video.browser import ChaoxingBrowser
from src.video.models import Blocked, NeedsUser
from src.video.runner import Timing, VideoRun
from src.video.storage import VideoStore
from src.db.db import Database


HOST = "https://mooc1.chaoxing.com"
CATALOG = """
<div class="chapter_item"><span class="chapter_Thats_bnt">引言</span></div>
<div class="chapter_item" title="绪论" id="cur101" onclick="toOld('1','101','2',0)">
  <div class="catalog_title"><div class="catalog_name newCatalog_name">
  <a class="clicktitle"><span class="catalog_sbar">2.1</span>绪论</a></div>
  <div class="catalog_task">2</div></div>
</div>
<div class="chapter_item" title="测试" id="cur102" onclick="toOld('1','102','2',0)">测试</div>
<div class="chapter_item locked" title="锁定" id="cur103" onclick="toOld('1','103','2',0)">锁定</div>
<script>
function toOld(course,kid){ top.location.href='/mycourse/studentstudy?chapterId='+kid; }
</script>
"""


def study(code, extra=""):
    def row(ident, title):
        active = 'posCatalog_active' if ident == code else ''
        return f'<div id="cur{ident}" class="posCatalog {active}"><a class="posCatalog_name" href="?chapterId={ident}">{title}</a></div>'
    return (row("101", "绪论") + row("102", "测试") + extra +
            f'<iframe id="iframe" width="720" height="550" src="/mooc-ans/knowledge/cards?knowledgeid={code}"></iframe>')


def video(key, status="任务点未完成", name="片段"):
    return f"""
    <div class="ans-attach-ct videoContainer">
        <div class="ans-job-icon ans-job-video ans-job-icon-clear" aria-label="{status}"></div>
        <iframe title="{name}" class="ans-attach-online ans-insertvideo-online" width="320" height="190"
            objectid="object-{key}" jobid="{key}" src="/ananas/modules/video/index.html?slot={key}"></iframe>
    </div>"""


PLAYER = """
<style>*{margin:0}</style>
<div class="video-js">
  <video controls width="300" height="155" src="CLIP"></video>
  <button class="vjs-big-play-button" onclick="document.querySelector('video').play()">播放</button>
  <div hidden class="ans-videoquiz">请回答</div>
</div>
"""

# 直接在本地录制约半秒的 WebM。无需网络、账号或外部视频文件。
RECORD = """() => new Promise(resolve => {
const canvas = document.createElement("canvas");
const context = canvas.getContext('2d'), stream = canvas.captureStream(15);
const recorder = new MediaRecorder(stream, {mimeType: "video/webm;codecs=vp8"});
const chunks=[];
recorder.ondataavailable = event => chunks.push(event.data);
recorder.onstop = () => {
  const reader = new FileReader();
  reader.onload = () => resolve(reader.result);
  reader.readAsDataURL(new Blob(chunks, {type:"video/webm"}));
  stream.getTracks().forEach(t=>t.stop());
};
recorder.start();
let i=0;
const timer = setInterval(()=>{
  context.fillStyle = i%2?"red":"yellow"; context.fillRect(0,0,320,150);
  if (++i === 10) { clearInterval(timer); recorder.stop(); }
},70);
})
"""


class BrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bundled = ROOT / "build" / "pw_browsers"
        if bundled.is_dir():
            os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(bundled))
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)
        page = cls.browser.new_page(offline=True)
        cls.player = PLAYER.replace("CLIP", page.evaluate(RECORD))
        page.close()

    def setUp(self):
        ctx = self.browser.new_context(offline=True, service_workers="block")
        self.addCleanup(ctx.close)
        ctx.set_default_timeout(2200)
        self.cards = {"101": video("A", "任务点已完成") + video("B"),
                      "102": '<div class="ans-attach-ct"><i class="ans-job-icon" aria-label="任务点未完成"></i>'
                             '<iframe jobid="C" module="work" srcdoc="<button>提交作业</button>"></iframe></div>'}
        self.extra = ""
        self.behavior = ""
        self.study_page = study
        self.catalog = CATALOG
        self.pages = []
        ctx.route("**/*", self.route)
        self.adapter = ChaoxingBrowser(ctx, {"href": HOST + "/visit/entry"}, lambda: None, timeout_ms=2500)

    def route(self, route):
        parts = urlsplit(route.request.url)
        path, params = parts.path, parse_qs(parts.query)
        self.pages.append(path)
        if path == "/visit/entry":
            html = """<li dataname="zj" onclick="document.querySelector('iframe').src='/mycourse/studentcourse'">
              <a title="章节">章节</a></li><iframe id="frame_content-zj"></iframe>"""
        elif path == "/mycourse/studentcourse":
            html = self.catalog
        elif path == "/mycourse/studentstudy":
            html = self.study_page(params["chapterId"][0], self.extra)
        elif path == "/mooc-ans/knowledge/cards":
            html = self.cards[params["knowledgeid"][0]]
        elif path == "/ananas/modules/video/index.html":
            html = self.player + self.behavior
        else:
            route.abort()
            return
        route.fulfill(content_type="text/html; charset=utf-8", body=html)

    def test_catalog_cross_section_and_multiple_tasks(self):
        adapter = self.adapter
        chapters = adapter.chapters()
        self.assertEqual([(c.key, c.title, c.locked) for c in chapters],
                         [('101', '2.1 绪论', False), ('102', '测试', False), ('103', '锁定', True)])
        one, two = adapter.items(chapters[0])
        self.assertEqual([one.kind, two.kind], ["video", "video"])
        self.assertNotEqual(one.key, two.key)
        self.assertEqual((one.passed, two.passed), (True, False))
        self.assertFalse(adapter.passed(chapters[0], two))
        self.cards["101"] = video("B", "任务点已完成") + video("A", "任务点已完成")
        self.assertTrue(adapter.passed(chapters[0], two, refresh=True))
        self.assertEqual(adapter.items(chapters[1])[0].kind, "other")
        self.assertEqual(self.pages.count("/visit/entry"), 1)
        with self.assertRaises(NeedsUser):
            adapter.items(chapters[2])

    def test_physical_video_pause_resume_and_quiz(self):
        ad = self.adapter
        chapter = ad.chapters()[0]
        item = ad.items(chapter)[1]
        f1, f2 = [f for f in ad.page.frames if "/ananas/modules/video" in f.url]
        f2.wait_for_function("document.querySelector('video').readyState >= 2")
        ad.play(chapter, item)
        f2.wait_for_function("!document.querySelector('video').paused")
        ad.pause()
        self.assertTrue(ad.poll()["paused"])
        ad.resume()
        f2.wait_for_function("document.querySelector('video').ended", timeout=4000)
        self.assertGreater(ad.poll()["position"], 0)
        self.assertTrue(ad.poll()["ended"])
        self.assertEqual(f1.locator("video").evaluate("v => v.currentTime"), 0)
        self.assertFalse(ad.passed(chapter, item))
        ad.play(chapter, item)
        f2.wait_for_function("!document.querySelector('video').ended")
        f2.locator(".ans-videoquiz").evaluate("n => n.hidden=false")
        with self.assertRaisesRegex(NeedsUser, "弹题"):
            ad.poll()
        ad.pause()

    def test_tabs_and_unconfirmed(self):
        self.extra = """<button class="active" id="dct1" onclick="tab(this,'101')">课件</button>
           <button id="dct2" onclick="tab(this,'202')">视频</button>
           <script>function tab(b,k){document.querySelector('.active').className='';
           b.className='active';document.getElementById('iframe').src='/mooc-ans/knowledge/cards?knowledgeid=101&tab='+k;}
           </script>"""
        self.cards["101"] = ('<div class="ans-cc"></div><script>setTimeout(()=>{'
                             'document.querySelector(".ans-cc").innerHTML=location.search.endsWith("202")?'
                             + repr(video("B", "任务点").strip()) + ":" + repr(video("A").strip())
                             + '},250)</script>')
        ad = self.adapter
        chapter = ad.chapters()[0]
        first, second = ad.items(chapter)
        self.assertNotEqual(first.key, second.key)
        self.assertIsNone(second.passed)
        self.assertFalse(ad.passed(chapter, first))
        self.assertEqual(ad.page.locator('.active').get_attribute("id"), "dct1")

    def test_pause_auth_and_control_flow(self):
        ad = self.adapter
        ad.pause()
        self.catalog = '<div role="dialog">登录已失效，请重新登录</div>'
        with self.assertRaisesRegex(Blocked, "登录"):
            ad.chapters()
        ad.pause()
        ad.show()
        calls = []
        def stop():
            calls.append(1)
            raise InterruptedError
        ad.checkpoint = stop
        with self.assertRaises(InterruptedError):
            ad.chapters()
        self.assertEqual(calls, [1])

    def test_delay_ordinary_video_and_unresolved_task(self):
        self.cards["101"] = '<section class="ans-cc"><video></video></section><script>setTimeout(()=>document.querySelector("section").innerHTML+=' + repr(video("A").strip()) + ',300)</script>'
        self.cards["102"] = '<div class="ans-attach-ct"><div class="ans-job-icon"></div><iframe srcdoc=""></iframe></div>'
        first, second, _ = self.adapter.chapters()
        self.assertEqual([i.kind for i in self.adapter.items(first)], ["ordinary", "video"])
        self.assertEqual(self.adapter.items(second)[0].kind, "unknown")

    def test_sidebar_with_stale_top_url_and_empty_summary(self):
        self.catalog = self.catalog.replace(">测试</div>", '>测试<span class="catalog_task">0</span></div>')
        self.cards["102"] = '<article><p>本章小结。</p></article>'
        self.study_page = lambda code, extra: """
          <div class="posCatalog_select posCatalog_active" id="cur101">
            <span class="posCatalog_name" title="绪论" onclick="change(this,101)">绪论</span>
          </div>
          <div class="posCatalog_select" id="cur102">
            <span class="posCatalog_name" title="小结" onclick="change(this,102)">小结</span>
          </div>
          <iframe id="iframe" src="/mooc-ans/knowledge/cards?knowledgeid=101"></iframe>
          <script>function change(el,k) {
             document.querySelector('.posCatalog_active').classList.remove('posCatalog_active');
             el.parentElement.classList.add('posCatalog_active');
             setTimeout(()=>document.getElementById('iframe').src='/mooc-ans/knowledge/cards?knowledgeid='+k,250);
          }</script>"""
        ad = self.adapter
        first, second, _ = ad.chapters()
        self.assertEqual(len(ad.items(first)), 2)
        self.assertEqual(ad.items(second), [])
        self.assertTrue(ad.page.url.endswith("=101"))
        self.cards["102"] = video("B")
        ad.page.frame_locator("#iframe").locator("article").evaluate("el=>location.reload()")
        ad.page.frame_locator("#iframe").locator(".ans-job-icon").wait_for(state="attached")
        item = ad.items(second)[0]
        self.assertFalse(item.passed)
        self.assertFalse(ad.passed(second, item, refresh=True))
        self.assertEqual(ad.page.locator(".posCatalog_active").get_attribute("id"), "cur102")
        self.assertEqual(self.pages.count("/visit/entry"), 1)

    def test_ordinary_attachment_and_inner_frame_are_not_jobs(self):
        self.catalog = self.catalog.replace(">测试</div>",
            '>测试<div class="catalog_task"><div class="catalog_state icon_yiwanc">已完成</div></div></div>')
        self.cards["102"] = """
            <body class="x-body x-webkit x-safari">
              <div class="ans-cc"><div class="ans-attach-ct">
                <iframe id="iframe" class="ans-attach-online insertdoc-online-ppt"
                  objectid="example" data='{"name":"本章小结","jobid":null}'
                  srcdoc="<div>演示文档</div>"></iframe>
              </div></div>
              <input type="hidden">
            </body>"""
        chapters = self.adapter.chapters()
        self.assertEqual(self.adapter.items(chapters[1]), [])

    def _offline_video_course(self):
        self.catalog = self.catalog.split('<div class="chapter_item locked"')[0] + """
            <script>function toOld(c,k){top.location.href='/mycourse/studentstudy?chapterId='+k}</script>"""
        self.cards["101"] = (video("A", "任务点已完成", "A") + video("B", name="B")
                             + video("C", name="C"))
        self.cards["102"] = video("D", name="D") + video("E", name="E")
        db = Database(":memory:")
        self.addCleanup(db.close)
        return VideoStore(db), "f" * 64

    def test_offline_course_from_catalog_to_restart(self):
        # 离线页面有五段真实 WebM 和一项测验。仅本测试夹具更新自己的模拟状态。
        quiz = self.cards["102"].replace('jobid="C"', 'jobid="quiz"')
        store, scope = self._offline_video_course()
        self.cards["102"] += quiz
        self.behavior = """
          <script>
            const name = new URL(location).searchParams.get('slot');
            const player = document.querySelector('video');
            player.onplaying = () => {
              sessionStorage[name] = Number(sessionStorage[name] || 0) + 1;
              if (name === 'C') {
                player.pause();
                document.querySelector('.ans-videoquiz').hidden = false;
              }
            };
            player.onended = () => {
              if (name === 'B' || (name === 'D' && sessionStorage.D === '2')) {
                const icon = frameElement.parentNode.querySelector('.ans-job-icon');
                icon.setAttribute('aria-label','任务点已完成');
              }
            };
          </script>
        """
        def run():
            results = []
            VideoRun(self.adapter, scope, store, results.append, lambda: None, self.fail,
                     timing=Timing(poll=0.07, stall=5, checks=(0.1, 0.05))).run()
            return results[-1]
        final = run()
        self.assertEqual((final["done"], final["total"]), (3, 5))
        self.assertTrue(final["complete_scan"])
        self.assertCountEqual([e["kind"] for e in final["pending"]], ["other", "manual", "failed"])
        self.assertEqual(self.adapter.page.evaluate("({...sessionStorage})"),
                         {"B": "1", "C": "1", "D": "2", "E": "2"})
        # 模拟跨设备完成 C，重开课程后 E 不再进行第二次补播。
        self.cards["101"] = self.cards["101"].replace("任务点未完成", "任务点已完成")
        self.cards["102"] = self.cards["102"].replace("任务点未完成", "任务点已完成", 1)
        again = run()
        self.assertEqual((again["done"], again["total"]), (4, 5))
        self.assertEqual(self.adapter.page.evaluate("sessionStorage.E"), "2")

    def test_retry_selected_videos_across_chapters(self):
        store, scope = self._offline_video_course()
        self.behavior = """
          <script>
            const slot = new URL(location).searchParams.get('slot');
            const player = document.querySelector('video');
            player.onplaying = () => sessionStorage[slot] = Number(sessionStorage[slot] || 0) + 1;
            player.onended = () => frameElement.parentNode.querySelector('.ans-job-icon')
                .setAttribute('aria-label', '任务点已完成');
          </script>
        """
        # 复现 1.2.1 的存档。A、B、C 曾被跳过，D 补播后仍未达标，E 是普通连播断点。
        keys, records, pending = {}, {}, []
        for chapter in self.adapter.chapters():
            section = records[chapter.key] = {}
            for item in self.adapter.items(chapter):
                keys[item.title] = (chapter.key, item.key)
                if item.title == "E":
                    section[item.key] = dict(position=0.25)
                    continue
                if item.title == "D":
                    record = dict(deferred="补播后仍未达标", kind="failed", ended=True, retry=True)
                else:
                    record = dict(deferred="需处理弹题", kind="manual", position=0.1)
                section[item.key] = record
                pending.append(dict(section_id=chapter.key, item_id=item.key, chapter=chapter.title,
                                    title=item.title, kind=record["kind"], reason=record["deferred"]))
        cursor = list(keys["E"])
        store.save(scope, dict(records=records, pending=pending, cursor=cursor, done=0, total=5,
                               complete_scan=False, finished=False, title="E", position=0.25))

        # 同节视频重名且顺序变化后仍按任务标识播放。A 在页面上已达标，直接清掉。
        self.cards["102"] = video("E", name="D") + video("D", name="D")
        run = VideoRun(self.adapter, scope, store, lambda _: None, lambda: None, self.fail,
                       timing=Timing(poll=0.07, stall=5, checks=(0.1, 0.05)))
        selected = [keys[name] for name in "ABD"]
        run.retry(selected)
        self.assertEqual(self.adapter.page.evaluate("({...sessionStorage})"), {"B": "1", "D": "1"})
        saved = store.load(scope)
        self.assertEqual(saved["cursor"], cursor)
        self.assertEqual((saved["title"], saved["position"], saved["finished"]), ("E", 0.25, False))
        self.assertEqual(saved["pending"], [row for row in pending if row["title"] == "C"])
        for section, item in selected:
            self.assertFalse(saved["records"].get(section, {}).get(item))
        for section, item in [keys["C"], keys["E"]]:
            self.assertEqual(saved["records"][section][item], records[section][item])


if __name__ == "__main__":
    unittest.main()
