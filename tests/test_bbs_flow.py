"""离线联测内嵌讨论卡片、分页、模型、发表及本机回执。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_bbs_detail as bbs
from src.db.db import Database
from src.video.browser import ChaoxingBrowser
from src.video.chapter_ai import ChapterAI
from src.video.chapter_store import ChapterStore, digest
from src.video.chapters import ChapterTasks
from src.video.models import Chapter
from src.video.runner import VideoRun
from src.video.storage import VideoStore, make_scope


SECTION = Chapter("101", "2.1 讨论")
ANSWER = "从不同角度分析，可以减少片面判断。"
PAGE = """<div class="ans-attach-ct ans-job-finished">
  <iframe module="insertbbs" data='{"mid":"attachment12","title":"讨论示例"}'
          src="/ananas/modules/insertbbs/index.html"></iframe></div>"""
ATTACHMENT = """<iframe src="/mooc-ans/bbscircle/chapter?mtopicid=attachment12&courseid=1&clazzid=2&knowledgeid=101&isJob=false"></iframe>"""

# 使用与回复详情单元测试相同的标题和输入控件，模拟分四次出现的 69 楼。
# 本地存储只记录模拟页面收到的操作，以便关闭弹窗后检查实际点击次数。
THREAD = bbs.DETAIL.split("<script>")[0] + """
<script>
  const template = rows.firstElementChild;
  rows.replaceChildren();
  count.innerText = '共__TOTAL__条回复';
  function appendRow(n, uid) {
    const item = template.cloneNode(true);
    const id = n.toString(16).padStart(32, '0');
    item.id = n > 9 ? [id.slice(0,8),id.slice(8,12),id.slice(12,16),id.slice(16,20),id.slice(20)].join('-') : id;
    item.querySelector('img').src = 'https://photo.chaoxing.com/p/' + uid + '_avatar';
    item.insertAdjacentHTML('beforeend','<div class="topicReply_right"><div class="otherInfo">' +
      '<span class="floor">第' + n + '楼</span></div></div>');
    rows.append(item);
  }
  let next = 69;
  more.insertAdjacentHTML('beforeend', '<span class="loadingText" hidden>正在加载</span>');
  function addPage() {
    for (let i = 0; next && i < 20; ++i, --next) appendRow(next, next + 100);
    more.querySelector('.loadingText').hidden = true;
    more.firstElementChild.hidden = false;
    if (next === 0) {
      more.classList.add('loading');
      more.firstElementChild.hidden = true;
      more.append('已经到底了');
      localStorage.ends = Number(localStorage.ends || 0) + 1;
    }
  }
  function loadPage() {
    // 学习通从第 2 页开始始终保留 loading 样式，只有子元素的可见性改变。
    more.classList.add('loading');
    more.firstElementChild.hidden = true;
    more.querySelector('.loadingText').hidden = false;
    setTimeout(addPage, 50);
  }
  const submit = document.querySelector('.replyEdit .addReply');
  submit.classList.add('disabled');
  draft.oninput = () => setTimeout(() => submit.classList.remove('disabled'), 200);
  function send() {
    if (submit.classList.contains('disabled')) throw Error('回复按钮尚未启用');
    localStorage.sent = Number(localStorage.sent || 0) + 1;
    localStorage.content = draft.value;
    appendRow(70, 42);
    rows.prepend(rows.lastElementChild);
    draft.value = '';
    // 本人的新楼层比回复总数先更新。
    setTimeout(() => count.innerText = '共70条回复', 5000);
  }
  addPage();
</script>"""


class DiscussionFlowTests(unittest.TestCase):
    setUpClass = classmethod(bbs.BbsDetailTests.setUpClass.__func__)

    def setUp(self):
        self.ctx = self.browser.new_context(offline=True, service_workers="block")
        self.addCleanup(self.ctx.close)
        self.ctx.add_cookies([dict(name="_uid", url=bbs.HOST, value="42")])
        self.total = 69
        self.change_author = False
        self.loads = 0
        self.ctx.route("**/*", self.route)
        self.web = ChaoxingBrowser(self.ctx, bbs.COURSE, lambda: None, timeout_ms=3000)
        self.web.current = SECTION.key
        self.web.chapters = lambda: [SECTION]
        self.web.page.goto(bbs.HOST + "/mycourse/studentstudy?chapterId=101")
        self.item, = self.web.items(SECTION)
        self.assertTrue(self.item.bbs and self.item.bbs_optional)
        self.assertEqual(self.item.kind, "discussion")
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.store = ChapterStore(self.db, make_scope("42", bbs.COURSE))
        self.key = digest("discussion", self.item.resource)
        self.model = Mock()
        self.model.chat.return_value = ANSWER

    def route(self, route):
        path = urlsplit(route.request.url).path
        if path == "/mycourse/studentstudy":
            body = PAGE
        elif path == "/ananas/modules/insertbbs/index.html":
            body = ATTACHMENT
        elif path == "/mooc-ans/bbscircle/chapter":
            body = bbs.CARD
        elif path.endswith("/replysList"):
            self.loads += 1
            body = THREAD.replace("__TOTAL__", str(self.total))
            if self.change_author and self.loads > 1:
                body = body.replace("next + 100", "next === 1 ? 999 : next + 100")
        else:
            return route.abort()
        route.fulfill(content_type="text/html; charset=utf-8", body=body)

    def runner(self):
        tasks = ChapterTasks(self.web, self.store, self.store.options(),
                             ChapterAI(lambda: None, provider=self.model), lambda: None)
        return VideoRun(self.web, self.store.scope, VideoStore(self.db), lambda _: None,
                        lambda: None, self.fail, tasks=tasks)

    def start(self, auto_submit):
        self.store.save_options(dict(discussion=True, auto_submit=auto_submit))
        self.runner().tasks.process(SECTION, self.item, action="discover", recovered=True)
        self.model.chat.assert_not_called()
        self.assertEqual(self.loads, 0)
        self.runner().task_action(self.key, action="retry")
        self.model.chat.assert_called_once()
        messages, = self.model.chat.call_args.args
        self.assertEqual(messages[1:], [dict(role="user", content=self.item.title)])
        self.assertEqual(self.ctx.pages, [self.web.page])

    def check_post(self, expected):
        self.assertEqual(self.store.detail(self.key)["state"], "replied")
        self.assertEqual(self.store.receipt("discussion", self.item.resource), "replied")
        self.assertEqual(self.ctx.pages, [self.web.page])
        before = self.loads
        # 重建调度器，确保去重依赖持久回执，而非本轮内存中的 visited。
        self.runner().run()
        self.assertEqual(self.loads, before)
        self.model.chat.assert_called_once()
        self.assertEqual(self.web.page.evaluate("[localStorage.sent, localStorage.content]"), ["1", expected])

    def test_confirm_edited_draft_after_pagination(self):
        self.start(auto_submit=False)
        row = self.store.detail(self.key)
        self.assertEqual((row["state"], row["text"]), ("confirm", ANSWER))
        self.assertFalse(self.store.receipt("discussion", self.item.resource))
        self.assertEqual(self.web.page.evaluate("[localStorage.ends, localStorage.sent]"), ["1", None])
        edited = "把结论放回具体情境，可以减少片面判断。"
        self.runner().task_action(self.key, action="confirm", revision=row["revision"], answers={"text": edited})
        self.check_post(edited)

    def test_automatic_post_with_stable_extra_floor(self):
        self.total = 68
        self.start(auto_submit=True)
        self.assertGreaterEqual(self.loads, 2)
        self.assertGreaterEqual(self.web.page.evaluate("Number(localStorage.ends)"), 2)
        self.check_post(ANSWER)

    def test_second_pass_changed_last_author_prevents_post(self):
        self.total = 68
        self.change_author = True
        self.store.save_options(dict(discussion=True, auto_submit=True))
        self.runner().run()
        self.assertGreaterEqual(self.loads, 2)
        self.assertGreaterEqual(self.web.page.evaluate("Number(localStorage.ends)"), 2)
        self.assertIsNone(self.web.page.evaluate("localStorage.sent"))
        self.model.chat.assert_not_called()
        self.assertFalse(self.store.receipt("discussion", self.item.resource))
        row = self.store.detail(self.key)
        self.assertEqual(row["state"], "pending")
        self.assertIn("复查未通过", row["reason"])
        self.change_author = False
        self.runner().task_action(self.key, action="retry")
        self.check_post(ANSWER)


if __name__ == "__main__":
    unittest.main()
