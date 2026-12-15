"""只在离线浏览器模拟弹题、嵌套播放器和章节任务。"""
from hashlib import sha256
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_video_browser as fixtures
from src.video.models import NeedsUser, QuizUncertain, VideoQuiz, task_resource


class ChapterMediaTest(unittest.TestCase):
    setUpClass = classmethod(fixtures.BrowserTest.setUpClass.__func__)
    setUp = fixtures.BrowserTest.setUp
    route = fixtures.BrowserTest.route

    def test_distinguishes_classroom_quizzes_and_non_actionable_attachments(self):
        self.cards["101"] = """
          <div class="ans-cc">
            <iframe module="work" jobid="q1" srcdoc="<div>课堂测试</div>"></iframe>
            <iframe module="work" jobid="q2" srcdoc="<iframe srcdoc='章节练习'></iframe>"></iframe>
            <iframe module="work" jobid="q3" srcdoc="<h2>习题四</h2><div class=questionLi>题目</div>"></iframe>
            <iframe module="work" jobid="w1" data-work-id="33" srcdoc="<h3>提交作业</h3>"></iframe>
            <iframe module="work" jobid="w2" srcdoc="<header>期末考试</header><h2>章节测验</h2>"></iframe>
            <iframe module="insertdoc" jobid="doc" title="课堂测试.pdf"></iframe>
            <iframe module="audio" jobid="music"></iframe>
            <iframe module="read" jobid="read"></iframe>
            <iframe module="work" jobid="ambiguous" srcdoc="<div class=questionLi><h2>课堂测试</h2></div>"></iframe>
            <iframe module="unknown" data-jobid="d" srcdoc="<div data-topic-id=88>讨论</div>"></iframe>
          </div>"""
        chapter = self.adapter.chapters()[0]
        rows = self.adapter.items(chapter)
        self.assertEqual([r.kind for r in rows], ["quiz"]*3 + ["other"]*6 + ["discussion"])
        self.assertEqual([r.task_type for r in rows[3:-1]],
                         ["homework", "exam", "document", "audio", "reading", "other"])
        self.assertTrue(rows[6].title.startswith("音频"))
        self.assertTrue(rows[7].title.startswith("阅读"))
        self.assertEqual(rows[0].key, ":" + sha256(b"q1").hexdigest()[:24])
        self.assertFalse(rows[0].legacy_key)
        for item in rows[3:-1]:
            with self.assertRaises(NeedsUser):
                self.adapter.task_root(chapter, item)

    def test_legacy_object_id_must_be_unique(self):
        def card(ident, oid):
            return f"""<div class="ans-attach-ct"><i class="ans-job-icon" aria-label="任务点"></i>
                <iframe module="work" data-work-id="{ident}" objectid="{oid}" srcdoc="<h2>章节测试</h2>"></iframe></div>"""
        self.cards["101"] = card("a", "unique") + card("b", "dup") + card("c", "dup")
        chapter = self.adapter.chapters()[0]
        one, two, three = self.adapter.items(chapter)
        self.assertEqual(one.legacy_key, ":" + sha256(b"unique").hexdigest()[:24])
        self.assertNotEqual(one.legacy_key, one.key)
        self.assertEqual((two.legacy_key, three.legacy_key), ("", ""))

    def test_weak_homework_signals_do_not_hide_a_quiz_or_change_its_legacy_key(self):
        self.cards["101"] = """
          <section class="ans-cc">
            <iframe module="work" class="ans-homework" jobid="legacy"
              srcdoc="<h2>章节测验</h2><p>作业要求</p><em>提交作业提示</em><div class=TiMu>题干</div>"></iframe>
            <div class="ans-attach-ct"><i class="ans-job-icon"></i>
              <iframe class="ans-homework" module="work" objectid="opaque" data-work-id="7"
                srcdoc="<h2>课堂测试</h2><span>作业说明</span><div class=TiMu>题目</div>"></iframe>
            </div>
            <iframe jobid="strong" module="work"
              srcdoc="<h2>章节测验</h2><button>提交作业</button><div class=TiMu>题干</div>"></iframe>
            <iframe jobid="mixed" module="work"
              srcdoc="<h2>章节测验</h2><h3>期末考试</h3><div class=TiMu>题干</div>"></iframe>
            <iframe jobid="idonly" module="work" data-work-id="42"
              srcdoc="<div class=TiMu>章节测验</div>"></iframe>
          </section>"""
        chapter = self.adapter.chapters()[0]
        rows = self.adapter.items(chapter)
        self.assertEqual([r.task_type for r in rows], ["quiz","quiz","homework","exam","other"])
        self.assertEqual(rows[0].key, ":" + sha256(b"legacy").hexdigest()[:24])
        self.assertEqual(rows[1].key, ":" + sha256(b'other:["opaque","","","",""]').hexdigest()[:24])
        self.assertEqual(rows[1].legacy_key, ":" + sha256(b"opaque").hexdigest()[:24])
        self.assertEqual(rows[1].resource, task_resource("quiz", "7"))
        for item in rows[2:]:
            with self.assertRaises(NeedsUser):
                self.adapter.task_root(chapter, item)

    def test_shared_work_path_requires_the_matching_module_and_chapter_context(self):
        # 同一个入口既可以是独立作业，也可以嵌在章节卡片里，尤其是视频后的第二个页签。
        self.extra = """<button class="active" id="dct1">视频</button>
           <button id="dct2" onclick="dct1.className='';this.className='active';
             document.querySelector('#iframe').src='/mooc-ans/knowledge/cards?knowledgeid=101&tab=2'">
             2 章节测验</button>"""
        back = """<div class="ans-cc">
            <iframe jobid="paper" src="/ananas/modules/work/index.html"
              data='{"workid":"0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f0f","title":"第一份练习"}'></iframe>
            <iframe jobid="standalone" module="work" src="/mooc-ans/work/doHomeWorkNew?workId=51"></iframe>
            <iframe jobid="real" module="work" src="/homework/index?workId=52"></iframe>
            <iframe jobid="bare" module="work" srcdoc="<p>资料</p>"></iframe>
            <iframe jobid="button" module="work"
              srcdoc="<button>提交作业</button><div class=TiMu>题目</div>"></iframe>
            </div>"""
        self.cards["101"] = ('<section class="ans-cc"></section><script>'
            'document.querySelector(".ans-cc").innerHTML=location.search.endsWith("tab=2")?'
            + repr(back) + ':' + repr(fixtures.video("video", "任务点已完成")) + ';</script>')
        adapter = self.adapter
        adapter.timeout = 5000
        quiz = ('<span class="TestTitle_name">章节测验</span><span>待完成</span>'
                '<div class="TiMu newTiMu">题干</div><button>提交</button>')
        def respond(route):
            if "/ananas/modules/work/" in route.request.url:
                html = """<p>作业说明</p><iframe id="paper"></iframe>
                    <script>setTimeout(()=>paper.src="/mooc-ans/work/doHomeWorkNew?workId=50",1150)</script>"""
            elif "/work/doHomeWorkNew" in route.request.url or "/homework/" in route.request.url:
                number = route.request.url.split("workId=")[-1]
                html = quiz + f'<input type="hidden" id="workId" value="{number}">'
            else:
                return self.route(route)
            route.fulfill(content_type="text/html; charset=utf-8", body=html)
        adapter.context.route("**/*", respond)
        chapter = adapter.chapters()[0]
        rows = adapter.items(chapter)
        self.assertEqual([r.task_type for r in rows], ["video","quiz","homework","homework","other","homework"])
        self.assertEqual(rows[1].resource, task_resource("quiz", "50"))
        self.assertEqual(rows[1].title, "第一份练习")
        self.assertEqual(rows[1].key, "dct2:" + sha256(b"paper").hexdigest()[:24])
        form = adapter.task_root(chapter, rows[1])
        self.assertTrue(adapter.is_chapter_quiz(chapter, rows[1], form))
        self.assertFalse(adapter.is_chapter_quiz(chapter, rows[1], form.parent_frame))
        form.locator("#workId").evaluate("node => node.value='51'")
        self.assertFalse(adapter.is_chapter_quiz(chapter, rows[1], form))
        form.locator("#workId").evaluate("node => node.value='50'")
        form.locator("button").evaluate("node => node.textContent='提交作业'")
        self.assertFalse(adapter.is_chapter_quiz(chapter, rows[1], form))
        form.evaluate("""() => {
            document.querySelector('button').remove();
            document.querySelector('.TiMu').remove();
            document.querySelector('span:last-of-type').textContent='已提交，待批阅';
        }""")
        self.assertTrue(adapter.is_chapter_quiz(chapter, rows[1], form))
        self.assertEqual(adapter.task_root(chapter, rows[1]), form)
        form.locator("#workId").evaluate("node => node.value='52'")
        self.assertFalse(adapter.is_chapter_quiz(chapter, rows[1], form))

    def test_unmarked_and_marked_copies_and_segments(self):
        player = ('<iframe class="ans-insertvideo-online" objectid="same" data-cliptime="1,10" '
                  'src="/ananas/modules/video/index.html?slot=1&token=first"></iframe>')
        jobs = fixtures.video("A").replace("object-A", "same") + fixtures.video("B").replace("object-B", "same")
        self.cards["101"] = '<section class="ans-cc">' + player + jobs + '</section>'
        self.cards["102"] = (player.replace("first", "second") + player.replace("1,10", "10,20")
                             + '<video id="a"></video><video id="b"></video>')
        ad = self.adapter
        one, two, _ = ad.chapters()
        ordinary, first, second = ad.items(one)
        self.assertEqual([ordinary.kind, first.kind, second.kind], ["ordinary", "video", "video"])
        self.assertTrue(ordinary.resource)
        self.assertNotEqual(first.key, second.key)
        self.assertEqual(first.resource, "")
        again, other, no_id, also_no_id = ad.items(two)
        self.assertEqual(ordinary.resource, again.resource)
        self.assertNotEqual(ordinary.resource, other.resource)
        self.assertEqual((no_id.resource, also_no_id.resource), ("", ""))
        self.assertNotEqual(no_id.key, also_no_id.key)

    def test_delayed_nested_video(self):
        self.cards["101"] = """
            <div class="ans-cc"><iframe width="530" height="340" objectid="media"
              srcdoc="<iframe width='455' height='300' src='/ananas/modules/video/index.html'></iframe>">
            </iframe></div>"""
        ad = self.adapter
        chapter = ad.chapters()[0]
        (item,) = ad.items(chapter)
        self.assertEqual(item.kind, "ordinary")
        self.assertTrue(item.resource)
        ad.play(chapter, item)
        self.assertFalse(ad.poll()["paused"])
        ad.pause()

    def test_mixed_wrapper_and_untyped_attachments(self):
        self.cards["101"] = """
          <section class="ans-cc">
            <div class="ans-attach-ct"><i class="ans-job-icon" aria-label="任务点已完成"></i>
              <iframe jobid="marked" srcdoc="<div><video controls></video></div>"></iframe>
              <div class="ans-discussion" data-topic-id="d">
                <a href="/topicdetail?topicId=d">讨论 怎样运用</a>
              </div>
            </div>
            <div class="ans-attach-ct"><iframe module="work" jobid="quiz" objectid="opaque"
              srcdoc="<h3>章节测验</h3><div class=questionLi>第一题</div>"></iframe></div>
            <div class="ans-attach-ct" hidden><video></video></div>
          </section>"""
        ad = self.adapter
        chapter = ad.chapters()[0]
        video, topic, quiz = ad.items(chapter)
        self.assertEqual((video.kind, video.passed), ("video", True))
        self.assertEqual((topic.kind, topic.passed), ("discussion", None))
        self.assertEqual((quiz.kind, quiz.resource), ("quiz", ""))
        self.assertEqual(ad.task_root(chapter, quiz).locator(".questionLi").inner_text(), "第一题")

    def test_ordinary_video_then_quiz_regardless_of_catalog_count(self):
        # 复现 1.1。上传的普通视频也可能在 iframe 中附带 jobid。
        self.extra = """<button class="active" id="dct1" onclick="tab(this,'101')">视频</button>
           <button id="dct2" onclick="tab(this,'202')">章节测验</button>
           <script>function tab(b,k){document.querySelector('.active').className='';
           b.className='active';document.getElementById('iframe').src='/mooc-ans/knowledge/cards?knowledgeid=101&tab='+k;}
           </script>"""
        front = ('<div class="ans-attach-ct"><iframe class="ans-insertvideo-online" '
                 'objectid="material" jobid="generic" src="/ananas/modules/video/index.html"></iframe></div>')
        back = '<section class="ans-quiz" data-work-id="9"><div class="questionLi">第一题</div></section>'
        self.cards["101"] = ('<section class="ans-cc">正文</section><script>setTimeout(()=>{'
                             'document.querySelector(".ans-cc").innerHTML=location.search.endsWith("202")?'
                             + repr(back) + ':' + repr(front) + '},600)</script>')
        ad = self.adapter
        for count in ("0", "1", "已完成"):
            with self.subTest(count=count):
                self.catalog = fixtures.CATALOG.replace('catalog_task">2', 'catalog_task">' + count)
                chapter = ad.chapters()[0]
                video, quiz = ad.items(chapter)
                self.assertEqual((video.kind, quiz.kind), ("ordinary", "quiz"))
                self.assertTrue(video.resource)
                self.assertEqual(ad.task_root(chapter, quiz).inner_text(), "第一题")
        ad.play(chapter, video)
        self.assertEqual(ad.tab, "dct1")
        self.assertFalse(ad.poll()["paused"])
        ad.pause()

    def test_tabs_embedded_quiz_and_discussion(self):
        self.extra = """<button class="active" id="dct1" onclick="tab(this,'101')">视频</button>
           <button id="dct2" onclick="tab(this,'202')">章节测验</button>
           <script>function tab(b,k){document.querySelector('.active').className='';
           b.className='active';document.getElementById('iframe').src='/mooc-ans/knowledge/cards?knowledgeid=101&tab='+k;}
           </script>"""
        front = (fixtures.video("A", "任务点已完成") +
                 '<div class="ans-attach-ct"><a class="ans-discussion" data-topic-id="123">讨论 话题一</a></div>')
        back = ('<div class="ans-attach-ct"><div class="ans-job-icon" aria-label="任务点未完成"></div>'
                '<iframe module="work" jobid="W" data-work-id="123" '
                'srcdoc="<iframe srcdoc=\'&lt;div class=questionLi&gt;第一题&lt;/div&gt;\'></iframe>"></iframe></div>'
                '<div class="ans-attach-ct" data-jobid="X"><iframe module="exam" data-work-id="e" '
                'srcdoc="考试"></iframe></div>')
        self.cards["101"] = ('<section class="ans-cc"></section><script>setTimeout(()=>{'
                             'document.querySelector(".ans-cc").innerHTML=location.search.endsWith("202")?'
                             + repr(back) + ':' + repr(front) + '},240)</script>')
        ad = self.adapter
        chapter = ad.chapters()[0]
        video, topic, quiz, exam = ad.items(chapter)
        self.assertEqual([video.kind, topic.kind, quiz.kind, exam.kind], ["video", "discussion", "quiz", "other"])
        self.assertEqual(topic.resource, task_resource("discussion", "123"))
        self.assertEqual(quiz.resource, task_resource("quiz", "123"))
        self.assertEqual(ad.task_root(chapter, quiz).locator(".questionLi").inner_text(), "第一题")
        self.assertEqual(ad.task_root(chapter, topic).inner_text(), "讨论 话题一")
        self.assertEqual(ad.tab, "dct1")
        ad.page.locator("#dct2").click()
        with self.assertRaises(NeedsUser):
            ad.guard_task(chapter, topic)

    def test_inline_tabs_keep_old_panel_in_dom(self):
        self.cards["101"] = """
            <section class="ans-cc">
              <div role="tablist">
                <button role="tab" id="v1" aria-selected="true" onclick="selectPanel(true)">1 视频</button>
                <button role="tab" id="q2" onclick="selectPanel(false)">2 章节测验</button>
              </div>
              <div id="movie"><video controls></video></div>
              <div id="test" style="display:none"><div class="ans-quiz" data-work-id="W">章节测验</div></div>
            </section>
            <script>function selectPanel(video){
                v1.setAttribute('aria-selected',video);q2.setAttribute('aria-selected',!video);
                movie.style.display=video?'block':'none';test.style.display=video?'none':'block';
            }</script>"""
        ad = self.adapter
        chapter = ad.chapters()[0]
        video, quiz = ad.items(chapter)
        self.assertEqual((video.kind, quiz.kind), ("ordinary", "quiz"))
        self.assertEqual(ad.task_root(chapter, quiz).inner_text(), "章节测验")
        self.assertEqual(ad.items(chapter, tabs_for={"q2"}), [quiz])
        self.assertEqual(ad.items(chapter, tabs_for={"dct2"}), [])
        self.assertEqual(ad.tab, "q2")
        self.assertEqual([item.kind for item in ad.items(chapter)], ["ordinary", "quiz"])

    def _popup(self, type_name="判断题", options=("对", "错"), *, submit=None):
        self.cards["101"] = fixtures.video("A") + '<button onclick="sessionStorage.other=1">提交</button>'
        ad = self.adapter
        chapter = ad.chapters()[0]
        item = ad.items(chapter)[0]
        ad.play(chapter, item)
        ad.pause()
        player = ad.page.frames[-1]
        controls = "".join(f'<li class="ans-videoquiz-opt"><label><input type="'
                           f'{"checkbox" if type_name == "多选题" else "radio"}" name="q">'
                           f'{chr(65+i)}、{text}</label></li>' for i, text in enumerate(options))
        html = f'<div>{type_name}</div><p class="tkTopic">问题一</p>{controls}<button id="videoquiz-submit">提交</button>'
        handler = submit or """box.innerHTML='<button>继续学习</button>';
            box.querySelector('button').onclick = ()=>{box.hidden=true; document.querySelector('video').play()};"""
        player.evaluate("""html=>{
            const box=document.querySelector('.ans-videoquiz');
            box.hidden=false; box.innerHTML=html;
            box.querySelector('button').onclick=()=>{
               sessionStorage.sent=Number(sessionStorage.sent || 0)+1;
               sessionStorage.picked=[...box.querySelectorAll('input')].map(i=>Number(i.checked)).join('');
               """ + handler + """};
            }""", html)
        return player

    def test_popup_judgement_resumes_and_verifies(self):
        player = self._popup(options=("错", "对"))
        seen = []
        ad = self.adapter
        ad.quiz_handler = lambda q: seen.append((q.type_name, q.stem, q.options)) or "B"
        ad.before_quiz_submit = lambda: seen.append("verified")
        state = ad.poll()
        self.assertTrue(not state["paused"] or state["ended"])
        self.assertEqual(seen, [("判断题", "问题一", ["错", "对"]), "verified"])
        self.assertEqual(player.evaluate("({...sessionStorage})"), {"sent": "1", "picked": "01"})

    def test_popup_multiple_answers_and_reject_invalid(self):
        player = self._popup("多选题", ("苹果", "香蕉", "橘子"))
        ad = self.adapter
        for text in ("C", "DD", "ABCD"):
            ad.quiz_handler = lambda q: text
            with self.assertRaises(VideoQuiz):
                ad.poll()
        self.assertIsNone(player.evaluate("sessionStorage.sent"))
        ad.quiz_handler = lambda q: "AC"
        ad.poll()
        self.assertEqual(player.evaluate("sessionStorage.picked"), "101")

    def test_popup_changed_or_wrong_selection_must_not_send(self):
        player = self._popup("单选题", ("正", "负", "零"))
        ad = self.adapter
        ad.quiz_handler = lambda q: "C"
        ad.before_quiz_submit = lambda: player.locator("input").first.click()
        with self.assertRaisesRegex(VideoQuiz, "回读"):
            ad.poll()
        ad.before_quiz_submit = None
        with self.assertRaisesRegex(VideoQuiz, "已有"):
            ad.poll()
        ad.quiz_handler = lambda q: player.locator(".tkTopic").evaluate("e=>{e.textContent='问题二'}") or "A"
        with self.assertRaisesRegex(VideoQuiz, "变化"):
            ad.poll()
        self.assertIsNone(player.evaluate("sessionStorage.sent"))

    def test_popup_ambiguous_feedback_does_not_resend(self):
        player = self._popup(submit="return;")
        self.adapter.quiz_handler = lambda q: "A"
        for _ in range(2):
            with self.assertRaises(QuizUncertain):
                self.adapter.poll()
        with self.assertRaises(VideoQuiz):
            self.adapter.resume_after_quiz()
        player.locator(".ans-videoquiz").evaluate("box => box.hidden = true")
        self.adapter.resume_after_quiz()
        state = self.adapter.poll()
        self.assertTrue(not state["paused"] or state["ended"])
        self.assertEqual(player.evaluate("sessionStorage.sent"), "1")

    def test_resume_success_feedback_only_without_sending_or_answering_again(self):
        player = self._popup()
        self.adapter.quiz_handler = lambda q: self.fail("不应调用模型")
        player.locator(".ans-videoquiz").evaluate("""box=>{
            box.innerHTML='回答正确<button>继续播放</button>';
            box.querySelector('button').onclick=()=>{
                box.hidden=true; document.querySelector('video').play();
            };
        }""")
        state = self.adapter.poll()
        self.assertTrue(not state["paused"] or state["ended"])
        self.assertIsNone(player.evaluate("sessionStorage.sent"))

    def test_popup_control_signal_aborts_before_send(self):
        player = self._popup()
        def stop():
            raise InterruptedError
        self.adapter.quiz_handler = lambda q: "A"
        self.adapter.before_quiz_submit = stop
        with self.assertRaises(InterruptedError):
            self.adapter.poll()
        self.assertIsNone(player.evaluate("sessionStorage.sent"))

    def test_popup_switched_chapter_must_not_send(self):
        player = self._popup()
        ad = self.adapter
        ad.quiz_handler = lambda q: "A"
        ad.before_quiz_submit = lambda: ad.page.locator("#cur101").evaluate("n=>n.id='cur102'")
        with self.assertRaises(NeedsUser):
            ad.poll()
        self.assertIsNone(player.evaluate("sessionStorage.sent"))


if __name__ == "__main__":
    unittest.main()
