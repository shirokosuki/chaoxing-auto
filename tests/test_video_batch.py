"""离线复现旧版非视频清单、批量处理和同节选择，使用本地网页和模拟模型。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_chapter_forms as pages
import test_video_plugin as plugin
from test_chapter_actions import Form, form_data, OPTIONS
from src.db.db import Database
from src.video.batch import legacy_hint, prepare_batch
from src.video.chapter_store import ChapterStore, digest
from src.video.chapters import ChapterTasks
from src.video.models import Chapter, Item, NeedsUser
from src.video.runner import VideoRun, Timing
from src.video.storage import VideoStore


def old(key, chapter="s", **changes):
    row = dict(section_id=chapter, item_id=key, kind="other", title="其他任务 1",
               chapter="2.5 精品习题", reason="非视频任务，已跳过")
    return dict(row, **changes)


def select(key, chapter="s", action="legacy"):
    return dict(action=action, section_id=chapter, item_id=key)


def request(row, action="retry", **kwargs):
    return dict(action=action, key=row["key"], state=row["state"], type=row["type"], **kwargs)


class BatchTests(unittest.TestCase):
    def setUp(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        self.scope = digest("demo")
        self.store = ChapterStore(db, self.scope)
        self.store.save_options(OPTIONS)
        self.video = VideoStore(db)
        self.web = Mock()
        self.web.chapters.return_value = [Chapter("s","2.5 习题"), Chapter("n","2.6")]
        self.ai = Mock()
        self.ai.answer.return_value = "B"
        self.ai.discussion.return_value = "简短回答。"
        self.forms = {}
        self.cursor = ["regular", "resume"]
        self.guard = Mock()
        self.opened = []

    def form(self, web, chapter, item):
        self.opened.append((chapter.key, item.key))
        return self.forms[item.resource]

    def quiz(self, key, remaining=2, **kwargs):
        self.forms[key] = Form(dict(form_data(1, remaining), id=key))
        return Item(key, "习题", "quiz", resource=key, **kwargs)

    def setup_rows(self, rows):
        self.video.save(self.scope, dict(pending=rows, cursor=self.cursor, title="原断点",
                                         position=99, duration=119, total=75, done=66))

    def execute(self, reqs, options=OPTIONS):
        tasks = ChapterTasks(self.web, self.store, options, self.ai, self.guard, factory=self.form)
        runner = VideoRun(self.web,self.scope,self.video,lambda _:None,lambda:None,
                          lambda reason:self.fail(reason), timing=Timing(checks=(0,)), tasks=tasks)
        batch = prepare_batch(reqs,runner.issues,self.store,options)
        runner.batch(batch)
        saved = self.video.load(self.scope)
        self.assertEqual((saved["cursor"], saved["position"], saved["title"]), (self.cursor,99,"原断点"))
        return runner.snapshot

    def test_legacy_hints_are_not_submission_evidence(self):
        self.assertIn("疑似", legacy_hint(old("x")))
        self.assertIn("待识别", legacy_hint(dict(old("dct2:abc"), chapter="无提示")))
        self.setup_rows([old("missing"),old("ambiguous")])
        self.web.items.return_value = [self.quiz("wrong",legacy_key="ambiguous"),
                                       self.quiz("other",legacy_key="ambiguous")]
        result = self.execute([select("missing"),select("ambiguous")])
        self.assertEqual(len(result["pending"]), 2)
        self.assertFalse(self.opened)
        self.assertFalse(self.ai.mock_calls)

    def test_46_legacy_entries_run_without_unselected_videos_or_double_submits(self):
        rows, requests, sections = [], [], {}
        for i in range(46):
            sid = f"s{i//6}" if i < 30 else f"tab{i}"
            key = ("dct2:" if i >= 30 else ":") + digest(i)[:24]
            sections.setdefault(sid, [Item("v","非选中视频")]).append(self.quiz(key))
            rows.append(old(key,sid))
            requests.append(select(key,sid))
        self.setup_rows(rows)
        self.web.chapters.return_value = [Chapter(key, "习题") for key in sections]
        self.web.items.side_effect = lambda ch, **kwargs: sections[ch.key]
        result = self.execute(requests + requests[5:10])
        self.assertEqual(len(result["tasks"]), 46)
        self.assertEqual(self.web.items.call_count, 21)
        self.assertFalse(result["pending"])
        self.assertTrue(all(f.count == 1 for f in self.forms.values()))
        self.web.play.assert_not_called()
        self.assertEqual(self.ai.answer.call_count,46)
        self.setup_rows(rows)
        self.execute(requests)
        self.assertTrue(all(f.count == 1 for f in self.forms.values()))
        self.assertEqual(self.ai.answer.call_count,46)

    def test_recover_old_homework_is_read_only_even_with_all_ai_enabled(self):
        self.setup_rows([old("dct2:" + k, task_type="homework", title="作业 1") for k in "abcdef"])
        self.web.items.return_value = [
            self.quiz("dct2:a", remaining=None),
            self.quiz("dct2:b", passed=True),
            Item("dct2:c", "普通作业", "other", task_type="homework"),
            Item("dct2:d", "考试", "other", task_type="exam"),
            Item("dct2:e", "视频", "video"),
        ]
        reqs = [select("dct2:" + k, action="rescan") for k in "abcdef"]
        with self.assertRaises(NeedsUser):
            self.execute([select("dct2:a")])
        result = self.execute(reqs + reqs)
        # f 的原编号缺失，只在原测验页签补读一次，不得跳转到视频页或重复作答。
        self.assertEqual(self.web.items.call_args_list,
                         2 * [call(self.web.chapters.return_value[0], tabs_for={"dct2"})])
        self.web.play.assert_not_called()
        self.assertFalse(self.opened or self.ai.mock_calls or result["tasks"])
        pending = {r["item_id"]: r for r in result["pending"]}
        self.assertNotIn("dct2:b", pending)
        self.assertEqual(pending["dct2:a"]["task_type"], "quiz")
        self.assertEqual(pending["dct2:c"]["task_type"], "homework")
        self.assertEqual(pending["dct2:d"]["task_type"], "exam")
        self.assertIn("视频", pending["dct2:e"]["reason"])
        self.assertIn("未找到", pending["dct2:f"]["reason"])
        self.assertIn("只选测验", result["message"])
        with self.assertRaises(NeedsUser):
            self.execute([select("dct2:c")])
        with self.assertRaises(NeedsUser):
            self.execute([select("dct2:a"), select("dct2:c", action="rescan")])
        followup = self.execute([select("dct2:a")], dict(OPTIONS, auto_submit=False))
        self.assertEqual(followup["tasks"][0]["state"], "confirm")
        self.assertEqual(self.forms["dct2:a"].count, 0)
        self.assertEqual(self.ai.answer.call_count, 1)

    def test_recheck_46_only_updates_original_records_and_never_sends(self):
        rows, reqs, sections = [], [], {}
        for i in range(46):
            sid = f"set{i//5}" if i < 30 else f"tab{i}"
            key = ("dct2:" if i >= 30 else ":") + digest(i)[:24]
            sections.setdefault(sid, [Item("v", "旁边的视频")]).append(self.quiz(key))
            rows.append(old(key, sid, task_type="homework"))
            reqs.append(select(key, sid, "rescan"))
        self.setup_rows(rows)
        self.web.chapters.return_value = [Chapter(key, "示例") for key in sections]
        self.web.items.side_effect = lambda ch, **kwargs: sections[ch.key]
        result = self.execute(reqs)
        self.assertEqual(self.web.items.call_count, 22)
        self.assertEqual(len(result["pending"]), 46)
        self.assertTrue(all(r["task_type"] == "quiz" for r in result["pending"]))
        self.assertFalse(self.opened or self.ai.mock_calls or result["tasks"])
        self.web.play.assert_not_called()
        self.assertFalse(any(f.count for f in self.forms.values()))

    def test_delayed_cards_rechecked_before_processing_only(self):
        self.setup_rows([old("a", task_type="quiz"), old("b", task_type="quiz")])
        a, b = self.quiz("a"), self.quiz("b")
        self.web.items.side_effect = [[a], [a,b]]
        snap = self.execute([select("a"),select("b")])
        self.assertEqual(self.web.items.call_count, 2)
        self.assertEqual(len(snap["tasks"]), 2)
        self.assertEqual([self.forms[k].count for k in "ab"], [1,1])

    def test_selected_only_classify_neighbors_deduplicate_and_checkpoint(self):
        keys = [f"old{i}" for i in range(6)]
        self.setup_rows([old(k) for k in keys])
        self.web.items.return_value = [self.quiz(str(i), legacy_key=k) for i,k in enumerate(keys)]
        result = self.execute([select(keys[3]), select(keys[0]), select(keys[3])])
        self.assertEqual({k:f.count for k,f in self.forms.items()},
                         {"0":1, "1":0, "2":0, "3":1, "4":0, "5":0})
        self.web.items.assert_called_once()
        self.assertEqual(len(result["tasks"]), 2)
        self.assertEqual(len(result["pending"]), 4)
        self.assertTrue(all(r["task_type"]=="quiz" for r in result["pending"]))
        self.assertEqual((result["done"], result["total"]), (66,75))
        self.web.play.assert_not_called()

    def test_disabled_only_detects_then_processes_saved_tasks(self):
        self.setup_rows([old("a"),old("b"),old("c")])
        self.web.items.return_value = [self.quiz("a"), Item("b","讨论","discussion",resource="b"),
                                       Item("c","课件","other",task_type="document")]
        self.forms["b"] = Form(dict(id="b",topic="怎样运用？",status="open"))
        self.forms["b"].result = "replied"
        snap = self.execute([select(k) for k in "abc"],dict.fromkeys(OPTIONS,False))
        self.assertFalse(self.opened)
        self.assertEqual({r["state"] for r in snap["tasks"]},{"off"})
        self.assertEqual(snap["pending"][0]["task_type"],"document")
        with self.assertRaises(NeedsUser):
            self.execute([select("c")])
        result = self.execute([request(r) for r in snap["tasks"]])
        self.assertEqual({r["state"] for r in result["tasks"]},{"submitted","replied"})
        self.assertEqual([v.count for v in self.forms.values()],[1,1])
        with self.assertRaises(NeedsUser):
            self.execute([request(snap["tasks"][0])])

    def test_separate_confirmations_allow_only_reviewed_answers(self):
        self.setup_rows([old("one"),old("none")])
        self.web.items.return_value = [self.quiz("one",1),self.quiz("none",None)]
        first = self.execute([select("one"),select("none")], dict(OPTIONS, auto_submit=False))
        self.assertTrue(all(r["state"]=="confirm" for r in first["tasks"]))
        a,b = [self.store.detail(r["key"]) for r in first["tasks"]]
        with self.assertRaises(NeedsUser):
            self.execute([request(a,"confirm",revision=b["revision"],answers={"0":"B"})])
        self.assertFalse(any(f.count for f in self.forms.values()))
        self.forms["none"].data["questions"][0].options.reverse()
        snap = self.execute([request(r,"confirm",revision=r["revision"],answers={"0":"A"}) for r in [a,b]])
        self.assertEqual(self.forms["one"].filled,{"0":"A"})
        self.assertEqual(self.forms["none"].count,0)
        self.assertEqual([r["state"] for r in snap["tasks"]],["submitted","pending"])

    def test_quiz_discussion_reviews_and_automatic_retry(self):
        self.setup_rows([old("q"), old("topic")])
        topic = Item("topic", "讨论", "discussion", resource="topic")
        self.web.items.return_value = [self.quiz("q", 1), topic]
        self.forms["topic"] = Form(dict(id="topic", topic="例子？", status="open"))
        self.forms["topic"].result = "replied"
        manual = dict(OPTIONS, auto_submit=False)
        result = self.execute([select("q"), select("topic")], manual)
        self.assertIn("待确认 2 项", result["status"])
        quiz, discussion = [self.store.detail(row["key"]) for row in result["tasks"]]
        self.assertFalse(any(form.count for form in self.forms.values()))
        for row in (quiz, discussion):
            with self.assertRaises(NeedsUser):
                self.execute([request(row)], manual)
        for revision, answers in (("older", {"text":"短评"}), (discussion["revision"], {"text":"@无效"}),
                                  (discussion["revision"], {"text":"短评", "extra":"值"})):
            with self.assertRaises(NeedsUser):
                self.execute([request(discussion, "confirm", revision=revision, answers=answers)], manual)
        reply = request(discussion, "confirm", revision=discussion["revision"], answers={"text":"自己的回复。"})
        rows = self.execute([reply], manual)["tasks"]
        self.assertEqual(self.forms["topic"].text, "自己的回复。")
        self.assertEqual([r["state"] for r in rows], ["confirm", "replied"])
        self.store.save_options(manual)
        with self.assertRaises(NeedsUser):
            self.execute([request(quiz)])
        self.store.save_options(OPTIONS)
        self.assertEqual(self.execute([request(quiz)])["tasks"][0]["state"], "submitted")
        self.assertEqual(self.forms["q"].count, 1)
        self.assertEqual(self.forms["topic"].count, 1)
        self.assertEqual(self.ai.answer.call_count, 1)
        self.ai.discussion.assert_called_once()

    def test_interruption_reconciles_duplicates_without_hiding_videos(self):
        self.setup_rows([old("q")])
        self.web.items.return_value = [self.quiz("q", 1)]
        result = self.execute([select("q")], dict(OPTIONS, auto_submit=False))
        self.setup_rows([old("q"), old("q", "other"), old("v", kind="manual", task_type="video")])
        result = self.execute([request(result["tasks"][0])])
        self.assertEqual([(r["section_id"], r["item_id"]) for r in result["pending"]],
                         [("other","q"), ("s","v")])
        self.assertEqual(len(self.video.load(self.scope)["pending"]), 2)
        self.assertEqual(self.forms["q"].count, 1)
        self.web.play.assert_not_called()

    def test_lost_receipt_verify_only_and_missing_section_continues(self):
        self.setup_rows([old("x","lost"),old("a"),old("b","n")])
        a, b = self.quiz("a"),self.quiz("b")
        self.forms["a"].result = "unknown"
        self.web.items.side_effect = lambda chapter: [a] if chapter.key=="s" else [b]
        result = self.execute([select("x","lost"),select("a"),select("b","n")])
        self.assertIn("待核实 1 项", result["status"])
        self.assertEqual(result["pending"][0]["item_id"],"x")
        self.forms["a"].data.update(status="graded")
        snap = self.execute([request(result["tasks"][0],"verify")], dict.fromkeys(OPTIONS,False))
        self.assertEqual(snap["tasks"][0]["state"],"graded")
        self.assertIn("测验已提交 1 项", snap["status"])
        self.assertIn("未重复发送", snap["message"])
        self.assertEqual([v.count for v in self.forms.values()],[1,1])

    def test_unrecognized_receipt_keeps_original_record_without_resending(self):
        self.setup_rows([old("a")])
        self.web.items.return_value = [self.quiz("a")]
        self.forms["a"].result = "unknown"
        unknown, = self.execute([select("a")])["tasks"]
        self.web.items.return_value = [Item("a", "原卷", "other", passed=True)]
        result = self.execute([request(unknown, "verify")])
        self.assertIn("仍待核实 1 项", result["status"])
        self.assertIn("原入口", result["tasks"][0]["reason"])
        self.assertEqual(result["tasks"][0]["state"], "unknown")
        self.assertEqual(self.forms["a"].count, 1)

    def test_changed_task_type_cannot_be_sent(self):
        self.setup_rows([old("q",task_type="quiz")])
        self.web.items.return_value = [Item("q","改为讨论","discussion",resource="q")]
        snap = self.execute([select("q")])
        self.assertEqual(snap["pending"][0]["task_type"], "discussion")
        self.assertIn("变化",snap["pending"][0]["reason"])
        self.ai.discussion.assert_not_called()
        self.assertFalse(self.opened)

    def test_video_and_quiz_share_one_section_no_other_playback(self):
        self.setup_rows([old("v",kind="manual",counted=True),old("q"),old("x")])
        self.web.items.return_value = [Item("v","v"),self.quiz("q"),Item("x","x"),Item("z","z")]
        self.web.poll.return_value = dict(ended=True,position=10,duration=10)
        self.web.passed.side_effect = [False,True]
        snap = self.execute([select("v",action="replay"),select("q"),select("x")])
        self.assertEqual(self.web.play.call_count,1)
        self.web.items.assert_called_once()
        self.assertEqual(self.forms["q"].count,1)
        self.assertEqual(snap["pending"][0]["item_id"],"x")
        self.assertEqual(snap["pending"][0]["kind"],"manual")


class EngineTest(unittest.TestCase):
    setUp = plugin.PluginTests.setUp

    def test_queued_selection_is_frozen_and_sync_scope_required(self):
        video = VideoStore(self.eng._db)
        video.save(self.scope,dict(pending=[old("a"),old("b")]))
        reqs = [select("a")]
        self.assertFalse(self.eng.video_batch(self.course, reqs))
        self.plugin.sync()
        course = self.lists[-1][0]
        self.assertFalse(self.eng.video_batch(course, [select("unlisted")]))
        with patch.object(self.eng,"_launch",return_value=True) as launch, patch(
                "src.video.plugin.ChaoxingBrowser") as web:
            self.assertTrue(self.eng.video_batch(course,reqs))
            reqs[0]["item_id"] = "b"
            browser = web.return_value
            browser.page.is_closed.return_value = False
            browser.chapters.return_value = [Chapter("s","测试")]
            browser.items.return_value = [Item("a","测试","quiz",resource="a"), Item("b","测试","quiz",resource="b")]
            self.eng._perform_video(launch.call_args.args[0])
            self.assertEqual(self.status[-1]["tasks"][0]["state"],"off")
            self.assertEqual(self.status[-1]["pending"][0]["item_id"],"b")
            browser.play.assert_not_called()


class BrowserTest(unittest.TestCase):
    setUpClass = classmethod(pages.ChapterFormTests.setUpClass.__func__)
    setUp = pages.ChapterFormTests.setUp
    route = pages.ChapterFormTests.route

    def test_classroom_test_and_unselected_topic(self):
        self.quiz = self.quiz.replace("章节测验","课堂测试")
        self.web.page.goto(pages.HOST+"/mycourse/studentstudy?chapterId=101")
        self.web.chapters = lambda:[pages.CHAPTER]
        items = self.web.items(pages.CHAPTER)
        quiz,topic = items
        self.assertEqual((quiz.kind,topic.kind),("quiz","discussion"))
        db = Database(":memory:")
        self.addCleanup(db.close)
        store = ChapterStore(db,digest("test"))
        store.save_options(OPTIONS)
        video = VideoStore(db)
        video.save(store.scope,dict(pending=[old(i.key,"101") for i in items]))
        ai = Mock()
        ai.answer.side_effect = lambda q: pages.ANSWERS[q.id]
        tasks = ChapterTasks(self.web,store,OPTIONS,ai,lambda:None)
        runner = VideoRun(self.web,store.scope,video,lambda _:None,lambda:None,
                          self.fail, tasks=tasks)
        runner.batch(prepare_batch([select(quiz.key,"101")],runner.issues,store,OPTIONS))
        self.assertEqual(tasks.rows[0]["state"],"submitted")
        self.assertEqual(self.web.page.frames[-1].evaluate("window.sent"),1)
        self.assertEqual(runner.snapshot["pending"][0]["task_type"],"discussion")
        ai.discussion.assert_not_called()
        self.assertEqual(len(self.ctx.pages),1)


if __name__ == "__main__":
    unittest.main()
