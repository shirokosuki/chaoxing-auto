# -*- coding: utf-8 -*-
"""离线验证任务范围、线程和协作停止。只用模拟服务和内存数据库。"""
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QCoreApplication
from playwright.sync_api import Error, TimeoutError as PlaywrightTimeoutError

from src.core.auth import AuthManager
from src.core.course import CourseFinder
from src.core.engine import AutomationEngine
from src.core.fetcher import Question
from src.core.state import EngineState
from src.core.submitter import Submitter
from src.db.db import Database
from src.llm.base import LLMConfig
from src.utils.throttle import Throttle


class LoginStateTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "auth.json"
        self.manager = AuthManager(self.path)
        self.previous = '{"cookies": [{"name":"old","expires":-1}]}'
        self.path.write_text(self.previous, encoding="utf-8")

    def test_expiry(self):
        self.assertTrue(self.manager._is_valid())
        for expires, valid in [(0, False), (time.time() - 60, False),
                               ("bad", False), (time.time() + 60, True)]:
            self.path.write_text(json.dumps({"cookies": [{"expires": expires}]}), encoding="utf-8")
            self.assertEqual(self.manager._is_valid(), valid)

    @patch("playwright.sync_api.sync_playwright")
    def test_login_preserves_previous_file_until_success(self, playwright):
        browser = playwright.return_value.__enter__.return_value.chromium.launch.return_value
        context = browser.new_context.return_value
        page = context.new_page.return_value
        page.url = "https://i.mooc.chaoxing.com/"
        page.wait_for_url.side_effect = Error("closed")
        self.assertFalse(self.manager.login_interactive())
        context.storage_state.assert_not_called()
        page.wait_for_url.side_effect = None
        context.storage_state.return_value = {"cookies": []}
        self.assertFalse(self.manager.login_interactive())
        state = {"cookies": [{"name": "new", "expires": -1}]}
        context.storage_state.return_value = state
        self.manager.cancelled = lambda: True
        self.assertFalse(self.manager.login_interactive())
        self.assertEqual(self.path.read_text(encoding="utf-8"), self.previous)
        self.manager.cancelled = None
        self.assertTrue(self.manager.login_interactive())
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), state)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_course_login_redirect(self):
        context = Mock()
        page = context.new_page.return_value
        page.url = "https://passport2.chaoxing.com/login?refer=https://i.mooc.chaoxing.com"
        for failure in [None, PlaywrightTimeoutError("timeout")]:
            page.goto.side_effect = failure
            with self.assertRaisesRegex(RuntimeError, "重新登录"):
                CourseFinder().find_courses(context)
        page.query_selector_all.assert_not_called()
        self.assertEqual(page.close.call_count, 2)


class EngineControlsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.store = Mock()
        self.store.selected_courses.return_value = ["Math", "Art"]
        self.store.selected_assignment_keys.return_value = []
        self.store.selected_assignments.return_value = ["Test"]
        self.engine = eng = AutomationEngine(
            store=self.store, auth=Mock(), course_finder=Mock(), task_finder=Mock(),
            plugin_manager=Mock(), fetcher=Mock(), submitter=Mock(), reviewer=Mock(),
            throttle=Throttle(enabled=False), stealth=Mock(),
        )
        eng._db = Database(":memory:")
        eng._launch_browser = Mock(return_value=(None, None, Mock()))
        eng.auth._is_valid.return_value = True
        eng.course_finder.find_courses.return_value = [{"name": "Math"}, {"name": "Art"}]
        eng.task_finder.find_tasks.return_value = [
            {"title": "Test", "work_id": "1", "answer_url": "about:blank"},
            {"title": "Test", "work_id": "2", "answer_url": "about:blank"},
            {"title": "Other", "answer_url": "about:blank"},
        ]
        eng.fetcher.parse.return_value = [Question("1", "单选题", "0", "1+1=?", ["2", "3"])]
        eng._reviewer.answer_and_cache.return_value = [SimpleNamespace(answer="A")]
        eng.submitter.fill.return_value = 1
        self.errors = []
        self.states = []
        self.progress = []
        self.finished = []
        eng.error.connect(self.errors.append)
        eng.state_changed.connect(lambda name, ctx: self.states.append(name))
        eng.progress.connect(lambda n, total: self.progress.append((n, total)))
        eng.job_finished.connect(lambda: self.finished.append(eng.state))

    def tearDown(self):
        self.engine.shutdown()
        self.app.processEvents()
        self.engine._db.close()

    def wait_done(self):
        deadline = time.monotonic() + 5
        while self.engine.running and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.002)
        self.app.processEvents()
        self.assertFalse(self.engine.running, "worker did not finish")
        self.assertIsNone(self.engine._job_thread)

    def prepare(self):
        self.assertTrue(self.engine.prepare())
        self.wait_done()
        self.assertIs(self.engine.state, EngineState.READY)

    def test_select_after_fetch_and_verify_scope(self):
        eng = self.engine
        self.prepare()
        self.assertEqual(eng.prepared_count, 6)
        self.assertEqual(eng.preview(), [])  # 仅有旧版标题时不执行
        eng._launch_browser.reset_mock()
        eng.start()
        self.wait_done()
        eng._launch_browser.assert_not_called()
        self.assertTrue(self.errors)
        self.store.selected_assignment_keys.return_value = [("Art", "2"), ("Math", "Other")]
        snapshot = eng.preview()
        self.assertEqual(len(snapshot), 2)
        self.store.selected_courses.return_value = ["Art"]
        eng.start(expected=snapshot)
        self.wait_done()
        eng._launch_browser.assert_not_called()
        self.assertIn("重新确认", self.errors[-1])
        snapshot = eng.preview()
        self.assertEqual(len(snapshot), 1)
        self.assertEqual(snapshot[0][1]["work_id"], "2")
        self.assertEqual(snapshot[0][1]["course_name"], "Art")
        eng.start(expected=snapshot)
        self.wait_done()
        self.assertEqual(self.progress, [(0, 1), (1, 1)])
        eng.submitter.save.assert_called_once()
        eng.submitter.submit.assert_not_called()
        self.assertEqual(eng.plugins.trigger.call_args.args[0], "post_fetch")
        self.assertIs(eng.state, EngineState.FINISHED)
        self.assertEqual(eng.plugins.start_all.call_count, 4)
        self.assertEqual(eng.plugins.stop_all.call_count, 4)

    def test_dedup_and_ambiguous_fallback(self):
        self.store.selected_courses.return_value = ["Math"]
        tasks = self.engine.task_finder.find_tasks.return_value
        tasks.extend([tasks[0].copy(), tasks[2].copy()])
        self.prepare()
        self.assertEqual([a["work_id"] for _, a in self.engine.prepared], ["1", "2"])

    def test_old_selection_does_not_open_readonly_work(self):
        self.store.selected_courses.return_value = ["Math"]
        self.store.selected_assignment_keys.return_value = [("Math", "Other")]
        self.engine.task_finder.find_tasks.return_value[-1]["status"] = "待批阅"
        self.prepare()
        self.assertEqual(self.engine.preview(), [])
        self.engine.run(assignment_title="Other")
        self.assertIn("只读", self.errors[-1])
        self.engine._reviewer.answer_and_cache.assert_not_called()
        self.engine.submitter.fill.assert_not_called()

    def test_draft_fallback_and_unconfirmed_autosave(self):
        eng = self.engine
        self.store.selected_assignment_keys.return_value = [("Math", "1")]
        self.prepare()
        eng.submitter = Submitter(strict=True)
        results = []
        eng.state_changed.connect(lambda s, c: results.append(c) if s == "finished" else None)
        with patch("src.core.engine.DraftGuard") as guard, \
                patch.object(eng.submitter, "fill", return_value=1) as fill, \
                patch.object(eng.submitter, "submit") as submit, \
                patch.object(eng.submitter, "save") as save:
            guard.return_value.detect.return_value = "local"
            eng.start()
            self.wait_done()
            self.assertEqual(results[-1]["local"], 1)
            eng._reviewer.answer_and_cache.assert_called_once()
            fill.assert_not_called()
            guard.return_value.arm.assert_not_called()
            guard.return_value.finish.assert_not_called()
            guard.return_value.detect.side_effect = ["manual", "readonly"]
            eng.start()
            self.wait_done()
            self.assertEqual(results[-1]["local"], 1)
            fill.assert_not_called()
            guard.return_value.detect.side_effect = None
            guard.return_value.detect.return_value = "auto"
            guard.return_value.finish.return_value = "unconfirmed"
            eng.start()
            self.wait_done()
            self.assertEqual(results[-1]["uncertain"], 1)
            fill.assert_called_once()
            guard.return_value.arm.assert_called_once()
            guard.return_value.finish.assert_called_once()
            submit.assert_not_called()
            save.assert_not_called()
            self.assertFalse(self.errors)

    def test_same_name_classes_refuse_ambiguous_work(self):
        eng = self.engine
        eng.course_finder.find_courses.return_value = [
            {"name": "Math", "clazzid": "10"},
            {"name": "Math", "clazzid": "10"},
            {"name": "Math", "clazzid": "20"},
        ]
        self.store.selected_assignment_keys.return_value = [("Math", "1")]
        eng.run(assignment_title="Other")
        self.assertIn("同名班级", self.errors[-1])
        eng.task_finder.find_tasks.assert_not_called()
        eng.prepare()
        self.wait_done()
        self.assertEqual(eng.task_finder.find_tasks.call_count, 2)
        self.assertIn("无法唯一确定", self.errors[-1])
        self.assertEqual(eng.preview(), [])
        eng.submitter.fill.assert_not_called()
        # 相同课程名下，依然能准确匹配仅出现一次的 ID。
        eng.task_finder.find_tasks.side_effect = [
            [{"title": "Test", "work_id": "1"}, {"title": "Test", "work_id": "2"}],
            [{"title": "Test", "work_id": "1"}, {"title": "Test", "work_id": "3"}],
        ]
        self.prepare()
        self.assertEqual(eng.preview(), [])
        self.store.selected_assignment_keys.return_value = [("Math", "3")]
        self.assertEqual(eng.preview()[0][0]["clazzid"], "20")

    def test_no_course_and_expired_scheduled_login_clear_previous_queue(self):
        eng = self.engine
        self.prepare()
        self.store.selected_courses.return_value = []
        eng.task_finder.find_tasks.reset_mock()
        eng.prepare()
        self.assertEqual(eng.prepared_count, 0)
        self.wait_done()
        eng.task_finder.find_tasks.assert_not_called()
        self.assertIs(eng.state, EngineState.IDLE)
        eng._launch_browser.reset_mock()
        eng.auth._is_valid.return_value = False
        eng.prepare(interactive=False)
        self.wait_done()
        eng.auth.login_interactive.assert_not_called()
        eng._launch_browser.assert_not_called()
        self.assertEqual(self.errors, [])
        eng.auth.login_interactive.return_value = False
        eng.prepare()
        self.wait_done()
        self.assertIs(eng.state, EngineState.ERROR)
        self.assertIn("登录", self.errors[-1])

    def test_force_login_ignores_previous_state(self):
        eng = self.engine
        eng.auth.login_interactive.return_value = False
        eng.prepare(force_login=True)
        self.wait_done()
        eng.auth.login_interactive.assert_called_once_with(headless=False)
        eng._launch_browser.assert_not_called()
        self.assertIs(eng.state, EngineState.ERROR)
        eng.auth.login_interactive.return_value = True
        eng.prepare(force_login=True)
        self.wait_done()
        self.assertIs(eng.state, EngineState.READY)
        self.assertEqual(eng.auth.login_interactive.call_count, 2)

    def test_failed_refresh_does_not_publish_partial_queue(self):
        eng = self.engine
        self.prepare()
        eng.task_finder.find_tasks.side_effect = [
            eng.task_finder.find_tasks.return_value, RuntimeError("offline")]
        eng.prepare()
        self.wait_done()
        self.assertEqual(eng.prepared_count, 0)
        self.assertEqual(self.errors, ["offline"])
        eng._launch_browser.return_value[2].close.assert_called()

    def test_pause_resume_stop_and_thread_lifetime(self):
        eng = self.engine
        self.prepare()
        self.store.selected_assignment_keys.return_value = [("Math", "1")]
        # 用事件精确控制一次模拟模型请求的返回时机。
        entered, release = threading.Event(), threading.Event()
        worker_ids = []

        def answer(questions):
            worker_ids.append(threading.get_ident())
            entered.set()
            if not release.wait(3):
                raise RuntimeError("test timed out")
            return [SimpleNamespace(answer="A")]

        eng._reviewer.answer_and_cache.side_effect = answer
        for should_stop in [False, True]:
            entered.clear()
            release.clear()
            self.states.clear()
            self.assertTrue(eng.start())
            try:
                self.assertTrue(entered.wait(3))
                self.assertNotEqual(worker_ids[-1], threading.get_ident())
                eng.pause()
                self.assertTrue(eng.paused)
                self.assertTrue(eng.running)
                self.assertFalse(eng.prepare())
                release.set()
                self.assertFalse(eng._job_thread.wait(30))
                if should_stop:
                    eng.stop()
                    self.assertEqual(eng.state, EngineState.STOPPING)
                    self.assertFalse(eng.start())
                else:
                    eng.resume()
            finally:
                release.set()
            self.wait_done()
            if should_stop:
                self.assertNotIn("finished", self.states)
            self.assertFalse(eng.paused)
        self.assertEqual(self.finished, [EngineState.READY, EngineState.FINISHED,
                                         EngineState.STOPPED])
        eng.submitter.fill.assert_called_once()
        eng.submitter.save.assert_called_once()
        self.assertEqual(self.errors, [])

    def test_stop_during_fill_skips_save(self):
        eng = self.engine
        self.prepare()
        self.store.selected_assignment_keys.return_value = [("Art", "1")]

        def fill(*args):
            eng.stop()
            return 1

        eng.submitter.fill.side_effect = fill
        eng.start()
        self.wait_done()
        self.assertIs(eng.state, EngineState.STOPPED)
        eng.submitter.save.assert_not_called()
        eng.submitter.submit.assert_not_called()

    def test_ambiguous_questions_and_missing_answers_never_write(self):
        eng = self.engine
        self.prepare()
        self.store.selected_assignment_keys.return_value = [("Art", "1")]
        for ids in [[""], ["q", "q"]]:
            eng.fetcher.parse.return_value = [Question(qid) for qid in ids]
            eng.start()
            self.wait_done()
            self.assertIn("题号", self.errors[-1])
        eng._reviewer.answer_and_cache.assert_not_called()
        eng.fetcher.parse.return_value = [Question("1"), Question("2")]
        for pair in [("A", ""), ("", "")]:
            eng._reviewer.answer_and_cache.side_effect = [
                [SimpleNamespace(answer=text)] for text in pair]
            eng.start()
            self.wait_done()
        self.assertIn("答案为空", self.errors[-1])
        eng.submitter.fill.assert_not_called()
        eng.submitter.save.assert_not_called()
        eng.submitter.submit.assert_not_called()

    def test_model_reloaded_each_run(self):
        eng = self.engine
        self.prepare()
        self.store.selected_assignment_keys.return_value = [("Art", "2")]
        eng._reviewer = None
        with patch("src.config.manager.load_llm_config") as config, \
                patch("src.llm.factory.create_provider") as factory:
            config.side_effect = [LLMConfig(model="first"), LLMConfig(model="second")]
            factory.return_value.chat.return_value = "A"
            for _ in range(2):
                eng.start()
                self.wait_done()
        self.assertEqual([c.args[0].model for c in factory.call_args_list], ["first", "second"])
        self.assertEqual(self.errors, [])

    def test_script_explicit_unique_title_and_no_store(self):
        eng = self.engine
        self.store.selected_courses.return_value = ["Math"]
        eng.run(assignment_title="Test")
        self.assertIs(eng.state, EngineState.ERROR)
        eng.submitter.save.assert_not_called()
        eng.run(assignment_title="Other")
        eng.submitter.save.assert_called_once()
        eng._store = None
        eng.submitter.save.reset_mock()
        eng.run()
        self.assertIs(eng.state, EngineState.FINISHED)
        self.assertEqual(eng.submitter.save.call_count, 6)


if __name__ == "__main__":
    unittest.main(verbosity=2)
