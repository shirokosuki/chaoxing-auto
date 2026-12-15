"""内置插件的隔离、退出及账号变更检查。不读取任何真实配置。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from playwright.sync_api import Error
from src.core.auth import launch_window
from src.core.engine import AutomationEngine
from src.db.db import Database
from src.video.models import AccountChanged, Blocked, Chapter, Item, NeedsUser, QuizUncertain, VideoQuiz
from src.video.plugin import account_id
from src.video.storage import VideoStore, make_scope, normalize_courses


COURSE = dict(name="演示", href="https://mooc1.chaoxing.com/visit/stucoursemiddle?courseid=1&clazzid=2")


class PluginTests(unittest.TestCase):
    def setUp(self):
        self.eng = AutomationEngine(auth=Mock(), course_finder=Mock())
        self.eng._db = Database(":memory:")
        self.addCleanup(self.eng._db.close)
        self.plugin = self.eng.video
        self.ctx = Mock()
        self.ctx.cookies.return_value = [dict(name="_uid", value="25")]
        self.plugin._open = Mock(side_effect=lambda **kw: setattr(self.plugin, "context", self.ctx))
        self.eng.course_finder.find_courses.return_value = [COURSE]
        self.course = normalize_courses([COURSE])[0]
        self.scope = make_scope("25", self.course)
        self.course["scope"] = self.scope
        self.lists, self.status = [], []
        self.eng.video_courses.connect(self.lists.append)
        self.eng.video_update.connect(self.status.append)

    def test_video_log_is_live_persistent_and_not_written_every_poll(self):
        events = []
        self.eng.log.connect(lambda level, message: events.append((level, message)))
        self.plugin.sync()
        self.plugin.cleanup()
        with patch("src.video.plugin.ChaoxingBrowser") as browser, patch("src.video.runner.VideoRun._delay"):
            web = browser.return_value
            web.page.is_closed.return_value = False
            web.chapters.return_value = [Chapter("c", "5.2 示例")]
            web.items.return_value = [Item("v", "4.13.mp4", passed=False)]
            web.passed.side_effect = [False, True]
            web.poll.side_effect = [dict(position=i, duration=60, ended=i == 60) for i in range(61)]
            self.plugin.start(self.lists[-1][0])
        entries = [(e["level"], e["message"]) for e in reversed(self.eng._db.list_logs())]
        self.assertEqual(entries, events)
        self.assertLess(len(entries), 15)
        logs = "\n".join(msg for _, msg in entries if msg.startswith("视频连播 · "))
        self.assertIn("已同步 1 门课程", logs)
        self.assertIn("「演示」 5.2 示例 · 4.13.mp4 · 正在连播", logs)
        self.assertIn("平台已确认视频达标", logs)
        self.assertNotIn(self.scope, logs)
        self.assertNotIn(COURSE["href"], logs)

    def test_video_log_reports_failed_discussion_without_topic_answer_or_secrets(self):
        from test_chapter_actions import Form
        self.plugin.sync()
        self.plugin.cleanup()
        course = self.lists[-1][0]
        course["ai"].update(discussion=True, auto_submit=True)
        self.eng.video_save_options(course, course["ai"])
        topic = Item("i", "不应记录的话题", "discussion", resource="discussion-1")
        form = Form(dict(id=topic.resource, topic=topic.title, status="open"))
        with patch("src.video.plugin.ChaoxingBrowser") as browser, patch(
                "src.video.discussion.Discussion", return_value=form), patch(
                "src.video.chapter_ai.ChapterAI._provider") as provider:
            web = browser.return_value
            web.page.is_closed.return_value = False
            web.chapters.return_value = [Chapter("c", "2.3 示例")]
            web.items.return_value = [topic]
            provider.return_value.chat.return_value = "密" * 186
            self.plugin.start(course)
        self.assertEqual(form.count, 0)
        self.plugin.failed(Error("sensitive details https://private.site"))
        self.plugin._log("WARN", "token=hidden-value uid=445566 https://private.site")
        rows = self.eng._db.list_logs()
        logs = "\n".join(e["message"] for e in rows)
        self.assertIn("2.3 示例 · 章节讨论 · 模型回复有 186 字", logs)
        self.assertIn("正在重试一次", logs)
        self.assertTrue(any(e["level"] == "ERROR" and "连播中断" in e["message"] for e in rows))
        for secret in (topic.title, "密密", "sensitive", "private.site", "hidden-value", "445566"):
            self.assertNotIn(secret, logs)

    def test_replay_log_reports_receipt_and_pause_without_disclosing_popup_contents(self):
        self.plugin.sync()
        self.plugin.cleanup()
        course = self.lists[-1][0]
        course["ai"].update(popup=True)
        self.eng.video_save_options(course, course["ai"])
        VideoStore(self.eng._db).save(self.scope, dict(
            cursor=["later", "video"], pending=[dict(section_id="5", item_id="v", kind="unknown",
            chapter="5.2 示例", title="4.13.mp4", reason="该弹题已有发送记录")]))
        hold = self.plugin.hold
        def acknowledge(reason):
            hold(reason)
            self.eng.resume()
        with patch("src.video.plugin.ChaoxingBrowser") as browser, patch("src.video.runner.VideoRun._delay"), \
                patch.object(self.plugin, "hold", side_effect=acknowledge), \
                patch("src.video.plugin.ChapterAI") as ai:
            web = browser.return_value
            web.page.is_closed.return_value = False
            web.chapters.return_value = [Chapter("5", "5.2 示例")]
            web.items.return_value = [Item("v", "4.13.mp4", passed=False)]
            web.passed.side_effect = [False, True]
            web.play.side_effect = QuizUncertain("已有发送记录")
            web.poll.return_value = dict(ended=True, position=60)
            self.plugin.start(course, hidden=False, targets=[("5", "v")])
            web.resume_after_quiz.assert_called_once()
            ai.return_value.answer.assert_not_called()
            ai.return_value.answer.side_effect = NeedsUser("模型请求失败。")
            with self.assertRaisesRegex(VideoQuiz, "模型请求失败"):
                web.quiz_handler(Mock(type_name="判断题", stem="不应记录的题目"))
        logs = "\n".join(e["message"] for e in self.eng._db.list_logs())
        self.assertIn("5.2 示例 · 4.13.mp4 · 已暂停。弹题已有发送记录", logs)
        self.assertIn("已恢复原播放器", logs)
        self.assertNotIn("不应记录的题目", logs)

    def test_sync_and_readback_are_scoped(self):
        store = VideoStore(self.eng._db)
        store.save(self.scope, dict(title="上次位置", records={"secret": True}, finished=False))
        self.eng._prepared = [(COURSE, {"title": "已有清单"})]
        self.plugin.sync()
        c = self.lists[0][0]
        self.assertEqual(c["saved"]["title"], "上次位置")
        self.assertNotIn("records", c["saved"])
        self.assertEqual(self.eng.prepared_count, 1)
        self.ctx.cookies.return_value = [dict(name="UID", value="26")]
        self.plugin.sync()
        self.assertEqual(self.lists[-1][0]["saved"], {})
        with self.assertRaises(AccountChanged):
            self.plugin.start(c)

    def test_scoped_switches_and_one_time_skip_do_not_change_preferences(self):
        options = dict(popup=True, quiz=True, discussion=False, auto_submit=True)
        self.assertFalse(self.eng.video_save_options(self.course, options))
        self.plugin.sync()
        selection = self.lists[-1][0]
        self.assertFalse(any(selection["ai"].values()))
        self.assertTrue(self.eng.video_save_options(selection, options))
        self.plugin.sync()
        current = self.lists[-1][0]
        self.assertEqual(current["ai"], options)
        with patch("src.video.plugin.ChaoxingBrowser") as browser, patch(
                "src.video.chapter_ai.create_provider") as provider:
            web = browser.return_value
            web.page.is_closed.return_value = False
            web.chapters.return_value = [Chapter("1", "绪论")]
            web.items.return_value = [Item("q", "判断题", "quiz", resource="Q")]
            self.plugin.start(dict(current,ai={}))
            provider.assert_not_called()
            self.assertEqual(self.status[-1]["tasks"][0]["state"], "off")
            self.assertFalse(self.plugin.run.popup_enabled)
            self.assertEqual(self.plugin.run.tasks.store.options(), options)
        self.plugin.cleanup()
        self.ctx.cookies.return_value = [dict(name="_uid", value="30")]
        self.plugin.sync()
        self.assertFalse(any(self.lists[-1][0]["ai"].values()))
        self.assertFalse(self.eng.video_save_options(current, {}))
        self.assertEqual(self.eng.video_task_detail(current, self.status[-1]["tasks"][0]["key"]), {})

    def test_engine_confirms_only_one_saved_revision(self):
        from test_chapter_actions import Form, form_data, QUIZ, CHAPTER
        self.plugin.sync()
        selected = self.lists[-1][0]
        selected["ai"]["quiz"] = True
        self.assertTrue(self.eng.video_save_options(selected, selected["ai"]))
        form = Form(form_data(remaining=1))
        with patch("src.video.plugin.ChaoxingBrowser") as browser, patch(
                "src.video.chapter_quiz.ChapterQuiz", return_value=form), patch(
                "src.video.plugin.ChapterAI") as ai, patch.object(
                self.eng, "_launch", side_effect=lambda job, **kw: self.eng._perform_video(job) or True):
            web = browser.return_value
            web.page.is_closed.return_value = False
            web.chapters.return_value = [CHAPTER]
            web.items.return_value = [QUIZ]
            ai.return_value.answer.return_value = "A"
            self.eng.video_start(selected)
            key = self.status[-1]["tasks"][0]["key"]
            detail = self.eng.video_task_detail(selected, key)
            self.assertEqual(detail["state"], "confirm")
            self.assertEqual(form.count, 0)
            self.assertFalse(self.eng.video_task_action(selected,key,"confirm",{"0":"B"},"wrong"))
            self.assertTrue(self.eng.video_task_action(selected,key,"confirm",{"0":"B"},detail["revision"]))
            self.assertEqual(form.filled, {"0":"B"})
            self.assertEqual(form.count, 1)
            self.assertFalse(self.eng.video_task_action(selected,key,"confirm",{"0":"B"},detail["revision"]))
            self.assertEqual(self.status[-1]["tasks"][0]["state"], "submitted")
            self.assertEqual(self.status[-1]["status"], "测验已提交")
            ai.return_value.answer.assert_called_once()

    def test_sync_migrates_drafts_and_reconciles_duplicate_records(self):
        from src.video.chapter_store import ChapterStore, digest
        store = ChapterStore(self.eng._db, self.scope)
        legacy = dict(key=digest("quiz", "x"), section_id="s", item_id="x", type="quiz",
                      state="confirm", revision="old", questions=[{"id":"q","answer":"B"}])
        store.save(legacy)
        pending = [dict(section_id="s", item_id="x", kind="other"),
                   dict(section_id="s", item_id="x", kind="manual", task_type="video"),
                   dict(section_id="different", item_id="x", kind="other")]
        VideoStore(self.eng._db).save(self.scope, dict(pending=pending))
        self.plugin.sync()
        current = self.lists[-1][0]
        self.assertFalse(current["ai"]["auto_submit"])
        self.assertEqual(current["saved"]["pending"], pending[1:])
        self.assertEqual(current["saved"]["tasks"][0]["state"], "pending")
        self.assertNotIn("questions", self.eng.video_task_detail(current, legacy["key"]))

    def test_sync_restores_unsent_optional_discussion_for_explicit_retry_only(self):
        from src.video.chapter_store import ChapterStore, digest
        from test_chapter_actions import Form, CHAPTER
        store = ChapterStore(self.eng._db, self.scope)
        store.save_options(dict(discussion=True, auto_submit=True))
        topic = Item("entry", "示例话题", "discussion", resource="target", bbs=True, bbs_optional=True)
        key = digest("discussion", topic.resource)
        row = dict(key=key, section_id=CHAPTER.key, item_id=topic.key, type="discussion",
                   state="unknown", target=topic.resource, title=topic.title, bbs_optional=True,
                   reason="无法核实平台状态，请稍后复查。", recovered_aliases=["old1", "old2"])
        store.save(row)
        other = ChapterStore(self.eng._db, digest("另一班级"))
        other.save(row)
        self.plugin.sync()
        course = self.lists[-1][0]
        task, = course["saved"]["tasks"]
        self.assertEqual(task["state"], "pending")
        self.assertEqual(task["recovered_aliases"], row["recovered_aliases"])
        self.assertEqual(other.detail(key), row)
        self.assertEqual(store.migrate_unsent_discussions(), 0)
        form = Form(dict(id=topic.resource, topic=topic.title, status="open"))
        form.result = "replied"
        with patch("src.video.plugin.ChaoxingBrowser") as browser, patch(
                "src.video.discussion.Discussion", return_value=form), patch(
                "src.video.plugin.ChapterAI") as ai, patch.object(
                self.eng, "_launch", side_effect=lambda job, **kw: self.eng._perform_video(job) or True):
            web = browser.return_value
            web.page.is_closed.return_value = False
            web.chapters.return_value = [CHAPTER]
            web.items.return_value = [topic]
            ai.return_value.discussion.return_value = "示例回复。"
            self.eng.video_start(course)
            ai.return_value.discussion.assert_not_called()
            self.assertEqual(form.count, 0)
            self.assertTrue(self.eng.video_task_action(course, key, "retry"))
            ai.return_value.discussion.assert_called_once_with(topic.title)
            self.assertEqual(form.count, 1)
            self.assertEqual(store.detail(key)["state"], "replied")
            self.plugin.sync()
            self.assertFalse(self.eng.video_task_action(course, key, "retry"))
            self.assertEqual(form.count, 1)

    def test_optional_discussion_migration_preserves_drafts_receipts_and_unrelated_tasks(self):
        from src.video.chapter_store import ChapterStore, digest, encode
        store = ChapterStore(self.eng._db, self.scope)
        con = self.eng._db.conn
        def old(target, **changes):
            row = dict(key=digest("discussion", target), section_id="s", item_id="entry-" + target,
                       type="discussion", state="unknown", target=target, bbs_optional=True,
                       reason="无法核实当前状态，请稍后复查。")
            row.update(changes)
            return row

        eligible = old("eligible")
        protected = [old("draft"), old("sent"), old("same-task"), old("same-topic"),
                     old("revision", revision="draft"), old("text", text="保留草稿"),
                     old("required", bbs_optional=False), old("wrong", key="different"),
                     old(""), old("off", state="off"), old("attempt", reason="发送结果不明"),
                     old("restored", bbs_retry_restored=True), old("other", type="quiz")]
        with con:
            for row in [eligible, *protected]:
                con.execute("INSERT INTO chapter_tasks VALUES (?,?,?)", (self.scope, row["key"], encode(row)))
            con.execute("INSERT INTO chapter_drafts VALUES (?,?,?,?)",
                        (self.scope, protected[0]["key"], "old", encode(dict(text="历史草稿"))))
            for target, key in [("sent", protected[1]["key"]), ("changed", protected[2]["key"]),
                                ("same-topic", "old-key")]:
                con.execute("INSERT INTO chapter_sends(scope,kind,target,task,revision,result) "
                            "VALUES (?,'discussion',?,?,'old','unknown')", (self.scope, target, key))
        self.assertEqual(store.migrate_unsent_discussions(), 1)
        self.assertEqual(store.detail(eligible["key"])["state"], "pending")
        self.assertEqual(store.migrate_unsent_discussions(), 0)
        for row in protected:
            self.assertEqual(store.detail(row["key"]), row)
        self.assertEqual(store.draft(protected[0]["key"], "old")["text"], "历史草稿")
        for target in ("sent", "changed", "same-topic"):
            self.assertEqual(store.receipt("discussion", target), "unknown")

    def test_discussion_manual_and_unknown_through_engine(self):
        from test_chapter_actions import Form, TOPIC, CHAPTER
        self.plugin.sync()
        course = self.lists[-1][0]
        course["ai"].update(discussion=True)
        self.eng.video_save_options(course, course["ai"])
        form = Form(dict(id=TOPIC.resource, topic="讨论题", status="open"))
        form.result = "unknown"
        with patch("src.video.plugin.ChaoxingBrowser") as browser, patch(
                "src.video.discussion.Discussion", return_value=form), patch(
                "src.video.plugin.ChapterAI") as ai, patch.object(
                self.eng, "_launch", side_effect=lambda job, **kw: self.eng._perform_video(job) or True):
            web = browser.return_value
            web.page.is_closed.return_value = False
            web.chapters.return_value = [CHAPTER]
            web.items.return_value = [TOPIC]
            ai.return_value.discussion.return_value = "简洁回复。"
            self.eng.video_start(course)
            key = self.status[-1]["tasks"][0]["key"]
            detail = self.eng.video_task_detail(course, key)
            self.assertEqual(detail["state"], "confirm")
            self.assertFalse(self.eng.video_task_action(course, key, "retry"))
            self.assertFalse(self.eng.video_task_action(course, key, "confirm", {"text":"修改。"}, "旧版本"))
            self.assertTrue(self.eng.video_task_action(course, key, "confirm", {"text":"修改。"}, detail["revision"]))
            self.assertEqual(form.text, "修改。")
            self.assertEqual(self.status[-1]["status"], "待核实 · 未确认发表")
            self.assertFalse(self.eng.video_task_action(course, key, "retry"))
            self.assertTrue(self.eng.video_task_action(course, key, "verify"))
            self.assertEqual(form.count, 1)
            ai.return_value.discussion.assert_called_once()

    def test_auto_retry_of_confirmed_draft_check_revision_again_after_queueing(self):
        from test_chapter_actions import Form, TOPIC, CHAPTER
        from src.video.chapter_store import ChapterStore
        self.plugin.sync()
        course = self.lists[-1][0]
        course["ai"].update(discussion=True)
        self.eng.video_save_options(course, course["ai"])
        form = Form(dict(id=TOPIC.resource, topic="讨论题", status="open"))
        form.result = "replied"
        with patch("src.video.plugin.ChaoxingBrowser") as browser, patch(
                "src.video.discussion.Discussion", return_value=form), patch(
                "src.video.plugin.ChapterAI") as ai, patch.object(self.eng, "_launch", return_value=True) as launch:
            web = browser.return_value
            web.page.is_closed.return_value = False
            web.chapters.return_value = [CHAPTER]
            web.items.return_value = [TOPIC]
            ai.return_value.discussion.return_value = "简洁回复。"
            self.eng.video_start(course)
            self.eng._perform_video(launch.call_args.args[0])
            key = self.status[-1]["tasks"][0]["key"]
            detail = self.eng.video_task_detail(course, key)
            course["ai"].update(auto_submit=True)
            self.assertFalse(self.eng.video_task_action(course, key, "retry"))
            self.eng.video_save_options(course, course["ai"])
            self.assertTrue(self.eng.video_task_action(course, key, "retry"))
            store = ChapterStore(self.eng._db, self.scope)
            store.save(dict(detail, revision="changed"))
            self.eng._perform_video(launch.call_args.args[0])
            self.assertEqual(form.count, 0)
            self.assertEqual(store.detail(key)["revision"], "changed")
            store.save(detail)
            self.assertTrue(self.eng.video_task_action(course, key, "retry"))
            self.eng._perform_video(launch.call_args.args[0])
            self.assertEqual(form.count, 1)
            self.assertEqual(self.status[-1]["status"], "回复已发表")
            ai.return_value.discussion.assert_called_once()

    def test_mixed_identity_is_rejected(self):
        self.ctx.cookies.return_value.append(dict(name="UID", value="98"))
        self.assertFalse(account_id(self.ctx))

    def test_show_and_mute_requests_are_handled_while_paused(self):
        engine, plugin = self.eng, self.plugin
        self.assertTrue(engine._begin(video=True))
        self.addCleanup(engine._on_job_finished)
        plugin.audio, plugin.window, plugin.web = Mock(), Mock(), Mock()
        plugin.hidden = True
        def handle_pause(reason):
            engine.video_set_hidden(True)
            engine.video_show()
            engine.video_set_muted(False)
            engine.video_set_muted(True)
        plugin.hold = handle_pause
        plugin.web.show.side_effect = engine.resume
        engine.video_checkpoint(plugin, "后台播放已暂停")
        self.assertFalse(plugin.hidden)
        plugin.window.show.assert_called_once()
        plugin.window.hide.assert_not_called()
        plugin.audio.set_muted.assert_called_once_with(True)
        self.assertEqual(self.status[-1], {"window_hidden": False})

    def test_hide_failure_reverts_state_but_keeps_mute(self):
        self.plugin.window, self.plugin.audio = Mock(), Mock()
        self.plugin.context = self.ctx
        self.ctx.pages = [Mock()]
        self.plugin.window.hide.return_value = False
        self.plugin.hide()
        self.assertFalse(self.plugin.hidden)
        self.assertFalse(self.status[-1]["window_hidden"])
        self.plugin.audio.set_muted.assert_not_called()

    def test_early_resume_keeps_player_and_waits_again(self):
        notices = []
        self.eng.video_notice.connect(notices.append)
        self.plugin.context = self.ctx
        self.plugin.course = self.course
        self.plugin.web = Mock()
        self.plugin.web.page.is_closed.return_value = False
        self.plugin.run = Mock()
        self.plugin.run.report_pause.side_effect = lambda reason: self.eng.resume()
        self.plugin.run.report_resume.side_effect = [Blocked("验证未完成"), None]
        self.eng.video_checkpoint(self.plugin, "需要验证")
        self.assertEqual(notices, ["需要验证", "验证未完成"])
        self.assertEqual(self.plugin.run.report_pause.call_count, 2)
        self.assertFalse(self.eng.paused)
        self.ctx.cookies.return_value = []
        with self.assertRaises(Blocked):
            self.plugin.release()

    def test_change_account_on_resume_aborts_whole_run(self):
        with patch("src.video.plugin.ChaoxingBrowser") as web:
            page = web.return_value
            page.page.is_closed.return_value = False
            page.chapters.return_value = [Chapter("1", "绪论"), Chapter("2", "命题")]
            page.items.return_value = [Item("v1", "第一节", passed=False)]
            page.passed.return_value = False
            def change_user():
                self.ctx.cookies.return_value = [dict(name="UID", value="26")]
                self.plugin.release()
            page.poll.side_effect = change_user
            self.eng._perform_video(lambda: self.plugin.start(self.course))
            self.assertEqual(page.items.call_count, 1)
            self.assertEqual(self.lists[-1], [])
            self.assertNotIn("scope", self.status[-1])
            self.assertIn("账号", self.status[-1]["message"])
            self.assertIsNone(self.plugin.context)

    def test_selected_retry_uses_front_window_and_waits_through_quiz(self):
        store = VideoStore(self.eng._db)
        store.save(self.scope, dict(cursor=["2", "V2"], chapter="命题", title="下一段", position=5,
                                   done=0, total=2, complete_scan=False, finished=False,
                                   records={"1": {"V1": dict(deferred="视频出现弹题", kind="manual")}},
                                   pending=[dict(section_id="1", item_id="V1", kind="manual",
                                                 chapter="绪论", title="概述", reason="视频出现弹题")]))
        self.plugin.hold = Mock(side_effect=lambda _: self.eng.resume())
        with patch("src.video.plugin.ChaoxingBrowser") as web, patch("src.video.runner.VideoRun._delay"):
            page = web.return_value
            page.page.is_closed.return_value = False
            page.chapters.return_value = [Chapter("1", "绪论"), Chapter("2", "命题")]
            page.items.return_value = [Item("V1", "概述", passed=False)]
            page.passed.side_effect = [False, True]
            page.poll.side_effect = [VideoQuiz("出现弹题"), dict(ended=True, position=12, duration=12)]
            page.resume_after_quiz.side_effect = [VideoQuiz("未处理"), None]
            with patch.object(self.eng, "_launch", side_effect=lambda job, **kw: self.eng._perform_video(job)):
                self.eng.video_retry(self.course, [("1", "V1")], muted=False)
            self.plugin._open.assert_called_once_with(visible=True, hidden=False, muted=False)
            self.assertEqual(self.plugin.hold.call_count, 2)
            self.assertEqual(page.resume_after_quiz.call_count, 2)
            page.resume.assert_not_called()
            page.play.assert_called_once()
            self.assertEqual(self.status[-1]["pending"], [])
            self.assertEqual(self.status[-1]["position"], 5)
            self.assertEqual(store.load(self.scope)["cursor"], ["2", "V2"])

    def test_expired_login_clears_only_executable_snapshot(self):
        self.eng._prepared = [(COURSE, {"title": "旧的作业"})]
        self.eng.course_finder.find_courses.side_effect = [RuntimeError("登录已失效"), [COURSE]]
        self.plugin.sync()
        self.assertFalse(self.eng.prepared_count)
        self.eng.auth.login_interactive.assert_called_once()

    def test_fallback_uses_fresh_browser_and_preserves_original_choice(self):
        pw = Mock()
        pw.chromium.launch.side_effect = [Error("temporary profile unavailable"), "替代窗口"]
        self.assertEqual(launch_window(pw), "替代窗口")
        self.assertEqual([x.kwargs["channel"] for x in pw.chromium.launch.call_args_list], [None, "msedge"])


if __name__ == "__main__":
    unittest.main()
