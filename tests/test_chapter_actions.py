"""离线章节策略与崩溃恢复，所有发送均由计数器代替。"""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.fetcher import Question
from src.db.db import Database
from src.video.chapter_ai import ChapterAI, normalize, normalize_reply
from src.video.chapter_store import ChapterStore, PopupHistory, digest
from src.video.chapters import ChapterTasks
from src.video.models import AccountChanged, Chapter, Item, NeedsUser
from src.video.storage import make_scope

CHAPTER = Chapter("s", "2.5 习题")
QUIZ = Item("q", "习题四", "quiz", resource="quiz-id")
TOPIC = Item("t", "讨论", "discussion", resource="topic-id")
OPTIONS = dict(popup=True, quiz=True, discussion=True, auto_submit=True)
REVIEW = dict(OPTIONS, auto_submit=False)


def form_data(n=1, remaining=2):
    return dict(id=QUIZ.resource, questions=[Question(str(i), "单选题", "0", "第%d题" % i, ["甲","乙"])
                                              for i in range(n)], total=n, remaining=remaining,
                status="open", attempt="a", existing={})


class Form:
    def __init__(self, data):
        self.data = data
        self.count = self.reads = 0
        self.result = "submitted"
        self.filled = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self):
        self.reads += 1
        return self.data

    def fill(self, answers):
        self.filled = answers

    def submit(self):
        self.before_send()
        self.count += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def reply(self, text):
        self.text = text
        return self.submit()


class Actions(unittest.TestCase):
    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.store = ChapterStore(self.db, digest("class A"))
        self.store.save_options(OPTIONS)
        self.ai = Mock()
        self.ai.answer.return_value = "A"
        self.ai.discussion.return_value = "这样可以减少浪费。"
        self.form = Form(form_data())
        self.guard = Mock()

    def tasks(self):
        return ChapterTasks(None, self.store, self.store.options(), self.ai, self.guard,
                            factory=lambda *args: self.form)

    def run_item(self, item=QUIZ, **kw):
        self.tasks().process(CHAPTER, item, **kw)
        return self.store.detail(digest(item.kind, item.resource))

    def test_recovered_optional_topic_needs_selection_before_participation(self):
        topic = Item("card", "测试话题", "discussion", resource="one", bbs=True, bbs_optional=True,
                     bbs_aliases=("old1", "old2"))
        self.form.data = dict(id="one", topic=topic.title, status="open")
        self.form.result = "replied"
        self.run_item(topic, action="discover", recovered=True)
        self.run_item(topic)
        summary, = self.store.summaries()
        self.assertEqual((summary["state"], summary["bbs_optional"]), ("off", True))
        self.assertEqual((self.form.reads, self.form.count), (0, 0))
        self.ai.discussion.assert_not_called()
        self.assertFalse(self.store.receipt("discussion", "one"))
        self.run_item(topic, action="retry", key=summary["key"])
        self.assertEqual(self.form.count, 1)
        self.assertEqual(self.store.summaries()[0]["state"], "replied")

    def test_isolated_preferences_and_migration(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "test.db"
            old = sqlite3.connect(path)
            old.execute("CREATE TABLE video_progress(scope TEXT PRIMARY KEY, state TEXT)")
            old.execute("INSERT INTO video_progress VALUES ('test','v123')")
            old.commit()
            old.close()
            ids = [make_scope(a, dict(course_id="77", clazzid=b)) for a,b in
                   [("1","10"), ("1","11"), ("2","10")]]
            db = Database(path)
            ChapterStore(db, ids[0]).save_options(OPTIONS)
            ChapterStore(db, ids[1]).save_options(dict(popup=True))
            db.close()
            db = Database(path)
            self.assertEqual(db.read_video_progress("test"), "v123")
            self.assertEqual(ChapterStore(db, ids[0]).options(), OPTIONS)
            self.assertEqual(sum(ChapterStore(db, ids[1]).options().values()), 1)
            self.assertFalse(any(ChapterStore(db, ids[2]).options().values()))
            db.close()
            backup, = Path(temp).glob("*.bak*")
            con = sqlite3.connect(backup)
            self.assertEqual(con.execute("SELECT state FROM video_progress").fetchone()[0], "v123")
            self.assertFalse(con.execute("SELECT name FROM sqlite_master WHERE name='chapter_sends'").fetchone())
            con.close()

    def test_duplicate_popup_survives_new_session(self):
        stamp = (("intro", "item"), "弹题内容")
        PopupHistory(self.store).add(stamp)
        self.assertIn(stamp, PopupHistory(self.store))
        with self.assertRaises(NeedsUser):
            PopupHistory(self.store).add(stamp)
        self.assertNotIn(stamp, PopupHistory(ChapterStore(self.db, digest("class B"))))

    def test_disabled_does_not_enter_forms(self):
        self.store.save_options({})
        self.assertEqual(self.run_item()["state"], "off")
        self.assertEqual(self.run_item(TOPIC)["state"], "off")
        self.assertFalse(self.form.reads)
        self.assertFalse(self.ai.mock_calls)

    def test_missing_one_answer_resume_only_missing(self):
        self.form.data = form_data(15)
        self.ai.answer.side_effect = lambda q: "" if q.id=="3" else "B"
        row = self.run_item()
        self.assertEqual(row["state"], "pending")
        self.assertEqual(sum(bool(q["answer"]) for q in row["questions"]), 14)
        self.assertEqual(self.form.count, 0)
        self.ai.answer.side_effect = None
        self.run_item(action="retry", key=row["key"])
        self.assertEqual(self.ai.answer.call_count, 16)
        self.assertEqual(self.form.count, 1)
        self.assertEqual(self.form.filled["3"], "A")
        self.assertEqual(self.form.filled["2"], "B")

    def test_missing_questions_and_missing_image(self):
        self.form.data = form_data(14)
        self.form.data["total"] = 15
        row = self.run_item()
        self.assertEqual(row["state"], "pending")
        self.form.data["total"] = 14
        self.form.data["questions"][1].images = ["https://example.invalid/?enc=secret"]
        row = self.run_item(action="retry", key=row["key"])
        self.assertNotIn("secret", str(row))
        self.assertFalse(row["questions"][1]["answer"])
        self.assertFalse(self.form.count)

    def test_remaining_and_manual_confirmation(self):
        for remaining in [1, None, 0, 2, -1]:
            with self.subTest(remaining=remaining):
                self.store = ChapterStore(self.db, digest("new",remaining))
                self.store.save_options(REVIEW)
                self.form = Form(form_data(remaining=remaining))
                row = self.run_item()
                if remaining != 0:
                    self.assertEqual(row["state"], "confirm")
                    self.assertIsNone(self.form.filled)
                    self.run_item(action="confirm", key=row["key"], revision=row["revision"],
                                  answers={"0":"B"})
                    self.assertEqual(self.form.filled, {"0":"B"})
                self.run_item()
                self.assertEqual(self.form.count, int(remaining != 0))

    def test_auto_submit_includes_last_and_unreported_attempts(self):
        for remaining in [1, None, 0, 2, -1]:
            with self.subTest(remaining=remaining):
                self.store = ChapterStore(self.db, digest("auto",remaining))
                self.store.save_options(OPTIONS)
                self.form = Form(form_data(remaining=remaining))
                row = self.run_item()
                self.assertEqual(row["state"], "submitted" if remaining != 0 else "closed")
                self.assertEqual(self.form.count, int(remaining != 0))
                if remaining in (1, None):
                    self.assertTrue(self.form.confirmed_last_attempt)

    def test_old_options_default_to_manual_and_enabling_does_not_submit_without_selection(self):
        self.store.save_options(dict(quiz=True, discussion=True, popup=True))
        self.assertFalse(self.store.options()["auto_submit"])
        row = self.run_item()
        self.assertEqual(row["state"], "confirm")
        with self.assertRaises(NeedsUser):
            self.run_item(action="retry", key=row["key"])
        self.store.save_options(OPTIONS)
        self.assertEqual(self.run_item()["state"], "confirm")
        self.assertFalse(self.form.count)
        self.assertEqual(self.run_item(action="retry", key=row["key"])["state"], "submitted")
        self.ai.answer.assert_called_once()

    def test_disable_auto_before_reservation_prevents_submit(self):
        self.form.fill = lambda _:self.store.save_options(REVIEW)
        row = self.run_item()
        self.assertFalse(self.form.count)
        self.assertFalse(self.store.receipt("quiz", QUIZ.resource))
        self.assertEqual(row["state"], "pending")

    def legacy(self, state, receipt=""):
        key = digest("quiz", QUIZ.resource)
        row = dict(key=key, type="quiz", target=QUIZ.resource, state=state, revision="old",
                   section_id=CHAPTER.key, item_id=QUIZ.key, attempt=digest(QUIZ.resource, "a"),
                   questions=[dict(id="0", fingerprint="bad", answer="B", stem="旧版误读")])
        if receipt:
            self.store.save(dict(row, state="unknown"), reserve=True)
        self.store.save(row)
        return key

    def test_migration_quarantines_legacy_drafts_until_reread(self):
        for old in ["confirm", "pending", "unknown"]:
            with self.subTest(old=old):
                self.store = ChapterStore(self.db, digest("legacy", old))
                self.store.save_options(REVIEW)
                key = self.legacy(old)
                self.assertNotIn("questions", self.store.detail(key))
                self.assertFalse(self.store.draft(key, "old"))
                self.assertEqual(self.store.migrate_quiz_drafts(), 1)
                self.assertEqual(self.store.migrate_quiz_drafts(), 0)
                self.assertEqual(self.store.detail(key)["state"], "pending")
                self.assertEqual(self.store.summaries()[0]["item_id"], QUIZ.key)
                with self.assertRaises(NeedsUser):
                    self.run_item(action="confirm", key=key, revision="old", answers={"0":"B"})
                self.ai.answer.reset_mock()
                row = self.run_item(action="retry", key=key)
                self.ai.answer.assert_called_once()
                self.assertEqual(row["text_version"], 2)
                self.assertEqual(row["state"], "confirm")
                self.assertEqual(row["questions"][0]["answer"], "A")
                self.assertEqual(self.store.migrate_quiz_drafts(), 0)
                self.assertFalse(self.form.count)

    def test_migrated_web_draft_reanswers_and_conflict_waits(self):
        key = self.legacy("pending")
        self.store.migrate_quiz_drafts()
        self.form.data["existing"] = {"0": "B"}
        row = self.run_item(action="retry", key=key)
        self.ai.answer.assert_called_once()
        self.assertEqual(row["state"], "confirm")
        self.assertEqual(row["questions"][0]["answer"], "A")
        self.assertIsNone(self.form.filled)
        self.assertEqual(self.run_item(action="retry", key=key)["state"], "confirm")
        self.assertFalse(self.form.count)
        self.form.data["existing"] = {}
        self.assertEqual(self.run_item(action="retry", key=key)["state"], "submitted")
        self.assertEqual(self.form.filled, {"0":"A"})

    def test_migration_preserves_receipt_until_explicit_matching_verified_open(self):
        for old in ("submitted", "unknown"):
            with self.subTest(old=old):
                self.store = ChapterStore(self.db, digest("sent", old))
                self.store.save_options(OPTIONS)
                self.form = Form(form_data())
                key = self.legacy(old, receipt=old)
                self.store.migrate_quiz_drafts()
                self.assertEqual(self.store.detail(key)["state"], "unknown")
                self.assertEqual(self.run_item(action="verify", key=key)["state"], "unknown")
                self.form.data.update(verified_open=True, id="different")
                self.assertEqual(self.run_item(action="verify", key=key)["state"], "unknown")
                self.form.data["id"] = QUIZ.resource
                self.assertEqual(self.run_item()["state"], "unknown")
                for attempt in ("", "changed"):
                    self.form.data["attempt"] = attempt
                    self.assertEqual(self.run_item(action="verify", key=key)["state"], "unknown")
                self.form.data["attempt"] = "a"
                self.assertEqual(self.store.receipt("quiz", QUIZ.resource), old)
                self.assertEqual(self.run_item(action="verify", key=key)["state"], "pending")
                self.assertFalse(self.store.receipt("quiz", QUIZ.resource))
                self.assertFalse(self.form.count)
                self.assertEqual(self.run_item(action="retry", key=key)["state"], "submitted")
                self.assertEqual(self.form.filled, {"0":"A"})
                self.assertEqual(self.form.count, 1)

    def test_fresh_unknown_can_only_reopen_on_separate_verify(self):
        self.form.result = "unknown"
        self.form.data["verified_open"] = True
        row = self.run_item()
        self.assertEqual(row["state"], "unknown")
        self.assertEqual(self.form.count, 1)
        self.assertEqual(self.run_item(action="verify",key=row["key"])["state"],"pending")
        self.assertFalse(self.store.receipt("quiz", QUIZ.resource))
        self.assertEqual(self.form.count, 1)

    def test_graded_result_must_match_original_attempt_even_when_card_is_passed(self):
        self.form.result = 'unknown'
        row = self.run_item()
        self.assertEqual(row['state'], 'unknown')
        card = Item(QUIZ.key, QUIZ.title, 'quiz', True, QUIZ.resource, review=True)
        self.form.data.update(review=True, status='passed', attempt='another')
        self.assertEqual(self.run_item(card, action='verify', key=row['key'])['state'], 'unknown')
        self.assertEqual(self.store.receipt('quiz', QUIZ.resource), 'unknown')
        self.form.data['attempt'] = 'a'
        self.assertEqual(self.run_item(card, action='verify', key=row['key'])['state'], 'passed')
        self.assertEqual(self.store.receipt('quiz', QUIZ.resource), 'passed')
        self.assertEqual(self.form.count, 1)
        self.ai.answer.assert_called_once()

    def test_verified_open_cannot_release_another_attempt(self):
        key = self.legacy("unknown", receipt="unknown")
        self.store.migrate_quiz_drafts()
        self.db.conn.execute("UPDATE chapter_sends SET revision='newer'")
        self.form.data["verified_open"] = True
        self.assertEqual(self.run_item(action="verify",key=key)["state"],"unknown")
        self.assertEqual(self.store.receipt("quiz", QUIZ.resource),"unknown")
        self.assertFalse(self.form.count)

    def test_legacy_verified_submitted_is_not_migrated_twice(self):
        key = self.legacy("submitted", receipt="submitted")
        self.store.migrate_quiz_drafts()
        self.form.data["status"] = "submitted"
        self.assertEqual(self.run_item(action="verify",key=key)["state"], "submitted")
        self.assertEqual(self.store.migrate_quiz_drafts(), 0)
        self.assertNotIn("questions", self.store.detail(key))
        self.assertEqual(self.store.receipt("quiz", QUIZ.resource),"submitted")
        self.assertFalse(self.form.count)

    def test_confirmation_never_applied_to_changed_form(self):
        self.store.save_options(REVIEW)
        self.form.data["remaining"] = 1
        row = self.run_item()
        self.form.data["questions"][0].options.reverse()
        row = self.run_item(action="confirm", key=row["key"], revision=row["revision"], answers={"0":"A"})
        self.assertEqual(row["state"], "pending")
        self.assertFalse(self.form.count)
        self.form.data["attempt"] = "b"
        self.run_item(action="retry", key=row["key"])
        self.assertEqual(self.ai.answer.call_count, 2)

    def test_manual_answer_preserved(self):
        self.form.data["existing"] = {"0":"B"}
        self.run_item()
        self.assertEqual(self.form.filled, {"0":"B"})
        self.ai.answer.assert_not_called()

    def test_lost_receipt_or_exit_never_reposts(self):
        self.form.result = NeedsUser("断网")
        row = self.run_item()
        self.assertEqual(row["state"], "unknown")
        self.assertGreaterEqual(self.form.reads, 3)
        self.form.data["status"] = "closed"
        self.assertEqual(self.run_item(action="verify", key=row["key"])["state"], "unknown")
        self.run_item()
        self.form.data["status"] = "graded"
        self.assertEqual(self.run_item()["state"], "graded")
        self.assertEqual(self.form.count, 1)

    def test_crash_after_send_before_saving(self):
        self.form.result = RuntimeError("模拟退出")
        with self.assertRaises(RuntimeError):
            self.run_item()
        self.form.result = "submitted"
        self.assertEqual(self.run_item()["state"], "unknown")
        self.assertEqual(self.form.count, 1)
        with self.assertRaises(NeedsUser):
            self.store.save(self.store.detail(digest("quiz","quiz-id")), reserve=True)

    def test_failed_write_and_changed_account_block_submit(self):
        self.db.conn.execute("CREATE TRIGGER fail BEFORE INSERT ON chapter_sends "
                             "BEGIN SELECT RAISE(ABORT,'fault'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.run_item()
        self.assertFalse(self.form.count)
        self.guard.side_effect = AccountChanged("已换号")
        with self.assertRaises(AccountChanged):
            self.run_item(action="retry", key=digest("quiz","quiz-id"))
        self.assertFalse(self.form.count)

    def test_reply_only_known_open_once(self):
        self.form.data = dict(id=TOPIC.resource, topic="节约有什么好处？", status="unknown")
        row = self.run_item(TOPIC)
        self.assertEqual(row["state"], "unknown")
        self.form.data["status"] = "open"
        row = self.run_item(TOPIC, key=row["key"], action="verify")
        self.assertFalse(self.form.count)
        self.form.result = "replied"
        self.run_item(TOPIC, key=row["key"], action="retry")
        self.tasks().process(Chapter("s2","同一讨论"), TOPIC)
        self.assertEqual(self.form.count, 1)
        self.ai.discussion.assert_called_once_with("节约有什么好处？")

    def test_discussion_reply_length_limit(self):
        text = "答" * 150
        self.assertEqual(normalize_reply(" " + text + "\n"), text)
        self.assertEqual(normalize_reply(text + "。"), "")

    def test_discussion_retries_with_shorter_prompt_and_posts_once(self):
        provider = Mock()
        provider.chat.side_effect = ["答" * 151, " 可以减少浪费。 "]
        self.ai = ChapterAI(lambda: None, provider)
        self.form.data = dict(id=TOPIC.resource, topic="节约有什么好处？", status="open")
        self.form.result = "replied"
        self.assertEqual(self.run_item(TOPIC)["state"], "replied")
        first, retry = (call.args[0] for call in provider.chat.call_args_list)
        self.assertEqual(first[1], retry[1])
        self.assertIn("精简", retry[0]["content"])
        self.assertNotEqual(first[0], retry[0])
        self.assertEqual((self.form.count, self.form.text), (1, "可以减少浪费。"))

    def test_discussion_invalid_replies_and_provider_errors_stay_pending(self):
        for result, reason in [("答" * 151, "151 字"), (RuntimeError("secret-key"), "模型请求失败")]:
            with self.subTest(reason=reason):
                self.store = ChapterStore(self.db, digest("discussion", reason))
                self.store.save_options(OPTIONS)
                self.form = Form(dict(id=TOPIC.resource, topic="问题", status="open"))
                provider = Mock()
                provider.chat.side_effect = [result, result]
                self.ai = ChapterAI(lambda: None, provider)
                row = self.run_item(TOPIC)
                self.assertEqual(provider.chat.call_count, 2)
                self.assertEqual((row["state"], row["text"]), ("pending", ""))
                self.assertIn(reason, row["reason"])
                self.assertNotIn("secret-key", str(row))
                self.assertFalse(self.form.count)
                self.assertFalse(self.store.receipt("discussion", TOPIC.resource))

    def test_discussion_manual_confirm_edited_and_retry(self):
        for action in ("confirm", "retry"):
            with self.subTest(action=action):
                self.store = ChapterStore(self.db, digest("discussion", action))
                self.store.save_options(REVIEW)
                self.form = Form(dict(id=TOPIC.resource, topic="问题", status="open"))
                self.form.result = "replied"
                self.ai.discussion.reset_mock()
                row = self.run_item(TOPIC)
                self.assertEqual(row["state"], "confirm")
                self.assertEqual(row["topic"], "问题")
                self.assertEqual(row["text"], self.ai.discussion.return_value)
                self.assertFalse(self.form.count)
                if action == "retry":
                    self.store.save_options(OPTIONS)
                    self.assertEqual(self.run_item(TOPIC)["state"], "confirm")
                    result = self.run_item(TOPIC, key=row["key"], action=action)
                    self.assertEqual(self.form.text, row["text"])
                else:
                    result = self.run_item(TOPIC, key=row["key"], action=action,
                                           revision=row["revision"], answers={"text":"自行修改。"})
                    self.assertEqual(self.form.text, "自行修改。")
                self.ai.discussion.assert_called_once()
                self.assertEqual(self.form.count, 1)
                self.assertEqual(result["state"], "replied")

    def test_discussion_invalid_or_changed_confirm_never_posts(self):
        self.store.save_options(REVIEW)
        for changed in (False, True):
            self.form = Form(dict(id=TOPIC.resource, topic="问题", status="open"))
            row = self.run_item(TOPIC) if not changed else self.run_item(TOPIC,action="retry")
            if changed:
                self.form.data["topic"] = "另一个问题"
            self.run_item(TOPIC, key=row["key"], action="confirm", revision=row["revision"],
                          answers={"text": "回复。" if changed else "https://example.invalid"})
            self.assertFalse(self.form.count)

    def test_already_submitted_graded_replied_no_model(self):
        self.form.data["status"] = "submitted"
        self.run_item()
        self.form.data = dict(id=TOPIC.resource, status="replied")
        self.run_item(TOPIC)
        self.assertFalse(self.ai.mock_calls)
        self.assertFalse(self.form.count)

    def test_strict_answer_mapping_and_bounded_retries(self):
        q = Question("x", "多选题","1","示例", ["甲","乙","丙"])
        for bad in ["A","ACD","AA","我选AB","A或B"]:
            self.assertEqual(normalize(q,bad),"")
        self.assertEqual(normalize(q,"C、A"),"AC")
        q = Question("x","判断题","3","示例",["错","对"])
        self.assertEqual(normalize(q,"正确"), "B")
        provider = Mock()
        provider.chat.return_value = "猜测A"
        with self.assertRaises(NeedsUser):
            ChapterAI(lambda:None, provider).answer(q)
        self.assertEqual(provider.chat.call_count, 2)

    def test_cancel_while_model_running(self):
        started, release = Event(), Event()
        def slow(messages):
            started.set()
            release.wait(3)
            return "A"
        def stop():
            if started.is_set():
                raise AccountChanged("更换身份")
        provider = Mock()
        provider.chat.side_effect = slow
        self.ai = ChapterAI(stop, provider)
        try:
            with self.assertRaises(AccountChanged):
                self.run_item()
        finally:
            release.set()
        self.assertFalse(self.form.count)
        self.assertIsNone(self.form.filled)


if __name__ == "__main__":
    unittest.main()
