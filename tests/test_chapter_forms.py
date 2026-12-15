"""完全离线的章节页面。Chromium 仅接收本测试构造的 HTML，不读取真实学习记录。"""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.video.browser import ChaoxingBrowser, _item_key
from src.video.chapter_quiz import ChapterQuiz
from src.video.discussion import Discussion
from src.video.models import AccountChanged, Chapter, NeedsUser, task_resource


HOST = 'https://mooc1.chaoxing.com'
CHAPTER = Chapter("101", "绪论")
CARDS = """
<div class="ans-attach-ct">
  <iframe module="work" data-work-id="31" width="700" height="620"
          src="/ananas/modules/work/index.html?workId=31"></iframe>
</div>
<div class="ans-attach-ct">
  <div class="ans-discussion" data-topic-id="52">
    <a target="_blank" href="/topicdetail?topicId=52">讨论 怎样运用？</a>
  </div>
</div>
<button onclick="window.wrong=true">提交</button>
"""

QUIZ = """
<div data-work-id="31" data-attempt-id="83">
  <h2>章节测验</h2>
  <span id="state">待完成</span>
  <span>题量：5 满分：100</span><span id="left">剩余提交次数：2</span>
  <h3>一、单选题（共1题）</h3>
  <div class="questionLi" data="1" typename="单选题">
    <h3 class="mark_name">1 【单选题】题干一</h3>
    <input id="answertype1" type="hidden" value="0">
    <label><input type="radio" name="a">A. 甲</label>
    <label><input type="radio" name="a">B. 乙</label>
  </div>
  <div class="TiMu" data-question-id="2">
    <div class="Zy_TItle">2 【多选题】题干二</div>
    <ul class="Zy_ulTop" onclick="event.target.classList.toggle('selected')">
      <li>A. 一</li><li>B. 二</li><li>C. 三</li>
    </ul>
  </div>
  <div class="questionLi" data="3">
    <h3 class="mark_name">3.【判断题】题干三</h3>
    <label><input type="radio" name="b">A. 错</label>
    <label><input type="radio" name="b">B. 对</label>
  </div>
  <div class="questionLi" data="4">
    <h3 class="mark_name">4.【填空题】题干四</h3>
    <input type="text"><input type="text">
  </div>
  <div class="questionLi" data="5">
    <h3 class="mark_name">5.【简答题】题干五</h3><textarea></textarea>
  </div>
  <button onclick="window.sent++;document.querySelector('[role=dialog]').hidden=false">提交</button>
  <div role="dialog" hidden>
    确定提交吗？
    <button onclick="window.confirmations++;state.innerText='已提交，待批阅'">确认提交</button>
  </div>
</div>
<script>window.sent=window.confirmations=0</script>
"""
ANSWERS = {'1': 'B', '2': 'AC', '3': 'B', '4': '甲|乙', '5': '简短回答'}

REVIEW_URL = '/mooc-ans/work/selectWorkQuestionYiPiYue?workId=31&workAnswerId=83'
REVIEW_PAGE = """
    <div class="newTestTitle">
      <div class="fl TestTitle_name">章节测验</div>
      <div class="fr testTit_status testTit_status_complete">已完成</div>
    </div>
    <input type="hidden" id="workId" value="31">
    <input type="hidden" id="workAnswerId" value="83">
    <input type="hidden" name="answerId" value="83">
    <div class="TiMu newTiMu"><span>已批阅的原试题</span></div>
    <button onclick="window.top.wrong=true">重做 (剩余 1 次)</button>
"""

TOPIC = """
<section data-topic-id="52">
  <header><h2 class="topic-title">怎样运用？</h2><span>置顶</span>
    <button onclick="window.wrong=true">回复</button></header>
  <div id="counts">共 1 条回复</div>
  <ol class="reply-list" id="posts">
    <li data-uid="10">不应当读取为置顶话题
      <button onclick="window.wrong=true">回复</button>
    </li>
  </ol>
  <div id="pagination"></div>
  <footer>
    <h3>回复话题</h3><textarea placeholder="回复话题" id="draft"></textarea>
    <button onclick="send()">回复</button>
  </footer>
</section>
<script>
window.sent=0;
function send(){
  window.sent++;
  let entry = document.createElement('li');
  entry.dataset.uid='42'; entry.innerText=draft.value;
  posts.append(entry); draft.value=''; counts.innerText='共 2 条回复';
}
</script>
"""


class ChapterFormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bundled = ROOT / 'build' / 'pw_browsers'
        if bundled.is_dir():
            os.environ.setdefault('PLAYWRIGHT_BROWSERS_PATH', str(bundled))
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.ctx = self.browser.new_context(offline=True, service_workers='block')
        self.addCleanup(self.ctx.close)
        self.ctx.set_default_timeout(1800)
        self.ctx.add_cookies([dict(name='_uid', url=HOST, value="42")])
        self.ctx.route("**/*", self.route)
        self.web = ChaoxingBrowser(self.ctx, {"course_id": "1", "clazzid": "2"},
                                    lambda: None, timeout_ms=1800)
        self.web.current = CHAPTER.key
        self.cards, self.quiz, self.topic = CARDS, QUIZ, TOPIC

    def route(self, route):
        path = urlsplit(route.request.url).path
        html = {'/mycourse/studentstudy': self.cards, '/ananas/modules/work/index.html': self.quiz,
                '/topicdetail': self.topic}.get(path)
        if html is None:
            return route.abort()
        route.fulfill(content_type='text/html; charset=utf-8', body=html)

    def form(self, kind):
        self.web.page.goto(HOST + '/mycourse/studentstudy?chapterId=101')
        items = self.web.items(CHAPTER)
        item, = [item for item in items if item.kind == kind]
        self.assertEqual(item.resource, task_resource(kind, '31' if kind == 'quiz' else '52'))
        return (ChapterQuiz if kind == 'quiz' else Discussion)(self.web, CHAPTER, item)

    def test_insertbbs_late_card_bound_to_class_chapter_and_topic(self):
        self.cards = """<div class="ans-attach-ct ans-job-finished">
          <iframe module="insertbbs" data='{"mid":"a12","title":"示例议题"}'
                  src="/ananas/modules/insertbbs/index.html"></iframe></div>"""
        child = '/mooc-ans/bbscircle/chapter?mtopicid=a12&courseid=1&clazzid=2&knowledgeid=101&isJob=false'
        detail = HOST + '/course/topic/v3/bbs/' + 'a'*32 + '/' + 'b'*32 + '/replysList?courseId=1&classId=2'
        card = f"""<div id="topicMainDiv" class="PublicCardBox" data="{detail}">
          <div class="cardRightTit">示例议题</div></div>"""
        self.ctx.route('**/insertbbs/index.html', lambda r: r.fulfill(
            content_type='text/html', body=f'<iframe src="{child}"></iframe>'))
        self.ctx.route('**/bbscircle/chapter?*', lambda r: r.fulfill(
            content_type='text/html; charset=utf-8',
            body=f'<body><script>setTimeout(()=>document.body.innerHTML=`{card}`,200)</script>'))
        self.web.page.goto(HOST + '/mycourse/studentstudy?chapterId=101')
        item, = self.web.items(CHAPTER)
        self.assertEqual((item.kind, item.title, item.passed), ('discussion', '示例议题', None))
        self.assertTrue(item.bbs and item.bbs_optional and item.resource)
        self.assertEqual(item.key, _item_key('', 'insertbbs:a12'))
        self.assertEqual(len(item.bbs_aliases), 2)
        self.assertEqual(item.bbs_aliases[0], _item_key('', 'unknown:1'))
        frame = self.web.task_root(CHAPTER, item)
        self.assertEqual(frame.url, HOST + child)
        self.web.page.evaluate("document.body.prepend(document.createElement('div'))")
        changed, = self.web._cards(settle=False)
        self.assertEqual(changed.item.key, item.key)
        self.assertNotEqual(changed.item.bbs_aliases[1], item.bbs_aliases[1])
        for url in (child.replace('101', '102'), child.replace('a12', 'b34'), child.replace('clazzid=2', 'clazzid=9')):
            frame.evaluate('url => history.replaceState(null, "", url)', url)
            invalid, = self.web._cards(settle=False)
            self.assertEqual((invalid.item.kind, invalid.item.bbs_aliases), ('unknown', ()))
        frame.evaluate('url => history.replaceState(null, "", url)', child.replace('false', 'true'))
        required, = self.web._cards(settle=False)
        self.assertEqual((required.item.kind, required.item.bbs_optional, required.item.bbs_aliases),
                         ('discussion', False, ()))
        frame.locator('.cardRightTit').evaluate("el => el.innerText='换了话题'")
        self.assertEqual(self.web._cards(settle=False)[0].item.kind, 'unknown')

    def test_quiz_roundtrip_scoped_submission_and_confirmation(self):
        with self.form('quiz') as form:
            info = form.read()
            self.assertEqual((info['status'], info['remaining'], info['total'], info['attempt']),
                             ('open', 2, 5, '83'))
            self.assertEqual([q.type_code for q in info['questions']], ['0', '1', '3', '2', '4'])
            self.assertEqual(info['questions'][2].options, ['错', '对'])
            form.fill(ANSWERS)
            self.assertEqual(form.read()['existing'], ANSWERS)
            hooks = []
            form.before_send = lambda: hooks.append(form.frame.evaluate('window.sent'))
            self.assertEqual(form.submit(), 'submitted')
            self.assertEqual(hooks, [0])
            self.assertEqual(form.frame.evaluate('[window.sent, window.confirmations]'), [1, 1])
            self.assertFalse(self.web.page.evaluate('window.wrong'))
            with self.assertRaises(NeedsUser):
                form.submit()

    def test_inline_font_is_scoped_to_visible_question_text_and_checked_again_at_fill(self):
        self.quiz = (self.quiz.replace("题干一", '题干<span class="special">甲<b>乙</b></span>甲')
                     .replace("A. 甲", 'A. <span class="special">甲</span>'))
        self.quiz += """<style id="localFont">
            @font-face {font-family:font-cxsecret;src:url(data:application/font-ttf;charset=utf-8;base64,AQID)}
            .special {font-family:font-cxsecret}
        </style>"""
        with patch('src.video.chapter_quiz.font_map', return_value={'甲':'真','乙':'实'}) as lookup:
            with self.form('quiz') as form:
                q = form.read()['questions'][0]
                self.assertEqual((q.stem, q.options), ('题干真实甲', ['真', '乙']))
                lookup.assert_called_once_with('AQID')
                form.fill(ANSWERS)
                self.assertEqual(form.read()['existing'], ANSWERS)
                self.assertIn('甲乙甲', form.frame.locator('h3.mark_name').first.inner_text())
                form.frame.locator('#localFont').evaluate("n=>n.textContent=n.textContent.replace('AQID','BAUG')")
                lookup.return_value = {'甲':'变','乙':'化'}
                with self.assertRaises(NeedsUser):
                    form.submit()
                self.assertEqual(form.frame.evaluate('window.sent'), 0)

    def test_missing_and_unreadable_quiz_fonts_stop_before_answering(self):
        self.quiz += '<style>.mark_name{font-family:font-cxsecret}</style>'
        with self.form('quiz') as form:
            with self.assertRaises(NeedsUser):
                form.read()
            form.frame.add_style_tag(content='@font-face{font-family:font-cxsecret;src:url(data:font/ttf;base64,AQID)}')
            with self.assertRaises(NeedsUser):
                form.read()
            with patch('src.video.chapter_quiz.font_map', return_value={'甲':'一','题':'\ufffd'}):
                with self.assertRaises(NeedsUser):
                    form.read()
            self.assertEqual(form.frame.evaluate('window.sent'), 0)

    def test_nested_new_quiz_repeated_type_ids_rendered_choices_and_review(self):
        # 外层课件和内层试卷各有独立编号。data 是题型，不能当作题号。
        self.cards = """<div class="ans-attach-ct"><span class="ans-job-icon">任务点</span>
            <iframe jobid="test" data='{"workid":"0123456789abcdef0123456789abcdef"}'
             src="/ananas/modules/work/index.html"></iframe></div>"""
        self.quiz = '<iframe src="/mooc-ans/work/doHomeWorkNew?workId=31"></iframe>'
        paper = """<div class="fl TestTitle_name">章节测验</div><input id="workId" type="hidden" value="31">
            <span id="state">待完成</span><p>题量:4 满分:100.0</p>"""
        for qid, code, name in (("51",0,"单选题"),("52",0,"单选题"),("53",1,"多选题"),("54",3,"判断题")):
            role = "checkbox" if code == 1 else "radio"
            paper += f"""<div class="TiMu newTiMu" data="{code}">
                <div class="Zy_TItle clearfix">【{name}】测试{qid}</div>
                <input type="hidden" name="answer{qid}" id="answer{qid}" value="">
                <input type="hidden" name="answertype{qid}" id="answertype{qid}" value="{code}">
                <ul class="Zy_ulTop w-top fl" aria-hidden="true">"""
            for label, text in zip("ABC", ["错","对"] if code == 3 else ["甲","乙","丙"]):
                paper += f"""<li qid="{qid}" role="{role}" onclick="answer{qid}.value+='{label}'">
                    <label class="before"><span class="num_option">{label}</span></label>
                    <a class="fl after">{text}</a></li>"""
            paper += '<li hidden role="radio">隐藏模板</li></ul></div>'
        paper += """<a class="btnSubmit workBtnIndex" href="javascript:void(0)"
            onclick="window.sent++;state.innerText='已提交'"><span>提交</span></a>
            <script>window.sent=0</script>"""
        self.ctx.route("**/work/doHomeWorkNew?*", lambda r:
                       r.fulfill(content_type='text/html; charset=utf-8', body=paper))
        with self.form("quiz") as form:
            info = form.read()
            self.assertEqual(info["total"], 4)
            self.assertIsNone(info["remaining"])
            self.assertEqual([q.id for q in info["questions"]], ["51","52","53","54"])
            self.assertEqual(info["questions"][0].options, ["甲","乙","丙"])
            self.assertEqual(info["questions"][-1].options, ["错","对"])
            answers = {"51":"B","52":"A","53":"AC","54":"B"}
            form.fill(answers)
            self.assertEqual(form.read()["existing"], answers)
            with self.assertRaises(NeedsUser):
                form.submit()
            self.assertEqual(form.frame.evaluate("window.sent"), 0)
            form.confirmed_last_attempt = True
            self.assertEqual(form.submit(), "submitted")
            self.assertEqual(form.frame.evaluate("window.sent"), 1)

    def _graded_attachment(self, initial=REVIEW_URL):
        self.cards = """<div class="ans-attach-ct"><span class="ans-job-icon">任务点已完成</span>
            <iframe jobid="test" data='{"workid":"0123456789abcdef0123456789abcdef"}'
             src="/ananas/modules/work/index.html"></iframe></div>"""
        self.quiz = f'<iframe src="{initial}"></iframe>'
        self.review = REVIEW_PAGE
        self.ctx.route("**/work/selectWorkQuestionYiPiYue?*", lambda r:
                       r.fulfill(content_type='text/html; charset=utf-8', body=self.review))

    def test_graded_quiz_with_old_questions_and_redo_button_is_read_only(self):
        self._graded_attachment()
        with self.form('quiz') as form:
            info = form.read()
            self.assertTrue(form.item.review)
            self.assertTrue(form.item.passed)
            self.assertEqual((info['status'], info['attempt'], info['questions']), ('passed', '83', []))
            self.assertFalse(info['verified_open'])
            with self.assertRaises(NeedsUser):
                form.fill(ANSWERS)
            self.assertFalse(self.web.page.evaluate('window.wrong'))
        # 即使成绩页不展示试题内容也能按本卷回执核实。
        self.review = REVIEW_PAGE.split('<div class="TiMu')[0]
        with self.form('quiz') as form:
            self.assertEqual(form.read()['status'], 'passed')

    def test_graded_quiz_requires_matching_identity_and_visible_status(self):
        self._graded_attachment()
        with self.form('quiz') as form:
            self.assertEqual(form.read()['status'], 'passed')
            for change in ('workId.value="32"', 'workAnswerId.value="84"',
                           'document.querySelector(".testTit_status").hidden=true',
                           'document.querySelector(".TestTitle_name").innerText="课程作业"'):
                with self.subTest(change=change):
                    form.frame.evaluate('html=>document.body.innerHTML=html', REVIEW_PAGE)
                    form.frame.evaluate(change)
                    self.assertFalse(any(c.item.kind=='quiz' for c in self.web._cards(settle=False)))
                    with self.assertRaises(NeedsUser):
                        form.read()

    def test_submit_can_follow_navigation_to_same_graded_attempt(self):
        self._graded_attachment('/mooc-ans/work/doHomeWorkNew?workId=31')
        self.review = REVIEW_PAGE.replace('已完成', '') + """
            <script>setTimeout(()=>document.querySelector('.testTit_status').innerText='已完成', 350)</script>"""
        self.cards = self.cards.replace('任务点已完成', '任务点')
        paper = QUIZ.replace("window.sent++;document.querySelector('[role=dialog]').hidden=false",
                             f"location.href='{REVIEW_URL}'").replace(
                                 '<h2>章节测验', '<input type="hidden" id="workId" value="31"><h2>章节测验')
        self.ctx.route("**/work/doHomeWorkNew?*", lambda r:
                       r.fulfill(content_type='text/html; charset=utf-8', body=paper))
        with self.form('quiz') as form:
            form.read()
            form.fill(ANSWERS)
            self.assertEqual(form.submit(), 'graded')
            self.assertFalse(self.web.page.evaluate('window.wrong'))

    def test_quiz_labels_existing_draft_and_images(self):
        self.quiz = self.quiz.replace('name="a"', 'name="a" checked', 1).replace(
            '题干一', '剩余提交次数：8次<img src="/fixture.png?secret=hidden">')
        with self.form('quiz') as form:
            for label, expected in [('剩余答题次数：2次', 2), ('剩余提交次数：1', 1),
                                    ('总提交次数：2次', None), ('提交次数不限', -1),
                                    ('已提交2次', None), ('还可提交0次', 0)]:
                with self.subTest(label=label):
                    form.frame.evaluate('(s)=>left.innerText=s', label)
                    data = form.read()
                    self.assertEqual(data['remaining'], expected)
                    self.assertEqual(data['existing'], {'1': 'A'})
                    q = data['questions'][0]
                    self.assertTrue(q.images)
                    self.assertFalse(q.image_data)
                    self.assertNotIn("secret", str(q.images))
            self.assertEqual(data['status'], 'closed')
            form.frame.evaluate("left.innerText='剩余提交次数：2'")
            form.read()
            with self.assertRaises(NeedsUser):
                form.fill(ANSWERS)
            self.assertEqual(form.read()['existing'], {'1': 'A'})
            form.frame.evaluate("state.innerText='已批阅'")
            self.assertEqual(form.read()['status'], 'graded')
            form.frame.evaluate("state.innerText='考试'")
            with self.assertRaises(NeedsUser):
                form.read()

    def test_quiz_recheck_state_content_and_input_before_sending(self):
        with self.form('quiz') as form:
            form.read()
            with self.assertRaises(NeedsUser):
                form.fill({**ANSWERS, '4': '只有一空'})
            self.assertEqual(form.read()['existing'], {})
            form.frame.evaluate("left.innerText='剩余提交次数：1次'")
            with self.assertRaises(NeedsUser):
                form.fill(ANSWERS)
            form.read()
            form.fill(ANSWERS)
            form.frame.locator('textarea').fill("另一个答案")
            with self.assertRaises(NeedsUser):
                form.submit()
            self.assertEqual(form.frame.evaluate("window.sent"), 0)

    def test_quiz_unexpected_modal_never_confirmed(self):
        self.quiz = self.quiz.replace("确定提交吗？", "还有一题未完成，确定提交吗？")
        with self.form('quiz') as form:
            form.read()
            form.fill(ANSWERS)
            self.assertEqual(form.submit(), 'unknown')
            with self.assertRaises(NeedsUser):
                form.submit()
            self.assertEqual(form.frame.evaluate('[window.sent, window.confirmations]'), [1, 0])

    def test_success_words_inside_dialog_are_not_a_quiz_receipt(self):
        self.quiz = self.quiz.replace('确定提交吗？', '<span data-quiz-status="submitted">提交成功</span>')
        with self.form('quiz') as form:
            form.read()
            form.fill(ANSWERS)
            self.assertEqual(form.submit(), 'unknown')
            self.assertEqual(form.read()['status'], 'open')
            self.assertFalse(form.read()['verified_open'])
            self.assertEqual(form.frame.evaluate('[window.sent, window.confirmations]'), [1, 0])

    def test_submit_button_replaced_after_reservation_is_not_clicked(self):
        with self.form('quiz') as form:
            form.read()
            form.fill(ANSWERS)
            form.before_send = lambda: form.frame.evaluate("""() => {
                const button = document.querySelector('button');
                button.after(button.cloneNode(true));
                button.innerText = '取消';
            }""")
            self.assertEqual(form.submit(), 'unknown')
            self.assertEqual(form.frame.evaluate('window.sent'), 0)

    def test_verified_open_needs_an_explicit_status_complete_paper_and_active_button(self):
        with self.form('quiz') as form:
            self.assertTrue(form.read()['verified_open'])
            form.frame.evaluate("state.innerText=''")
            self.assertFalse(form.read()['verified_open'])
            form.frame.evaluate("state.innerText='未提交';document.querySelector('button').disabled=true")
            self.assertFalse(form.read()['verified_open'])
            form.frame.evaluate("document.querySelector('button').disabled=false")
            self.assertTrue(form.read()['verified_open'])
            form.frame.evaluate("document.querySelector('button').setAttribute('formaction','https://example.org/')")
            self.assertFalse(form.read()['verified_open'])
            form.frame.evaluate("document.querySelector('button').removeAttribute('formaction')")
            form.frame.evaluate("document.querySelector('button').insertAdjacentHTML('afterend','<b>重新作答</b>')")
            self.assertFalse(form.read()['verified_open'])
            form.frame.evaluate("document.querySelector('b').remove()")
            form.frame.evaluate("document.querySelector('.TiMu').remove()")
            self.assertFalse(form.read()['verified_open'])
            form.frame.evaluate("state.innerText='已提交'")
            self.assertFalse(form.read()['verified_open'])

    def test_confirm_in_parent_frame_once_without_touching_an_unrelated_submit(self):
        self.cards += """
            <div class="maskDiv" id="workpop" hidden><section class="popDiv wid440 Marking">
               <p>提交后不可修改，确定要提交吗？</p><p hidden>还有一题未完成</p>
               <a href="javascript:void(0)" class="bluebtn" onclick="
                  const child=document.querySelector('iframe').contentWindow;
                  child.confirmations++;child.document.querySelector('#state').innerText='已批阅'">
                  <span>确定</span></a>
               <a id="nextFocusButton" onclick="window.wrong=true">取消</a>
            </section></div>"""
        self.quiz = self.quiz.replace("document.querySelector('[role=dialog]').hidden=false",
                                      "parent.document.querySelector('#workpop').hidden=false")
        with self.form('quiz') as form:
            form.read()
            form.fill(ANSWERS)
            self.assertEqual(form.submit(), 'graded')
            self.assertEqual(form.frame.evaluate('[window.sent,window.confirmations]'), [1, 1])
            self.assertFalse(self.web.page.evaluate('window.wrong'))

    def test_scoped_confirm_sub_win_and_delayed_workpop(self):
        # 学习通在多个弹窗中重用 tipContent，不能从整页查找提交按钮。
        self.quiz = self.quiz.replace("document.querySelector('[role=dialog]').hidden=false",
                                      "document.querySelector('#confirmSubWin').hidden=false")
        self.quiz += """
            <div id="RightCon" class="newTestCon">
              <div class="AlertCon02" id="submitBack" hidden>
                <p id="tipContent">是否重新提交？</p>
                <a id="submitBackOk" class="bluebtn" onclick="window.wrong=true">确定</a>
              </div>
              <div class="AlertCon02" id="confirmSubWin" hidden>
                <p id="tipContent">确认提交</p>
                <a class="bluebtn" href="javascript:void(0)" onclick="submitCheckTimes()">确定</a>
                <a id="nextFocusButton" onclick="window.wrong=true">取消</a>
              </div>
            </div>
            <div id="workpop" class="maskDiv" hidden><div class="popDiv wid440 Marking">
              <p id="popcontent">提交后无法修改，是否确定提交？</p>
              <a id="popok" onclick="window.confirmations++;state.innerText='已提交，待批阅'">确定</a>
              <a id="popno" onclick="window.wrong=true">取消</a>
            </div></div>
            <script>
              window.checkedTimes=0;
              function submitCheckTimes(){
                 window.checkedTimes++;confirmSubWin.hidden=true;
                 setTimeout(()=>workpop.hidden=false, 80);
              }
            </script>"""
        with self.form('quiz') as form:
            form.read()
            form.fill(ANSWERS)
            self.assertEqual(form.submit(), 'submitted')
            self.assertEqual(form.frame.evaluate('[window.sent,window.checkedTimes,window.confirmations]'),
                             [1, 1, 1])
            self.assertFalse(form.frame.evaluate('window.wrong'))

    def test_verify_and_back_dialogs_are_not_confirmations(self):
        for popup, text in (('verifyCodeWin','确定提交吗？'), ('submitBack','确认提交后返回重做吗？')):
            with self.subTest(popup=popup):
                self.quiz = QUIZ.replace("document.querySelector('[role=dialog]').hidden=false",
                                         f"document.querySelector('#{popup}').hidden=false")
                self.quiz += f"""<div id="{popup}" class="AlertCon02" hidden>
                  <p id="tipContent">{text}</p>
                  <a id="submitBackOk" class="bluebtn" onclick="window.confirmations++">确定</a>
                </div>"""
                with self.form('quiz') as form:
                    form.read()
                    form.fill(ANSWERS)
                    self.assertEqual(form.submit(), 'unknown')
                    self.assertEqual(form.frame.evaluate('[window.sent,window.confirmations]'), [1, 0])

    def test_native_confirm_scoped_to_submission_and_does_not_treat_click_as_receipt(self):
        self.quiz = self.quiz.replace("document.querySelector('[role=dialog]').hidden=false",
                                      "if(confirm('是否提交本次章节测验？')){window.confirmations++}")
        with self.form('quiz') as form:
            form.read()
            form.fill(ANSWERS)
            form.timeout = 500
            self.assertEqual(form.submit(), 'unknown')
            self.assertEqual(form.frame.evaluate('[window.sent,window.confirmations]'), [1, 1])
            self.assertFalse(form.frame.evaluate("confirm('是否提交本次章节测验？')"))
            with self.assertRaises(NeedsUser):
                form.submit()

    def test_native_confirm_with_missing_answer_is_rejected(self):
        self.quiz = self.quiz.replace("document.querySelector('[role=dialog]').hidden=false",
                                      "if(confirm('尚有题目未作答，是否继续提交？')){window.confirmations++}")
        with self.form('quiz') as form:
            form.read()
            form.fill(ANSWERS)
            self.assertEqual(form.submit(), 'unknown')
            self.assertEqual(form.frame.evaluate('[window.sent,window.confirmations]'), [1, 0])

    def test_unrelated_and_preexisting_dialog_cannot_be_confirmed(self):
        self.cards += """<div role="dialog" data-work-id="99">
            确认提交吗？<button onclick="window.wrong=true">确定</button></div>"""
        with self.form('quiz') as form:
            self.assertFalse(form.read()['verified_open'])
            form.fill(ANSWERS)
            with self.assertRaises(NeedsUser):
                form.submit()
            self.assertEqual(form.frame.evaluate("window.sent"), 0)
            self.assertFalse(self.web.page.evaluate("window.wrong"))

    def test_quiz_last_attempt_requires_explicit_confirmation(self):
        self.quiz = self.quiz.replace('剩余提交次数：2', '剩余提交次数：1').replace(
            '确定提交吗？', '这是最后一次提交机会，确认提交吗？')
        with self.form('quiz') as form:
            form.read()
            form.fill(ANSWERS)
            with self.assertRaises(NeedsUser):
                form.submit()
            self.assertEqual(form.frame.evaluate('window.sent'), 0)
            form.confirmed_last_attempt = True
            self.assertEqual(form.submit(), 'submitted')
            self.assertEqual(form.frame.evaluate('[window.sent, window.confirmations]'), [1, 1])

    def test_quiz_hidden_template_wrong_course_and_exam(self):
        self.quiz += '<div hidden class="questionLi" data="1"><h3>隐藏的题</h3></div>'
        with self.form('quiz') as form:
            self.assertEqual(len(form.read()['questions']), 5)
            form.frame.evaluate("history.replaceState({},'', '?courseId=999&workId=31')")
            with self.assertRaises(NeedsUser):
                form.read()
            form.frame.evaluate("history.replaceState({},'', '/exam/student?workId=31')")
            with self.assertRaises(NeedsUser):
                form.read()
            self.assertEqual(form.frame.evaluate("window.sent"), 0)

    def test_discussion_popup_pinned_topic_and_top_level_reply(self):
        with self.form('discussion') as form:
            self.assertEqual(form.read(), dict(id=task_resource("discussion", "52"),
                                               topic='怎样运用？', status='open'))
            hooks = []
            form.before_send = lambda: hooks.append(form.frame.evaluate('window.sent'))
            self.assertEqual(form.reply("先确定问题，再分析原因。"), 'replied')
            self.assertEqual(hooks, [0])
            self.assertFalse(form.frame.evaluate("window.wrong"))
            self.assertEqual(form.frame.locator("#posts li").last.inner_text(), "先确定问题，再分析原因。")
            with self.assertRaises(NeedsUser):
                form.reply("重复")
        self.assertEqual(self.ctx.pages, [self.web.page])

    def test_discussion_existing_reply_on_next_page_and_restore_same_window(self):
        self.cards = self.cards.replace('target="_blank"', '')
        self.topic = self.topic.replace('共 1 条回复', '共 63 条回复').replace(
            '<div id="pagination"></div>', """<button onclick="loadNext(this)">点击加载更多</button>
            <script>
            function loadNext(button) {
              const end = Math.min(posts.children.length+20, 63);
              while (posts.children.length < end) {
                const row = document.createElement('li');
                row.dataset.uid = posts.children.length === 62 ? '42' : String(100+posts.children.length);
                row.innerText = '模拟回复';
                posts.append(row);
              }
              if (end === 63) button.remove();
            }
            </script>""")
        with self.form('discussion') as form:
            self.assertEqual(form.read()['status'], 'replied')
            self.assertEqual(form.frame.evaluate('[posts.children.length,window.sent]'), [63,0])
            with self.assertRaises(NeedsUser):
                form.reply("不要重复")
        self.assertEqual(urlsplit(self.web.page.url).path, '/mycourse/studentstudy')
        self.assertIsNone(self.web.current)

    def test_discussion_incomplete_authors_drafts_and_changed_title(self):
        self.topic = self.topic.replace('data-uid="10"', '')
        with self.form('discussion') as form:
            self.assertEqual(form.read()['status'], 'unknown')
            form.frame.evaluate("posts.firstElementChild.dataset.uid='10'; draft.value='本人的草稿'")
            self.assertEqual(form.read()['status'], 'unknown')
            with self.assertRaises(NeedsUser):
                form.reply('覆盖')
            form.frame.evaluate("draft.value='';counts.innerText='共 63 条回复'")
            self.assertEqual(form.read()['status'], 'unknown')
            form.frame.evaluate("counts.innerText='共 1 条回复';document.querySelector('h2').innerText='新问题'")
            with self.assertRaises(NeedsUser):
                form.reply('不匹配')
            self.assertEqual(form.frame.evaluate("window.sent"), 0)

    def test_discussion_target_and_account_guard(self):
        self.topic = self.topic.replace('data-topic-id="52"', 'data-topic-id="53"')
        with self.form('discussion') as form:
            with self.assertRaises(NeedsUser):
                form.read()
            self.ctx.clear_cookies()
            with self.assertRaises(AccountChanged):
                form.read()

    def test_discussion_uncertain_receipt_no_resend(self):
        self.topic = self.topic.replace('entry.dataset.uid=\'42\'', 'entry.dataset.uid=\'11\'')
        with self.form('discussion') as form:
            form.timeout = 500
            self.assertEqual(form.read()['status'], 'open')
            self.assertEqual(form.reply("尝试发送"), 'unknown')
            with self.assertRaises(NeedsUser):
                form.reply('再次尝试')
            self.assertEqual(form.frame.evaluate("window.sent"), 1)

    def test_discussion_no_pin_no_post(self):
        self.topic = self.topic.replace('置顶', '其他')
        with self.form('discussion') as form:
            form.timeout = 350
            self.assertEqual(form.read()['status'], 'unknown')
            with self.assertRaises(NeedsUser):
                form.reply("不应该回复")
            self.assertEqual(form.frame.evaluate("window.sent"), 0)


if __name__ == '__main__':
    unittest.main()
