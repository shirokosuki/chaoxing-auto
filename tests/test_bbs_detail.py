"""用离线页面检查章节讨论卡片、话题归属和楼层核实。"""
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.video.bbs import bbs_resource
from src.video.discussion import Discussion
from src.video.models import Chapter, Item, NeedsUser

HOST = 'https://mooc1.chaoxing.com'
COURSE = {'course_id': '1', 'clazzid': '2'}
URL = HOST + '/course/topic/v3/bbs/' + 'a'*32 + '/' + 'b'*32 + '/replysList?courseId=1&classId=2'
CARD = f"""
<div id="topicMainDiv" class="PublicCardBox" data="{URL}" onclick="openTopicUrl()">
  <span class="cardRightTit">讨论示例</span>
</div>
<script>function openTopicUrl() {{ window.open(topicMainDiv.getAttribute('data'), '_blank'); }}</script>
"""
DETAIL = """
<div id="bbsTopicDetail">
  <div class="topicDetail_title"><span>讨论示例</span><span class="tag blue">置顶</span></div>
</div>
<div class="topicDetail_replyTitle"><span class="classReplyCount" id="count">共2条回复 </span></div>
<div class="topicDetail_replyList" id="rows">
  <div class="topicDetail_replyItem" id="AAAAAAAA-AAAA-AAAA-AAAA-AAAAAAAAAAAA" realid="42">
    <div class="topicDetail_info"><img class="topicDetail_avatar" width="20" height="20"
      src="https://photo.chaoxing.com/p/50_avatar"></div>
    <div class="topicDetail_replyItem"><img class="topicDetail_avatar" src="https://photo.chaoxing.com/p/42_x">
      <div class="addReply" onclick="window.wrong=true">回复</div>
    </div>
  </div>
  <div class="topicDetail_replyItem" hidden></div>
</div>
<div class="loadMore" id="more"><span class="loadText" onclick="loadPage()">点击加载更多</span></div>
<div class="replyEdit">
  <div class="textareawrap"><textarea placeholder="回复话题" id="draft"></textarea></div>
  <div class="replyEditBtnGroup"><div class="addReply" onclick="send()">回复</div></div>
</div>
<script>
window.sent=0;
function appendRow(id, owner) {
  const item=rows.firstElementChild.cloneNode(true);
  item.id=id;
  item.querySelector('img').src='https://photo.chaoxing.com/p/'+owner+'_avatar';
  rows.append(item);
}
function loadPage() {
  appendRow('bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb', '51');
  more.classList.add('loading');
  more.firstElementChild.hidden=true;
  more.append('已经到底了');
}
function send() {
  window.sent++;
  appendRow('cccccccccccccccccccccccccccccccc', '42');
  draft.value='';
  count.innerText='共3条回复';
}
</script>
"""


class BbsDetailTests(unittest.TestCase):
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
        self.ctx.add_cookies([dict(name='_uid', url=HOST, value='42')])
        self.ctx.route('**/*', self.route)
        self.page = self.ctx.new_page()
        self.card, self.detail = CARD, DETAIL
        self.web = SimpleNamespace(context=self.ctx, page=self.page, course=COURSE, timeout=1800,
                                   checkpoint=lambda: None, guard_task=lambda *args: None,
                                   task_root=lambda *args: self.page.frames[1])
        self.item = Item('k', '讨论示例', 'discussion', resource=bbs_resource(URL, COURSE), bbs=True)

    def route(self, route):
        path = urlsplit(route.request.url).path
        if path == '/mycourse/studentstudy':
            body = '<iframe src="/mooc-ans/bbscircle/chapter?courseId=1&classId=2&knowledgeId=101"></iframe>'
        elif path == '/mooc-ans/bbscircle/chapter':
            body = self.card
        elif path.endswith('/replysList'):
            body = self.detail
        else:
            return route.abort()
        route.fulfill(content_type='text/html; charset=utf-8', body=body)

    def form(self):
        self.page.goto(HOST + '/mycourse/studentstudy?chapterId=101')
        return Discussion(self.web, Chapter('101', '2.1'), self.item)

    def test_paginate_and_confirm_exactly_once(self):
        with self.form() as form:
            self.assertEqual(form.read(), dict(id=self.item.resource, topic='讨论示例', status='open'))
            self.assertEqual(form.reply('模拟回复'), 'replied')
            with self.assertRaises(NeedsUser):
                form.reply('再次回复')
            self.assertEqual(form.frame.evaluate('window.sent'), 1)
            self.assertFalse(form.frame.evaluate('window.wrong'))
        self.assertEqual(self.ctx.pages, [self.page])

    def test_own_reply_on_next_page(self):
        self.detail = DETAIL.replace("'51'", "'42'")
        with self.form() as form:
            self.assertEqual(form.read()['status'], 'replied')
            with self.assertRaises(NeedsUser):
                form.reply('重复')
            self.assertEqual(form.frame.evaluate('window.sent'), 0)

    def test_my_reply_blocks_new_post_even_before_counter_updates(self):
        self.detail = DETAIL.replace("'51'", "'42'").replace("共2条回复", "共1条回复")
        with self.form() as form:
            self.assertEqual(form.read()['status'], 'replied')
            with self.assertRaises(NeedsUser):
                form.reply('不能重复')
            self.assertEqual(form.frame.evaluate("window.sent"), 0)

    def test_numbered_extra_floor_does_not_reload_or_replace_draft(self):
        self.detail = DETAIL.replace('共2条回复', '共1条回复').replace(
            'window.sent=0;', '''window.sent=0; draft.value='我自己的草稿';
              localStorage.visits=Number(localStorage.visits || 0)+1;
              rows.firstElementChild.insertAdjacentHTML("beforeend",
                 '<div class="topicReply_right"><div class="otherInfo"><span class="floor">第2楼</span></div></div>');'''
        ).replace('item.id=id;', "item.id=id; item.querySelector('.floor').innerText='第1楼';")
        with self.form() as form:
            info = form.read()
            self.assertEqual(info['status'], 'unknown')
            self.assertIn('草稿', info['reason'])
            self.assertEqual(form.frame.evaluate('[localStorage.visits,draft.value]'), ['1','我自己的草稿'])
            with self.assertRaises(NeedsUser):
                form.reply('禁止覆盖')

    def test_conflicts_and_drafts_block_posts(self):
        for change in ("count.textContent='共1条回复'", "count.textContent='共3条回复'",
                       "rows.firstElementChild.id='BBBBBBBB-BBBB-BBBB-BBBB-BBBBBBBBBBBB'",
                       "rows.firstElementChild.querySelector('img').src='/no-author'",
                       "draft.value='已有草稿'"):
            with self.subTest(change=change), self.form() as form:
                form.frame.evaluate(change)
                self.assertEqual(form.read()['status'], 'unknown')
                with self.assertRaises(NeedsUser):
                    form.reply('不应发出')
                self.assertEqual(form.frame.evaluate('window.sent'), 0)

    def test_reject_wrong_card_wrong_popup_and_unpinned_topic(self):
        for self.card, self.detail in (
            (CARD.replace('classId=2', 'classId=3'), DETAIL),
            (CARD.replace('讨论示例', '另一话题'), DETAIL),
            (CARD + CARD, DETAIL),
            (CARD.replace("getAttribute('data')", "getAttribute('data').replace('bbbb','cccc')"), DETAIL),
            (CARD, DETAIL.replace('置顶', '普通')),
            (CARD, DETAIL.replace('讨论示例', '另一话题')),
        ):
            with self.subTest(), self.assertRaises(NeedsUser), self.form() as form:
                form.read()
            self.assertEqual(self.ctx.pages, [self.page])

    def test_recheck_identity_before_sending(self):
        with self.form() as form:
            self.assertEqual(form.read()['status'], 'open')
            form.frame.evaluate("history.replaceState(null,'',location.href.replace('bbbb','cccc'))")
            with self.assertRaises(NeedsUser):
                form.reply('不应发出')
            self.assertEqual(form.frame.evaluate('window.sent'), 0)


if __name__ == '__main__':
    unittest.main()
