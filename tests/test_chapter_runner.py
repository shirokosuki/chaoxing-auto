"""按旧版本的数字模拟断点、弹题清单和两种视频的播放计数。"""
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_video_runner import Store, END, StopRun, INTRO, LOGIC, video
from src.video.models import Blocked, Item, QuizUncertain, VideoQuiz
from src.video.batch import pending_without_duplicates, prepare_batch
from src.video.runner import VideoRun, Timing
from src.video.chapter_store import ChapterStore, PopupHistory, digest
from src.video.chapters import ChapterTasks
from src.video.storage import VideoStore
from test_chapter_actions import Form, form_data, QUIZ, OPTIONS, REVIEW, TOPIC
from src.db.db import Database


BBS = Item("stable", "讨论主题", "discussion", resource="discussion-id",
           bbs=True, bbs_optional=True, bbs_aliases=("ordinal", "route"))


class MixedTests(unittest.TestCase):
    def setUp(self):
        self.web = Mock()
        self.store = Store()
        self.sections = {INTRO: [], LOGIC: []}
        self.web.chapters.side_effect = lambda: list(self.sections)
        self.web.items.side_effect = self.sections.__getitem__
        self.web.poll.return_value = END
        self.scope = digest("course")
        self.interrupt = Mock(side_effect=AssertionError("unexpected pause"))

    def run_course(self, **kw):
        return VideoRun(self.web, self.scope, self.store, lambda snap: None,
                        lambda: None, self.interrupt, timing=Timing(checks=(0,)), **kw)

    def test_mixed_ordinary_and_tasks(self):
        self.sections[INTRO] = [Item("X","相同","ordinary",resource="same"), video("A")]
        self.sections[LOGIC] = [Item("Y","相同","ordinary",resource="same"), video("A"),
                                Item("Z","相同","ordinary",resource="different"),
                                Item("W","相同","ordinary")]
        self.web.passed.side_effect = [False, True, False, True]
        run = self.run_course()
        run.run()
        self.assertEqual(self.web.play.call_count, 5)
        self.assertEqual((run.snapshot["ordinary_done"], run.snapshot["ordinary_total"]), (3,3))
        self.assertEqual((run.snapshot["done"], run.snapshot["total"]), (2,2))
        self.web.passed.side_effect = [True, True]
        self.run_course().run()
        self.assertEqual(self.web.play.call_count, 5)

    def test_ordinary_restart_and_selective_retry(self):
        self.sections[INTRO] = [Item("A","片段","ordinary")]
        self.web.poll.side_effect = [StopRun(), VideoQuiz("弹题"), END]
        with self.assertRaises(StopRun):
            self.run_course().run()
        self.assertEqual(self.store.load(self.scope)["ordinary_done"], 0)
        run = self.run_course()
        run.run()
        self.assertTrue(run.snapshot["pending"][0]["ordinary"])
        self.run_course().retry([(INTRO.key, "A")])
        run = self.run_course()
        run.run()
        self.assertEqual(run.snapshot["ordinary_done"], 1)
        self.assertEqual(run.snapshot["total"], 0)
        self.assertIn("普通视频", run.snapshot["status"])
        self.assertFalse(self.web.passed.called)

    def test_v123_recovery_and_missing_entry(self):
        reason = "视频出现弹题，请本人处理。"
        records = {str(i):dict(kind="manual",deferred=reason,retry=True) for i in range(9)}
        pending = [dict(section_id=INTRO.key, item_id=k, chapter=INTRO.title, title=k,
                        reason=reason,kind="manual") for k in records]
        pending += [dict(section_id=INTRO.key,item_id="old"+str(i),title="其他任务",kind="other")
                    for i in range(46)]
        pending.append(dict(section_id=INTRO.key, item_id="lost", title="待核实",kind="unknown"))
        self.store.save(self.scope, dict(records={INTRO.key:records}, cursor=[INTRO.key, "3"],
                                         pending=pending, total=75,done=66))
        self.sections[INTRO] = [video(str(i),6 <= i) for i in range(75) if i!=8]
        self.web.passed.return_value = False
        self.web.poll.side_effect = QuizUncertain("弹题提交结果不明")
        before = self.store.load(self.scope)
        self.run_course().run()
        self.assertFalse(self.web.play.called)
        self.store.save(self.scope, before)
        run = self.run_course(popup_enabled=True)
        run.run()
        self.assertEqual(run.snapshot["done"], 68)
        self.assertEqual(self.web.play.call_count, 6)
        self.assertEqual(self.web.play.call_args_list[0].args[1].key, "3")
        self.assertTrue(run.records[INTRO.key]["3"]["retry"])
        self.assertEqual(len(run.snapshot["pending"]), 8)
        missing = next(r for r in run.snapshot["pending"] if r["item_id"]=="8")
        self.assertEqual(missing["kind"], "unknown")
        self.assertIn(reason, missing["reason"])
        self.run_course(popup_enabled=True).run()
        self.assertEqual(self.web.play.call_count, 6)

    def test_selective_never_submits_quiz_or_changes_cursor(self):
        self.sections[INTRO] = [QUIZ, TOPIC, video("v")]
        self.web.passed.side_effect = [False,True]
        self.store.save(self.scope, dict(cursor=[LOGIC.key, "B"], pending=[
            dict(section_id=INTRO.key,item_id="v",kind="manual",title="片段")]))
        tasks = Mock(rows=[])
        self.run_course(tasks=tasks, popup_enabled=True).retry([(INTRO.key, "v")])
        tasks.process.assert_not_called()
        self.assertEqual(self.store.load(self.scope)["cursor"], [LOGIC.key, "B"])

    def test_selected_batch_popup_replay_preserves_receipt_and_rechecks_pass(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        store = ChapterStore(db, self.scope)
        history = PopupHistory(store)
        stamp = ((INTRO.key, "v"), "existing-question")
        history.add(stamp)
        self.sections[INTRO] = [video("v"), QUIZ]
        self.store.save(self.scope, dict(done=0, total=1, cursor=[LOGIC.key, "B"], pending=[
            dict(section_id=INTRO.key, item_id="v", kind="unknown", counted=True)]))
        self.web.passed.side_effect = [False, True]
        self.web.poll.side_effect = [QuizUncertain("该弹题已有发送记录"), END]
        tasks = ChapterTasks(self.web, store, OPTIONS, Mock(), lambda: None)
        run = self.run_course(tasks=tasks, popup_enabled=True)

        def handle(reason):
            run.report_pause(reason)
            self.assertIn(stamp, history)
            self.assertTrue(run.snapshot["paused"])
            run.report_resume()

        self.interrupt.side_effect = handle
        req = dict(action="replay", section_id=INTRO.key, item_id="v")
        run.batch(prepare_batch([req], run.issues, store, OPTIONS))
        self.interrupt.assert_called_once()
        self.web.play.assert_called_once()
        self.web.resume_after_quiz.assert_called_once()
        self.assertEqual(self.web.passed.call_count, 2)
        self.assertEqual(run.snapshot["pending"], [])
        self.assertEqual(run.snapshot["done"], 1)
        self.assertIn(stamp, PopupHistory(store))
        self.assertEqual(self.store.load(self.scope)["cursor"], [LOGIC.key, "B"])

    def _old_bbs(self):
        pending = [dict(section_id=INTRO.key, item_id=alias, title="待核实任务 6",
                        kind="unknown", counted=False) for alias in BBS.bbs_aliases]
        pending[1]["task_type"] = "unknown"
        self.sections[INTRO] = [BBS]
        self.store.save(self.scope, dict(pending=pending, records={INTRO.key: {"v": {"position": 5}}},
                                         cursor=[INTRO.key, "v"], total=8, done=6, position=5))
        return self.store.load(self.scope)

    def test_bbs_old_pair_found_during_scan_only_discovers(self):
        legacy = self._old_bbs()["pending"]
        db = Database(":memory:")
        self.addCleanup(db.close)
        store = ChapterStore(db, self.scope)
        store.save_options(OPTIONS)
        factory = Mock(side_effect=AssertionError("旧记录不能授权发帖"))
        ai = Mock()
        tasks = ChapterTasks(self.web, store, OPTIONS, ai, lambda: None, factory=factory)
        tasks.process = Mock(wraps=tasks.process)
        run = self.run_course(tasks=tasks)
        run.run()
        tasks.process.assert_called_once_with(INTRO, BBS, action="discover", recovered=True)
        factory.assert_not_called()
        self.assertFalse(ai.mock_calls)
        self.assertEqual(run.snapshot["pending"], [])
        row, = run.snapshot["tasks"]
        self.assertEqual((row["type"], row["item_id"]), ("discussion", BBS.key))
        self.assertFalse(store.receipt("discussion", BBS.resource))
        restored = store.summaries()
        self.assertEqual(pending_without_duplicates(legacy, restored), [])
        for other in [legacy[:1], [legacy[0], dict(legacy[1], counted=True)],
                      [legacy[0], dict(legacy[1], section_id="other")]]:
            self.assertEqual(pending_without_duplicates(other, restored), other)

    def test_bbs_batch_retry_one_or_both_old_rows_only_discovers_once(self):
        for selected in [BBS.bbs_aliases, BBS.bbs_aliases[:1]]:
            with self.subTest(selected=selected):
                before = self._old_bbs()
                self.sections[INTRO] += [video("v"), QUIZ]
                self.web.items.reset_mock()
                tasks = Mock(rows=[])
                run = self.run_course(tasks=tasks)
                requests = [dict(action="replay", section_id=INTRO.key, item_id=a) for a in selected]
                run.batch(prepare_batch(requests, run.issues, tasks.store, OPTIONS))
                tasks.process.assert_called_once_with(INTRO, BBS, action="discover", recovered=True)
                self.web.items.assert_called_once_with(INTRO)
                self.web.play.assert_not_called()
                saved = self.store.load(self.scope)
                self.assertEqual(saved["pending"], [])
                for k in ("cursor", "records", "total", "done", "position"):
                    self.assertEqual(before[k], saved[k])
                self.assertIn("章节讨论 1", run.snapshot["message"])
                self.assertNotIn("已核对视频", run.snapshot["message"])

    def test_bbs_retry_does_not_match_an_unselected_or_ambiguous_pair(self):
        for case in ("one", "counted", "manual", "ordinary", "record", "other_section",
                     "duplicate", "alias_collision", "unselected", "topic_collision", "shared_resource"):
            with self.subTest(case=case):
                saved = self._old_bbs()
                select = BBS.bbs_aliases[0]
                rows = saved["pending"]
                if case == "one":
                    rows.pop()
                elif case == "counted":
                    rows[1]["counted"] = True
                elif case == "manual":
                    rows[1]["kind"] = "manual"
                elif case == "ordinary":
                    rows[1]["ordinary"] = True
                elif case == "record":
                    saved["records"][INTRO.key]["route"] = {"position": 10}
                elif case == "other_section":
                    rows[1]["section_id"] = LOGIC.key
                elif case == "duplicate":
                    self.sections[INTRO].append(TOPIC)
                elif case == "alias_collision":
                    self.sections[INTRO].append(replace(QUIZ, legacy_key=select))
                elif case == "unselected":
                    select = "missing"
                    rows.append(dict(section_id=INTRO.key, item_id=select, kind="unknown"))
                elif case == "topic_collision":
                    self.sections[INTRO].append(video(select))
                self.store.save(self.scope, saved)
                tasks = Mock(rows=[])
                if case == "shared_resource":
                    tasks.rows.append(dict(key=digest("discussion", BBS.resource),
                                           section_id=LOGIC.key, item_id="another"))
                self.run_course(tasks=tasks).retry([(INTRO.key, select)])
                self.web.play.assert_not_called()
                tasks.process.assert_not_called()
                self.assertEqual(len(self.store.load(self.scope)["pending"]), len(rows))

    def test_isolated_manual_confirmation_through_runner(self):
        db = Database(":memory:")
        self.addCleanup(db.close)
        self.store = VideoStore(db)
        self.store.save(self.scope,dict(cursor=[LOGIC.key, "C"],title="原位置"))
        store = ChapterStore(db, self.scope)
        store.save_options(REVIEW)
        self.sections[INTRO] = [QUIZ, TOPIC, video("v")]
        form = Form(form_data(remaining=None))
        ai = Mock()
        ai.answer.return_value = "A"
        tasks = ChapterTasks(self.web,store,REVIEW,ai,lambda:None,lambda *_:form)
        tasks.process(INTRO,QUIZ)
        row = store.detail(tasks.rows[0]["key"])
        run = self.run_course(tasks=tasks)
        run.task_action(row["key"], action="confirm", revision=row["revision"], answers={"0":"B"})
        self.assertEqual(run.snapshot["tasks"][0]["state"],"submitted")
        self.assertFalse(self.web.play.called)
        self.assertEqual(self.store.load(self.scope)["cursor"],[LOGIC.key,"C"])
        self.assertEqual(self.store.load(self.scope)["title"],"原位置")
        self.assertEqual(form.count, 1)
        ai.discussion.assert_not_called()

    def test_pause_before_and_after_reserving_a_send(self):
        for after in (False,True):
            db = Database(":memory:")
            self.addCleanup(db.close)
            self.store = VideoStore(db)
            store = ChapterStore(db, self.scope)
            store.save_options(OPTIONS)
            form = Form(form_data())
            ai = Mock()
            ai.answer.return_value = "A"
            guard = Mock()
            if after:
                form.result = Blocked("请核实")
            else:
                guard.side_effect = [Blocked("请核实")] + [None]*8
            tasks = ChapterTasks(self.web, store, OPTIONS, ai, guard, lambda *_: form)
            self.sections[INTRO] = [QUIZ]
            self.interrupt = Mock()
            run = self.run_course(tasks=tasks)
            run.run()
            self.interrupt.assert_called_once()
            self.assertEqual(form.count,1)
            self.assertEqual(tasks.rows[0]["state"],"unknown" if after else "submitted")

    def test_eight_simulated_hours_without_leaking_state(self):
        now = [0]
        def poll():
            return dict(position=now[0],duration=28800,ended=now[0]>=28800)
        self.web.poll.side_effect = poll
        self.sections[INTRO] = [Item("A","普通","ordinary",resource="slice")]
        self.sections[LOGIC] = [Item("B","普通","ordinary",resource="slice")]
        run = VideoRun(self.web,self.scope,self.store,lambda snap:None,lambda:None,
                       self.interrupt,clock=lambda:now[0],wait=lambda t:now.__setitem__(0,now[0]+t),
                       timing=Timing(poll=2,save=15))
        run.run()
        self.assertEqual(now[0], 28800)
        self.assertEqual(self.web.play.call_count,1)
        self.assertEqual(run.snapshot["ordinary_done"],1)


if __name__ == "__main__":
    unittest.main()
