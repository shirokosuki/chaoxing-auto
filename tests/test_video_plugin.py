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
from src.video.models import AccountChanged, Blocked, Chapter, Item, VideoQuiz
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
            page.resume.side_effect = [VideoQuiz("未处理"), None]
            with patch.object(self.eng, "_launch", side_effect=lambda job, **kw: self.eng._perform_video(job)):
                self.eng.video_retry(self.course, [("1", "V1")], muted=False)
            self.plugin._open.assert_called_once_with(visible=True, hidden=False, muted=False)
            self.assertEqual(self.plugin.hold.call_count, 2)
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
