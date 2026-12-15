"""离线验收连播队列。网页只按脚本返回任务标记，时间由测试推进。"""
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock, call

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.video.models import Blocked, Chapter, Item, NeedsUser, QuizUncertain, VideoQuiz
from src.video.runner import Timing, VideoRun


INTRO = Chapter("intro", "2.1 绪论")
LOGIC = Chapter("logic", "3.1 命题逻辑")
END = dict(position=10, duration=10, ended=True, paused=True)


def video(key, passed=False):
    return Item(key, f"视频 {key}", passed=passed)


class StopRun(Exception):
    """模拟工作线程在检查点收到停止指令。"""


class Store:
    def __init__(self):
        self.saved = {}

    def load(self, scope):
        return deepcopy(self.saved.get(scope, {}))

    def save(self, scope, state):
        self.saved[scope] = deepcopy(state)


class VideoRunTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.store = Store()
        self.updates = []
        self.interrupt = Mock(side_effect=AssertionError("意外的全课中断"))
        self.sections = {INTRO: [video("A")]}

    def wait(self, seconds):
        self.now += seconds
        if self.now > 1000:
            self.fail("连播调度长时间无结果")

    def create_run(self, *, timing=Timing(), checkpoint=lambda: None):
        self.web = Mock(spec=["chapters", "items", "passed", "play", "poll", "pause", "resume",
                              "resume_after_quiz"])
        self.web.chapters.return_value = list(self.sections)
        self.web.items.side_effect = self.sections.__getitem__
        self.web.poll.return_value = END
        self.web.passed.return_value = False
        self.updates.clear()
        return VideoRun(self.web, "demo", self.store, self.updates.append, checkpoint,
                        self.interrupt, timing=timing, clock=lambda: self.now, wait=self.wait)

    def played(self):
        return [(c.key, v.key) for c, v in (entry.args for entry in self.web.play.call_args_list)]

    def save_legacy(self, *names):
        rows = [dict(section_id="intro", item_id=name, kind="manual" if name else "unknown",
                     chapter=INTRO.title, title=name, reason="等待处理") for name in names]
        state = dict(cursor=["logic", "C"], chapter=LOGIC.title, title="视频 C",
                     position=5, duration=60, finished=False, complete_scan=False,
                     records={"intro": {k: dict(deferred="等待处理", kind="manual") for k in names if k}},
                     pending=rows, done=5, total=8)
        self.store.save("demo", state)
        return state

    def test_retry_selected_once_and_restore_normal_checkpoint(self):
        state = self.save_legacy("A", "B", "D")
        state["records"]["intro"]["B"].update(ended=True, retry=True)
        self.store.save("demo", state)
        self.sections = {INTRO: [video(k) for k in "ABDX"], LOGIC: [video("C")]}
        run = self.create_run()
        self.web.passed.side_effect = [False, True, False, False, False, False]
        run.retry([("intro", "B"), ("intro", "A"), ("intro", "B")])
        self.assertEqual(self.played(), [("intro", "A"), ("intro", "B")])
        self.web.items.assert_called_once_with(INTRO)
        saved = self.store.load("demo")
        self.assertEqual((saved["done"], saved["total"]), (6, 8))
        self.assertEqual([i["kind"] for i in saved["pending"]], ["failed", "manual"])
        self.assertEqual(saved["pending"][1], state["pending"][2])
        self.assertEqual(saved["cursor"], ["logic", "C"])
        self.assertEqual((run.snapshot["title"], run.snapshot["position"]), ("视频 C", 5))
        again = self.create_run()
        self.web.passed.side_effect = [False, True]
        again.retry([("intro", "B")])
        self.assertEqual(self.played(), [("intro", "B")])
        self.assertEqual(again.snapshot["done"], 7)

    def test_retry_stop_keeps_remaining_issues_and_original_resume_point(self):
        state = self.save_legacy("A", "B")
        self.sections[INTRO] = [video("A", True), video("B")]
        run = self.create_run(timing=Timing(save=0))
        self.web.poll.side_effect = [dict(position=35, duration=100), StopRun()]
        with self.assertRaises(StopRun):
            run.retry([("intro", "A"), ("intro", "B")])
        self.assertEqual(self.played(), [("intro", "B")])
        saved = self.store.load("demo")
        self.assertEqual(saved["done"], 6)
        self.assertEqual([row["item_id"] for row in saved["pending"]], ["B"])
        for key in ("cursor", "chapter", "title", "position", "duration", "finished"):
            self.assertEqual(saved[key], state[key])
        self.assertTrue(any(u["position"] == 35 for u in self.updates))
        run.publish("已停止", paused=False)
        self.assertEqual(self.updates[-1]["title"], "视频 C")

    def test_selected_quiz_waits_for_user_but_regular_run_defers_it(self):
        regular = self.create_run()
        self.web.poll.side_effect = VideoQuiz("视频弹题")
        regular.run()
        self.interrupt.assert_not_called()
        self.assertEqual(regular.snapshot["pending"][0]["kind"], "manual")
        selected = self.create_run()
        self.web.passed.side_effect = [False, True]
        self.web.poll.side_effect = [VideoQuiz("视频弹题"), END]
        def answer(reason):
            self.assertIn("弹题", reason)
            selected.report_pause(reason)
            self.assertTrue(self.updates[-1]["paused"])
            selected.report_resume()
        self.interrupt.side_effect = answer
        selected.retry([("intro", "A")])
        self.interrupt.assert_called_once()
        self.web.resume_after_quiz.assert_called_once()
        self.web.resume.assert_not_called()
        self.assertFalse(selected.snapshot["pending"])
        self.assertEqual(selected.snapshot["done"], 1)

    def test_selected_saved_popup_at_start_keeps_original_player(self):
        state = self.save_legacy("A")
        state["pending"][0].update(kind="unknown", counted=True)
        state["records"]["intro"]["A"].update(kind="unknown", popup_attempted=True)
        self.store.save("demo", state)
        run = self.create_run()
        run.popup_enabled = True
        self.web.passed.side_effect = [False, True]
        self.web.play.side_effect = QuizUncertain("已有发送记录")
        self.web.resume_after_quiz.side_effect = [QuizUncertain("仍有弹题"), None]

        def handle(reason):
            self.assertIn("不会重复提交", reason)
            run.report_pause(reason)
            self.assertTrue(run.snapshot["paused"])
            self.web.pause.assert_called_once()
            with self.assertRaisesRegex(Blocked, "弹题"):
                run.report_resume()
            self.assertTrue(run.snapshot["paused"])
            self.web.poll.assert_not_called()
            run.report_resume()

        self.interrupt.side_effect = handle
        run.retry([("intro", "A")])
        self.interrupt.assert_called_once()
        self.web.play.assert_called_once()
        self.web.poll.assert_called_once()
        self.web.resume.assert_not_called()
        self.assertEqual(self.web.resume_after_quiz.call_count, 2)
        saved = self.store.load("demo")
        self.assertEqual((saved["done"], saved["total"]), (6, 8))
        self.assertEqual(saved["cursor"], state["cursor"])
        self.assertFalse(saved["pending"])

    def test_selected_unresolved_popup_without_resume_never_spins(self):
        self.save_legacy("A")
        run = self.create_run()
        run.popup_enabled = True
        self.web.poll.side_effect = QuizUncertain("已发送，等待核实")
        self.interrupt.side_effect = None
        run.retry([("intro", "A")])
        self.interrupt.assert_called_once()
        self.web.poll.assert_called_once()
        self.web.resume_after_quiz.assert_not_called()
        self.assertEqual(run.snapshot["pending"][0]["kind"], "unknown")

    def test_selected_popup_first_seen_on_background_resume_waits_in_place(self):
        self.save_legacy("A")
        run = self.create_run()
        run.popup_enabled = True
        self.web.passed.side_effect = [False, True]
        self.web.poll.side_effect = [dict(position=4, paused=True, background=True), END]
        self.web.resume.side_effect = QuizUncertain("已发送")

        def restore(reason):
            run.report_pause(reason)
            with self.assertRaisesRegex(Blocked, "弹题"):
                run.report_resume()
            self.assertTrue(run.snapshot["paused"])
            run.report_resume()

        self.interrupt.side_effect = restore
        run.retry([("intro", "A")])
        self.web.play.assert_called_once()
        self.web.resume.assert_called_once()
        self.web.resume_after_quiz.assert_called_once()
        self.assertEqual(run.snapshot["pending"], [])

    def test_selected_stop_while_popup_open_keeps_retry_and_original_cursor(self):
        state = self.save_legacy("A")
        run = self.create_run()
        run.popup_enabled = True
        self.web.poll.side_effect = [dict(position=7), VideoQuiz("弹题选项无法识别")]

        def stop(reason):
            self.assertIn("弹题选项", reason)
            run.report_pause(reason)
            raise StopRun

        self.interrupt.side_effect = stop
        with self.assertRaises(StopRun):
            run.retry([("intro", "A")])
        self.interrupt.assert_called_once()
        saved = self.store.load("demo")
        self.assertEqual(saved["cursor"], state["cursor"])
        self.assertEqual(saved["pending"][0]["item_id"], "A")
        self.assertEqual(saved["records"]["intro"]["A"]["position"], 7)
        self.web.resume_after_quiz.assert_not_called()

    def test_retry_rejects_stale_and_nonvideo_targets(self):
        state = self.save_legacy("A", "Q")
        state["pending"][1]["kind"] = "other"
        self.store.save("demo", state)
        for bad in ([], [("other", "A")], [("intro", "Q")], [("intro", "A"), ("intro", "B")]):
            with self.assertRaises(NeedsUser):
                self.create_run().retry(bad)
            self.web.chapters.assert_not_called()
            self.web.play.assert_not_called()
        self.assertEqual(state, self.store.load("demo"))

    def test_retry_missing_target_never_plays_a_nearby_video(self):
        self.save_legacy("A")
        self.sections[INTRO] = [Item("B", "A", passed=False)]
        run = self.create_run()
        run.retry([("intro", "A")])
        self.web.play.assert_not_called()
        self.assertEqual(run.snapshot["pending"][0]["kind"], "unknown")
        self.assertEqual(run.snapshot["pending"][0]["item_id"], "A")

    def test_retry_whole_unresolved_section_only_discovers_videos(self):
        self.save_legacy("")
        self.sections[INTRO] = [video("A"), video("B", True), Item("Q", "测验", "other")]
        run = self.create_run()
        run.retry([("intro", "")])
        self.web.play.assert_not_called()
        self.assertEqual([row["kind"] for row in run.snapshot["pending"]], ["unknown", "other"])
        again = self.create_run()
        self.web.passed.side_effect = [False, True]
        again.retry([("intro", "A")])
        self.assertEqual(self.played(), [("intro", "A")])
        self.assertEqual([row["kind"] for row in again.snapshot["pending"]], ["other"])

    def test_five_videos_three_confirmed_and_other_tasks_listed_separately(self):
        self.sections = {
            INTRO: [video("A", True), video("B"), video("C"), Item("doc", "讲义", "other", True)],
            LOGIC: [video("D"), video("E"), Item("quiz", "测试习题", "other", False)],
        }
        run = self.create_run()
        # 每条视频第一次读取为播放前核对。随后 B 延迟确认，C 补播通过，E 补播仍未通过。
        marks = {"B": iter([False, None, False, True]),
                 "C": iter([False, False, False, False, True]),
                 "D": iter([False]), "E": iter([False] * 7)}
        b_checks = []

        def passed(chapter, item, refresh=False):
            if item.key == "B":
                b_checks.append((self.now, refresh))
            return next(marks[item.key])

        self.web.passed.side_effect = passed
        self.web.poll.side_effect = [END, END, END, NeedsUser("视频弹题"), END, END]
        run.run()
        self.assertEqual(self.played(), [("intro", "B"), ("intro", "C"), ("intro", "C"),
                                         ("logic", "D"), ("logic", "E"), ("logic", "E")])
        self.assertEqual(b_checks, [(0, False), (2, False), (6, False), (14, True)])
        final = self.updates[-1]
        self.assertEqual((final["done"], final["total"]), (3, 5))
        self.assertTrue(final["finished"] and final["complete_scan"])
        self.assertCountEqual([(i["kind"], i["title"]) for i in final["pending"]],
                              [("manual", "视频 D"), ("failed", "视频 E"), ("other", "测试习题")])
        self.assertFalse(any(u["complete_scan"] for u in self.updates[:-1]))
        self.interrupt.assert_not_called()

        # 重开时 D 已由用户完成。E 保持在清单中，补播次数不会因重启被重置。
        self.sections[INTRO] = [video(k, True) for k in "ABC"]
        self.sections[LOGIC] = [video("D", True), video("E")]
        self.create_run().run()
        self.web.play.assert_not_called()
        self.assertEqual(self.updates[-1]["done"], 4)
        self.assertEqual([r["kind"] for r in self.updates[-1]["pending"]], ["failed"])

    def test_stop_and_restart_recheck_current_video_then_wrap_to_previous_sections(self):
        self.sections = {INTRO: [video("A", True)],
                         LOGIC: [video("B", True), video("C"), video("D")]}

        def stop_after_autosave():
            if self.now > 1:
                raise StopRun()

        run = self.create_run(timing=Timing(poll=1, save=1), checkpoint=stop_after_autosave)
        self.web.poll.side_effect = [dict(position=3, duration=10), dict(position=4, duration=10)]
        with self.assertRaises(StopRun):
            run.run()
        self.web.pause.assert_called_once()
        saved = self.store.load("demo")
        self.assertEqual(saved["cursor"], ["logic", "C"])
        self.assertEqual(saved["records"]["logic"]["C"]["position"], 4)
        self.assertFalse(saved["finished"])

        # C 已在其他设备达标，平台最新标记显示 A、B 需要重新观看。
        self.sections = {INTRO: [video("A")], LOGIC: [video("B"), video("C", True), video("D")]}
        again = self.create_run()
        self.web.passed.side_effect = [False, True] * 3
        again.run()
        self.assertEqual(self.web.items.call_args_list, [call(LOGIC), call(INTRO)])
        self.assertEqual(self.played(), [("logic", "D"), ("logic", "B"), ("intro", "A")])
        self.assertEqual(self.store.load("demo")["cursor"], [])
        self.assertEqual((again.snapshot["done"], again.snapshot["total"]), (4, 4))

    def test_stopping_during_retry_does_not_grant_another_retry(self):
        run = self.create_run()
        self.web.poll.side_effect = [END, StopRun()]
        with self.assertRaises(StopRun):
            run.run()
        self.assertTrue(self.store.load("demo")["records"]["intro"]["A"]["retry"])
        again = self.create_run()
        again.run()
        self.assertEqual(self.played(), [("intro", "A")])
        self.assertEqual(again.snapshot["pending"][0]["kind"], "failed")
        self.assertEqual(again.snapshot["done"], 0)

    def test_unknown_final_marker_rechecks_on_restart_without_blind_replay(self):
        run = self.create_run()
        self.web.passed.side_effect = [False, False, None, None]
        run.run()
        self.web.play.assert_called_once()
        self.assertEqual(run.snapshot["pending"][0]["kind"], "unknown")
        self.assertFalse(run.snapshot["complete_scan"])
        self.assertEqual(run.snapshot["done"], 0)

        again = self.create_run()
        self.web.passed.side_effect = [None, True]
        again.run()
        self.web.play.assert_not_called()
        self.assertEqual(again.snapshot["done"], 1)
        self.assertTrue(again.snapshot["complete_scan"])
        self.assertEqual(again.snapshot["pending"], [])

    def test_blocked_player_resumes_in_place_after_user_returns(self):
        run = self.create_run()
        self.web.passed.side_effect = [False, True]
        self.web.poll.side_effect = [dict(position=3), Blocked("登录失效"), dict(position=3), END]

        def handle(reason):
            run.report_pause(reason)
            self.web.pause.assert_called_once()
            self.assertTrue(self.store.load("demo")["paused"])
            self.assertEqual(self.updates[-1]["position"], 3)
            self.wait(120)  # 人工处理耗时不计入卡顿时间。
            run.report_resume()

        self.interrupt.side_effect = handle
        run.run()
        self.interrupt.assert_called_once_with("登录失效")
        self.web.play.assert_called_once()
        self.web.resume.assert_called_once()
        self.assertEqual(run.snapshot["done"], 1)
        self.assertFalse(run.snapshot["paused"])

    def test_interruption_between_videos_does_not_restart_the_finished_player(self):
        run = self.create_run()
        self.web.passed.side_effect = [False, Blocked("课程暂不可用"), True]

        def handle(reason):
            run.report_pause(reason)
            self.assertFalse(run.playing)
            self.assertTrue(self.store.load("demo")["records"]["intro"]["A"]["ended"])
            run.report_resume()

        self.interrupt.side_effect = handle
        run.run()
        self.interrupt.assert_called_once_with("课程暂不可用")
        self.web.play.assert_called_once()
        self.web.resume.assert_not_called()
        self.assertEqual(run.snapshot["done"], 1)

    def test_slow_start_recovers_without_requesting_help(self):
        run = self.create_run(timing=Timing(poll=0.5, stall=2))
        self.web.passed.side_effect = [False, True]
        self.web.poll.side_effect = [
            dict(position=None, duration=float("nan")), dict(position=0, duration=float("inf")),
            dict(position=0.01, duration=10), dict(position=0.2, duration=10),
            dict(position=0.8, duration=10), END,
        ]
        run.run()
        self.assertTrue(all(0 <= u["duration"] <= 10 for u in self.updates))
        self.assertEqual(run.snapshot["pending"], [])
        self.assertEqual(run.snapshot["done"], 1)
        self.web.play.assert_called_once()
        self.interrupt.assert_not_called()

    def test_slow_playback_stalls_only_after_timeout_then_moves_to_next(self):
        self.sections[INTRO] = [video("A"), video("B")]
        run = self.create_run(timing=Timing(poll=0.5, stall=2))
        self.web.passed.side_effect = [False, False, True]
        self.web.poll.side_effect = [dict(position=0)] * 5 + [END]
        run.run()
        self.assertEqual(self.played(), [("intro", "A"), ("intro", "B")])
        self.assertEqual(self.now, 4)  # 两秒停滞，再等两秒确认 B。
        self.assertEqual(run.snapshot["done"], 1)
        self.assertEqual(run.snapshot["pending"][0]["title"], "视频 A")
        self.interrupt.assert_not_called()

    def test_background_stall_waits_for_user_and_keeps_same_video(self):
        run = self.create_run(timing=Timing(poll=0.5, stall=2))
        self.web.passed.side_effect = [False, True]
        self.web.poll.side_effect = [dict(position=3, background=True)] * 5 + [END]
        def restore(reason):
            self.assertIn("查看播放窗口", reason)
            run.report_pause(reason)
            self.assertEqual(self.store.load("demo")["position"], 3)
            run.report_resume()
        self.interrupt.side_effect = restore
        run.run()
        self.interrupt.assert_called_once()
        self.web.play.assert_called_once()
        self.assertEqual(run.snapshot["done"], 1)
        self.assertFalse(run.snapshot["pending"])

    def test_foreground_requirement_pauses_and_preserves_current_position(self):
        run = self.create_run()
        self.web.poll.side_effect = [dict(position=9, paused=True, background=True)]
        def stop_at_notice(reason):
            run.report_pause(reason)
            raise StopRun
        self.interrupt.side_effect = stop_at_notice
        with self.assertRaises(StopRun):
            run.run()
        saved = self.store.load("demo")
        self.assertIn("查看播放窗口", saved["message"])
        self.assertTrue(saved["paused"])
        self.assertEqual(saved["position"], 9)
        self.assertEqual(saved["done"], 0)
        self.web.resume.assert_not_called()

    def test_partial_catalog_never_claims_all_done(self):
        locked = Chapter("locked", "未开放章节", locked=True)
        self.sections = {INTRO: [], locked: [], LOGIC: []}
        run = self.create_run()
        self.web.items.side_effect = [NeedsUser("课件加载超时"),
                                     [video("A", True), Item("mystery", "未知卡片", "unknown")]]
        run.run()
        self.assertEqual(self.web.items.call_args_list, [call(INTRO), call(LOGIC)])
        self.assertFalse(run.snapshot["complete_scan"])
        self.assertEqual((run.snapshot["done"], run.snapshot["total"]), (1, 1))
        self.assertEqual([r["kind"] for r in run.snapshot["pending"]], ["unknown"] * 3)
        self.web.play.assert_not_called()

    def test_repeated_item_ids_are_local_to_their_section(self):
        self.sections = {INTRO: [video("A", True)], LOGIC: [video("A")]}
        run = self.create_run()
        self.web.passed.side_effect = [False, True]
        run.run()
        self.assertEqual(self.played(), [("logic", "A")])
        self.assertEqual((run.snapshot["done"], run.snapshot["total"]), (2, 2))
        self.assertTrue(run.snapshot["complete_scan"])

    def test_confirmed_videos_can_finish_with_non_video_remaining(self):
        self.sections[INTRO] = [video("A"), Item("doc", "阅读", "other")]
        run = self.create_run()
        self.web.passed.return_value = True  # 扫描后、轮到播放前，平台刚刚确认完成。
        run.run()
        self.web.play.assert_not_called()
        self.assertTrue(run.snapshot["complete_scan"])
        self.assertEqual((run.snapshot["done"], run.snapshot["total"]), (1, 1))
        self.assertEqual(run.snapshot["pending"][0]["kind"], "other")
        self.assertIn("视频", run.snapshot["status"])

    def test_only_non_video_is_not_complete_and_empty_catalog_is_an_error(self):
        self.sections[INTRO] = [Item("exam", "章节测验", "other")]
        run = self.create_run()
        run.run()
        self.assertEqual(run.snapshot["total"], 0)
        self.assertEqual(run.snapshot["pending"][0]["kind"], "other")
        self.assertNotIn("全部达标", run.snapshot["status"])
        self.web.play.assert_not_called()
        self.sections.clear()
        with self.assertRaises(NeedsUser):
            self.create_run().run()

    def test_pending_survives_stop_during_recheck(self):
        self.sections = {INTRO: [video("X")], LOGIC: [video("Y")]}
        first = self.create_run()
        self.web.poll.side_effect = [NeedsUser("需要本人回答"), StopRun()]
        with self.assertRaises(StopRun):
            first.run()
        again = self.create_run()
        self.web.poll.side_effect = StopRun()
        with self.assertRaises(StopRun):
            again.run()
        self.assertEqual(self.store.load("demo")["pending"][0]["title"], "视频 X")

    def test_unlocked_after_pause_and_changed_catalog(self):
        locked = Chapter("intro", "2.1 绪论", True)
        run = self.create_run()
        self.web.chapters.side_effect = [[locked], [locked], [INTRO], [INTRO, LOGIC]]
        self.web.passed.return_value = True
        self.interrupt.side_effect = None
        run.run()
        self.interrupt.assert_called_once()
        self.assertFalse(run.snapshot["complete_scan"])
        self.assertNotIn("全部达标", run.snapshot["status"])

    def test_looping_player_does_not_hang(self):
        run = self.create_run(timing=Timing(stall=2))
        self.web.poll.side_effect = lambda: dict(position=(self.now % 1))
        run.run()
        self.assertEqual(run.snapshot["pending"][0]["kind"], "manual")
        self.assertLessEqual(self.now, 3)


if __name__ == "__main__":
    unittest.main()
