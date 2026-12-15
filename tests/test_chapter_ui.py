"""离线验证课程开关、单份测验确认与任务清单。无需登录或调用模型。"""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_video_ui import FakeEngine, snapshot
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QButtonGroup, QPlainTextEdit, QScrollArea

from src.app import create_app
from src.ui.main_window import MainWindow
from src.ui.tabs.video_tab import VideoTab
from src.ui.widgets.chapter_review import ChapterReview


def task(key, state, kind="quiz"):
    return dict(key=key, state=state, type=kind, chapter="2.1 集合",
                title="集合的表示" if kind == "quiz" else "举例说明集合的用途", reason="")


def reply():
    return dict(task("post", "confirm", "discussion"), revision="thread1",
                topic="集合有哪些应用？", text="可以用集合表示课程的选课名单。")


def paper():
    return dict(task("paper", "confirm"), reason="仅剩一次提交机会，请核对答案。", revision="rev1",
                questions=[
                    dict(id="1", stem="下列哪个集合不含任何元素？", type="单选题", options=["空集", "{0}"], answer="B"),
                    dict(id="2", stem="哪些数字是正整数？", type="多选题", options=["1", "2", "0"], answer="AB"),
                    dict(id="3", stem="空集是任意集合的子集。", type="判断题", options=["错", "对"], answer="B"),
                    dict(id="4", stem="写出两个整数。", type="填空题", options=[], answer="1|2"),
                    dict(id="5", stem="用一句话解释集合。", type="简答题", options=[], answer="由确定的对象组成的整体。"),
                ])


class ChapterUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or create_app([])

    def setUp(self):
        self.engine = engine = FakeEngine()
        engine.video_batch = Mock(return_value=True)
        engine.video_save_options = Mock(return_value=True)
        engine.video_ai_ready = Mock(return_value=True)
        engine.video_task_action = Mock(return_value=True)
        self.tasks = [task("retry", "pending"), task("check", "unknown", "discussion"),
                      task("paper", "confirm"), task("disabled", "off"), task("completed", "passed"),
                      task("replied", "replied", "discussion")]
        details = {row["key"]: row for row in self.tasks}
        details["paper"] = paper()
        engine.video_task_detail = Mock(side_effect=lambda course, key: details[key])
        self.tab = tab = VideoTab(engine=engine)
        self.window = MainWindow({"video": lambda: tab})
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.hide)
        self.window.resize(960, 620)
        self.window.switch_to("video")
        self.window.show()
        snap = dict(snapshot(), tasks=self.tasks, ordinary_done=3, ordinary_total=7)
        snap["pending"][0]["ordinary"] = True
        engine.video_courses.emit([
            dict(scope="first", name="离散数学", clazzid="101", saved=snap,
                 ai={"quiz": True, "popup": True, "discussion": False}),
            dict(scope="second", name="离散数学", clazzid="102", ai={"discussion": True}),
        ])
        tab.course_combo.setCurrentIndex(0)
        self.app.processEvents()

    def test_optional_card_only_listed_once_in_non_video_group(self):
        tab = self.tab
        topic = dict(task("optional", "off", "discussion"), bbs_optional=True)
        self.engine.video_update.emit(dict(scope="first", tasks=[topic], pending=[]))
        tab.tabs.setCurrentIndex(1)
        self.assertEqual(tab.items.topLevelItemCount(), 0)
        tab.tabs.setCurrentIndex(2)
        self.assertEqual(tab.items.topLevelItemCount(), 1)
        self.assertIn("章节讨论（选做）", tab.items.topLevelItem(0).text(1))
        tab.ai_checks["discussion"].click()
        self.assertIn("按需参与", tab.items.topLevelItem(0).text(1))
        tab.tabs.setCurrentIndex(4)
        self.assertEqual(tab.items.topLevelItemCount(), 0)

    def test_options_are_per_class_saved_rollback_and_frozen_while_running(self):
        engine, tab = self.engine, self.tab
        options = tab.ai_checks
        engine.video_save_options.assert_not_called()
        self.assertFalse(options["discussion"].isChecked())
        self.assertEqual(options["auto_submit"].text(), "是否需要自动提交")
        self.assertFalse(options["auto_submit"].isChecked())
        options["discussion"].click()
        self.assertEqual(engine.video_save_options.call_args.args[1],
                         {"popup": True, "quiz": True, "discussion": True, "auto_submit": False})
        options["auto_submit"].click()
        self.assertIn("最后一次", tab.ai_note.text())
        tab.course_combo.setCurrentIndex(1)
        self.assertFalse(options["quiz"].isChecked())
        self.assertTrue(options["discussion"].isChecked())
        self.assertFalse(options["auto_submit"].isChecked())
        tab.course_combo.setCurrentIndex(0)
        self.assertTrue(options["discussion"].isChecked())
        self.assertTrue(options["auto_submit"].isChecked())
        engine.video_save_options.return_value = False
        options["auto_submit"].click()
        self.assertTrue(options["auto_submit"].isChecked())
        self.assertIn("失败", tab.hint.text())
        tab.btn_start.click()
        self.assertTrue(all(engine.started[-1]["ai"].values()))
        self.assertIsNot(engine.started[-1]["ai"], tab.selected_course["ai"])
        self.assertTrue(all(not cb.isEnabled() for cb in options.values()))
        engine.finish()
        self.assertTrue(all(cb.isEnabled() for cb in options.values()))

    def test_missing_model_cancel_settings_and_one_time_playback(self):
        engine, tab = self.engine, self.tab
        engine.video_ai_ready.return_value = False
        nav = []
        tab.navigate.connect(nav.append)
        for title in ("取消", "去模型设置", "本次仅连播"):
            def click():
                box = QApplication.activeModalWidget()
                next(btn for btn in box.buttons() if btn.text() == title).click()
            QTimer.singleShot(0, click)
            tab.btn_start.click()
        self.assertEqual(nav, ["llm"])
        self.assertEqual(len(engine.started), 1)
        self.assertFalse(any(engine.started[0]["ai"].values()))
        self.assertTrue(tab.selected_course["ai"]["quiz"])
        engine.video_save_options.assert_not_called()

    def test_mixed_tasks_are_not_video_targets_and_fit_small_window(self):
        tab = self.tab
        self.assertEqual((self.window.width(), self.window.height()), (960, 620))
        self.assertIn("30%", tab.tally.text())
        self.assertIn("3/7", tab.tally.text())
        self.assertEqual(tab.progress.maximum(), 120)
        self.assertIn("普通视频", tab.items.topLevelItem(0).text(1))
        self.assertEqual(tab.items.topLevelItemCount(), 3)
        self.assertTrue(tab.items.topLevelItem(2).flags() & Qt.ItemIsUserCheckable)
        tab.items.topLevelItem(0).setCheckState(0, Qt.Checked)
        tab.tabs.setCurrentIndex(2)
        self.app.processEvents()
        self.assertEqual(tab.items.topLevelItemCount(), 5)
        self.assertIn("可处理", tab.items.topLevelItem(4).text(1))
        self.assertFalse(tab.tabs.geometry().intersects(tab.retry_tip.geometry()))
        self.assertGreaterEqual(tab.tabs.width(), tab.tabs.sizeHint().width())
        self.assertGreaterEqual(tab.items.height(), 86)
        for check in tab.ai_checks.values():
            self.assertGreaterEqual(check.width(), check.sizeHint().width())
        self.assertGreaterEqual(tab.ai_note.width(), tab.ai_note.sizeHint().width())
        self.assertIn("弹题自动提交", tab.ai_note.text())
        tab.btn_retry.click()
        course, targets, _ = self.engine.retried[-1]
        self.assertEqual(targets, [("s3", "v5")])
        self.assertEqual(course["ai"], {"popup": True, "quiz": False, "discussion": False, "auto_submit": False})
        self.engine.video_task_action.assert_not_called()

    def test_confirm_requires_review_modification_resets_ack_and_sends_one_revision(self):
        tab, engine = self.tab, self.engine
        tab.tabs.setCurrentIndex(3)
        self.assertEqual(tab.items.topLevelItemCount(), 1)
        enabled = []

        def review():
            dialog = QApplication.activeModalWidget()
            enabled.append(dialog.submit.isEnabled())
            dialog.consent.click()
            enabled.append(dialog.submit.isEnabled())
            dialog.findChildren(QButtonGroup)[0].button(0).click()
            enabled.append(dialog.submit.isEnabled())
            field = dialog.findChildren(QPlainTextEdit)[0]
            field.setPlainText("3|")
            enabled.append(dialog.consent.isEnabled())
            field.setPlainText("3|4")
            dialog.consent.click()
            dialog.submit.click()

        QTimer.singleShot(0, review)
        tab._task_buttons[0].click()
        self.assertEqual(enabled, [False, True, False, False])
        engine.video_task_action.assert_called_once_with(
            tab.selected_course, "paper", "confirm", revision="rev1",
            answers={"1": "A", "2": "AB", "3": "B", "4": "3|4", "5": "由确定的对象组成的整体。"})
        self.assertFalse(tab._task_buttons[0].isEnabled())
        self.assertFalse(tab.course_combo.isEnabled())
        self.assertTrue(tab.btn_stop.isVisible())
        tab.btn_stop.click()
        engine.finish()
        self.assertTrue(tab.course_combo.isEnabled())
        self.assertFalse(engine.retried)

    def test_bad_revision_missing_questions_and_duplicate_ids_never_submit(self):
        for detail in (dict(paper(), revision=""), dict(paper(), questions=[]),
                       dict(paper(), total=6),
                       dict(paper(), questions=paper()["questions"] * 2)):
            dialog = ChapterReview("离散数学", detail, "confirm", parent=self.window)
            dialog.consent.click()
            self.assertFalse(dialog.submit.isEnabled())
            self.assertFalse(dialog.answers)
            dialog.deleteLater()

    def test_manual_discussion_needs_current_topic_valid_reply_and_fresh_consent(self):
        tab, engine = self.tab, self.engine
        detail = reply()
        engine.video_task_detail.side_effect = lambda course, key: detail
        engine.video_update.emit(dict(scope="first", tasks=[detail], pending=[]))
        tab.ai_checks["discussion"].click()
        tab.tabs.setCurrentIndex(3)
        self.assertEqual(tab._task_buttons[0].text(), "预览确认")
        states = []

        def confirm():
            dialog = QApplication.activeModalWidget()
            field = dialog.findChild(QPlainTextEdit)
            states.append(field.toPlainText())
            states.append(dialog.submit.isEnabled())
            dialog.consent.click()
            states.append(dialog.submit.isEnabled())
            field.setPlainText("新的讨论内容。")
            states.append(dialog.submit.isEnabled())
            field.setPlainText("  交集可用于查找同时选了两门课的同学。  ")
            dialog.consent.click()
            dialog.submit.click()

        QTimer.singleShot(0, confirm)
        tab._task_buttons[0].click()
        self.assertEqual(states, [detail["text"], False, True, False])
        engine.video_task_action.assert_called_once_with(
            tab.selected_course, "post", "confirm", revision="thread1",
            answers={"text": "交集可用于查找同时选了两门课的同学。"})
        engine.video_ai_ready.assert_not_called()
        for bad in ("", "  ", "a" * 151, "第一句。第二句。第三句。第四句。", "@用户", "https://example.com/"):
            dialog = ChapterReview("离散数学", detail, "confirm")
            dialog.findChild(QPlainTextEdit).setPlainText(bad)
            self.assertFalse(dialog.consent.isEnabled())
            self.assertFalse(dialog.submit.isEnabled())
            dialog.deleteLater()
        for bad in ("revision", "topic", "text"):
            dialog = ChapterReview("离散数学", dict(detail, **{bad: ""}), "confirm")
            self.assertFalse(dialog.submit.isEnabled())
            dialog.deleteLater()

    def test_mixed_manual_review_uses_distinct_revisions_and_edited_reply(self):
        tab, engine = self.tab, self.engine
        details = [paper(), reply()]
        engine.video_task_detail.side_effect = lambda course, key: next(d for d in details if d["key"] == key)
        engine.video_update.emit(dict(scope="first", tasks=details, pending=[]))
        tab.ai_checks["discussion"].click()
        tab.tabs.setCurrentIndex(3)
        tab.btn_all.click()
        self.assertEqual(tab.btn_retry.text(), "逐份确认（2）")

        def first():
            dialog = QApplication.activeModalWidget()
            dialog.consent.click()
            dialog.submit.click()
            QTimer.singleShot(0, second)

        def second():
            dialog = QApplication.activeModalWidget()
            dialog.findChild(QPlainTextEdit).setPlainText("修改后的讨论内容。")
            dialog.consent.click()
            dialog.submit.click()

        QTimer.singleShot(0, first)
        tab.btn_retry.click()
        self.assertEqual(engine.video_batch.call_args.args[1], [
            dict(action="confirm", type="quiz", state="confirm", key="paper",
                 revision="rev1", answers={q["id"]: q["answer"] for q in details[0]["questions"]}),
            dict(action="confirm", type="discussion", state="confirm", key="post",
                 revision="thread1", answers={"text": "修改后的讨论内容。"})])
        engine.video_ai_ready.assert_not_called()

    def test_auto_mode_requires_explicit_action_handles_confirm_and_skips_review(self):
        tab, engine = self.tab, self.engine
        engine.video_update.emit(dict(scope="first", tasks=[paper(), reply(), task("already", "submitted"),
                                                            task("verify", "unknown")], pending=[]))
        tab.tabs.setCurrentIndex(3)
        tab.btn_all.click()
        self.assertEqual(len(tab._checked), 1)
        tab.ai_checks["auto_submit"].click()
        self.assertFalse(tab._checked)
        self.assertFalse(tab.btn_retry.isEnabled())
        self.assertEqual(tab._task_buttons[1].text(), "详情")
        tab.ai_checks["discussion"].click()
        self.assertEqual([b.text() for b in tab._task_buttons], ["正式交卷", "公开发表"])
        engine.video_batch.assert_not_called()
        engine.video_task_action.assert_not_called()
        self.assertFalse(engine.started)
        tab.tabs.setCurrentIndex(2)
        tab.btn_quizzes.click()
        self.assertEqual(tab._checked, {("retry", "paper", "quiz", "confirm")})
        self.assertIn("交卷", tab.retry_tip.text())
        tab.tabs.setCurrentIndex(3)
        tab.btn_all.click()
        self.assertEqual(tab.btn_retry.text(), "处理所选（2）")
        self.assertIn("发表", tab.retry_tip.text())
        tab.btn_retry.click()
        engine.video_task_detail.assert_not_called()
        self.assertEqual(engine.video_batch.call_args.args[1], [
            dict(action="retry", key="paper", type="quiz", state="confirm"),
            dict(action="retry", key="post", type="discussion", state="confirm")])
        engine.finish()
        tab._task_buttons[1].click()
        engine.video_task_action.assert_called_once_with(tab.selected_course, "post", "retry")
        engine.video_task_detail.assert_not_called()

    def test_auto_submit_alone_does_not_enable_ai_or_require_a_model(self):
        tab, engine = self.tab, self.engine
        tab.ai_checks["popup"].click()
        tab.ai_checks["quiz"].click()
        tab.ai_checks["auto_submit"].click()
        tab.btn_start.click()
        engine.video_ai_ready.assert_not_called()
        self.assertEqual(engine.started[0]["ai"],
                         dict(auto_submit=True, quiz=False, discussion=False, popup=False))

    def test_switch_changed_during_manual_review_never_sends_and_resets_selection(self):
        tab, engine = self.tab, self.engine
        tab.tabs.setCurrentIndex(3)
        tab.btn_all.click()

        def change():
            dialog = QApplication.activeModalWidget()
            tab.ai_checks["auto_submit"].click()
            dialog.consent.click()
            dialog.submit.click()

        QTimer.singleShot(0, change)
        tab._task_buttons[0].click()
        engine.video_task_action.assert_not_called()
        engine.video_batch.assert_not_called()
        self.assertFalse(tab._checked)

    def test_long_paper_scrolls_without_implicit_submit_or_hidden_controls(self):
        detail = paper()
        detail["questions"][0].update(stem="一段比较长的题目。" * 20,
                                      options=["第一项有很长的文字。" * 10, "其他选项"])
        dialog = ChapterReview("离散数学", detail, "confirm", parent=self.window)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()
        self.assertLessEqual(dialog.height(), self.window.height())
        self.assertGreater(dialog.findChild(QScrollArea).verticalScrollBar().maximum(), 0)
        self.assertTrue(dialog.submit.isVisible())
        dialog.consent.click()
        QTest.keyClick(dialog, Qt.Key_Return)
        self.assertFalse(dialog.answers)
        self.assertTrue(dialog.isVisible())
        QTest.keyClick(dialog, Qt.Key_Escape)
        self.assertFalse(dialog.isVisible())

    def test_pending_discussion_is_one_task_and_disabled_ai_never_posts(self):
        tab, engine = self.tab, self.engine
        row = task("thread", "pending", "discussion")
        engine.video_update.emit(dict(scope="first", pending=[], tasks=[row]))
        engine.video_task_detail.side_effect = None
        engine.video_task_detail.return_value = dict(row, text="一条简短的讨论回复。")
        QTimer.singleShot(0, lambda: QApplication.activeModalWidget().accept())
        tab._task_buttons[0].click()
        engine.video_task_action.assert_not_called()
        tab.ai_checks["discussion"].click()
        QTimer.singleShot(0, lambda: QApplication.activeModalWidget().submit.click())
        tab._task_buttons[0].click()
        engine.video_task_action.assert_called_once_with(tab.selected_course, "thread", "retry")
        self.assertFalse(engine.retried)

    def test_verify_when_ai_disabled_and_retry_when_enabled_only(self):
        tab, engine = self.tab, self.engine
        tab.tabs.setCurrentIndex(1)
        QTimer.singleShot(0, lambda: QApplication.activeModalWidget().submit.click())
        tab._task_buttons[0].click()
        engine.video_task_action.assert_called_once_with(tab.selected_course, "check", "verify")
        engine.video_ai_ready.assert_not_called()
        engine.finish()
        tab.tabs.setCurrentIndex(0)
        tab.ai_checks["quiz"].click()
        visible = []

        def inspect():
            dialog = QApplication.activeModalWidget()
            visible.append(dialog.submit.isVisible())
            dialog.reject()

        QTimer.singleShot(0, inspect)
        tab._task_buttons[0].click()
        self.assertEqual(visible, [False])
        self.assertEqual(engine.video_task_action.call_count, 1)
        tab.ai_checks["quiz"].click()
        QTimer.singleShot(0, lambda: QApplication.activeModalWidget().submit.click())
        tab._task_buttons[0].click()
        engine.video_task_action.assert_called_with(tab.selected_course, "retry", "retry")
        self.assertFalse(engine.retried)

    def test_select_all_is_per_tab_deduplicates_and_excludes_read_only(self):
        tab, engine = self.tab, self.engine
        for group, count in [(0, 3), (1, 2), (2, 5), (3, 1)]:
            with self.subTest(group=group):
                tab.tabs.setCurrentIndex(group)
                tab.btn_all.click()
                self.assertEqual(len(tab._checked), count)
                self.assertEqual(tab.btn_all.text(), "取消全选")
                tab.btn_all.click()
                self.assertFalse(tab._checked)
                self.assertEqual(tab.btn_all.text(), "全选")
        tab.tabs.setCurrentIndex(0)
        tab.btn_all.click()
        tab.tabs.setCurrentIndex(1)
        tab.btn_all.click()
        tab.tabs.setCurrentIndex(2)
        self.assertEqual(tab.items.topLevelItem(1).checkState(0), Qt.Checked)
        tab.btn_all.click()
        self.assertEqual(len(tab._checked), 8)
        tab.tabs.setCurrentIndex(4)
        self.assertIn("已达标", tab.items.topLevelItem(0).text(1))
        self.assertIn("已发表", tab.items.topLevelItem(1).text(1))
        for i in range(2):
            self.assertFalse(tab.items.topLevelItem(i).flags() & Qt.ItemIsUserCheckable)
        self.assertFalse(tab.btn_retry.isVisible())
        self.assertFalse(tab.btn_retry.isEnabled())
        self.assertFalse(tab.btn_all.isVisible())
        self.assertFalse(tab.retry_tip.isVisible())
        tab.tabs.setCurrentIndex(2)
        tab.btn_all.click()
        self.assertEqual(tab.btn_retry.text(), "重播所选（3）")
        self.assertTrue(all(key[0] == "replay" for key in tab._checked))
        tab.course_combo.setCurrentIndex(1)
        self.assertFalse(tab._checked)
        engine.video_batch.assert_not_called()

    def test_single_verify_moves_receipt_to_history_and_preserves_result(self):
        tab, engine = self.tab, self.engine
        detail = task("verified", "unknown")
        engine.video_task_detail.side_effect = lambda course, key: dict(detail)
        engine.video_update.emit(dict(scope="first", tasks=[detail.copy()], pending=[]))
        tab.tabs.setCurrentIndex(2)
        tab.btn_all.click()
        self.assertEqual(tab.btn_retry.text(), "核实所选（1）")
        QTimer.singleShot(0, lambda: QApplication.activeModalWidget().submit.click())
        tab._task_buttons[0].click()
        engine.video_task_action.assert_called_once_with(tab.selected_course, "verified", "verify")
        detail.update(state="submitted", reason="平台已收到，尚未确认任务达标。")
        engine.video_update.emit(dict(scope="first", status="测验已提交", message=detail["reason"],
                                      tasks=[detail.copy()]))
        engine.finish()
        self.assertEqual(tab.status_label.text(), "测验已提交")
        self.assertEqual(tab.hint.text(), detail["reason"])
        self.assertFalse(tab._checked)
        for group in (2, 1):
            tab.tabs.setCurrentIndex(group)
            self.assertFalse(tab.items.isVisible())
            self.assertIn("提交记录", tab.empty.text())
            self.assertFalse(tab.btn_all.isEnabled())
        tab.tabs.setCurrentIndex(4)
        self.assertEqual(tab.tabs.tabText(4), "提交记录  1")
        self.assertIn("已提交", tab.items.topLevelItem(0).text(1))
        self.assertEqual(tab._task_buttons[0].text(), "详情")
        QTimer.singleShot(0, lambda: QApplication.activeModalWidget().accept())
        tab._task_buttons[0].click()
        self.assertEqual(engine.video_task_action.call_count, 1)
        engine.video_batch.assert_not_called()
        engine.video_ai_ready.assert_not_called()
        tab.course_combo.setCurrentIndex(1)
        self.assertTrue(tab.empty.isVisible())
        self.assertEqual(tab.items.topLevelItemCount(), 0)
        tab.course_combo.setCurrentIndex(0)
        self.assertEqual(tab.status_label.text(), "测验已提交")
        self.assertEqual(tab.items.topLevelItemCount(), 1)
        self.assertEqual(len(tab._groups[2]), 0)

    def test_bulk_verify_moves_only_confirmed_records_and_leaves_unknown_in_place(self):
        tab, engine = self.tab, self.engine
        rows = [task(str(i), "unknown") for i in range(46)]
        engine.video_update.emit(dict(scope="first", tasks=rows, pending=[]))
        tab.tabs.setCurrentIndex(2)
        tab.btn_all.click()
        self.app.processEvents()
        self.assertEqual(tab.btn_retry.text(), "核实所选（46）")
        for widget in (tab.tabs, tab.btn_quizzes, tab.btn_all, tab.btn_retry):
            self.assertGreaterEqual(widget.width(), widget.sizeHint().width())
        tab.btn_retry.click()
        self.assertIn("正在核实", tab.status_label.text())
        calls = engine.video_batch.call_args.args[1]
        self.assertEqual(len(calls), 46)
        self.assertTrue(all(req["action"] == "verify" for req in calls))
        engine.video_ai_ready.assert_not_called()
        receipts = [dict(row, state="graded") for row in rows[:44]]
        unresolved = dict(rows[44], reason="无法核实平台状态，请稍后复查。")
        unsubmitted = dict(rows[45], state="pending", reason="已确认尚未提交，可重新作答。")
        engine.video_update.emit(dict(scope="first", tasks=receipts + [unresolved, unsubmitted],
                                      status="复查结束 · 待核实 1 项", message="已批阅 44，待处理 1，待核实 1"))
        engine.finish()
        self.assertEqual(list(map(len, tab._groups)), [1, 1, 2, 0, 44])
        self.assertIn("待核实 1 项", tab.status_label.text())
        self.assertIn(unresolved["reason"], tab.items.topLevelItem(0).text(1))
        self.assertEqual([b.text() for b in tab._task_buttons], ["核实", "查看处理"])
        tab.tabs.setCurrentIndex(4)
        self.assertEqual(tab.items.topLevelItemCount(), 44)
        self.assertIn("已批阅", tab.items.topLevelItem(0).text(1))
        self.assertFalse(tab.btn_retry.isVisible())
        self.assertEqual(tab._groups[1], [unresolved])
        self.assertEqual(tab._groups[0], [unsubmitted])

    def test_old_46_items_only_identify_when_switches_off(self):
        tab, engine = self.tab, self.engine
        rows = [dict(kind="other", section_id="s", item_id="dct2:"+str(i), chapter="习题" if i<30 else "绪论",
                     title="其他任务", reason="非视频任务，已跳过") for i in range(46)]
        rows.append(dict(rows[0], item_id="d", task_type="document"))
        rows.append(dict(rows[0], item_id=""))
        engine.video_update.emit(dict(scope="first", pending=rows, tasks=[]))
        tab.tabs.setCurrentIndex(2)
        tab.ai_checks["quiz"].click()
        self.assertIn("疑似章节测验", tab.items.topLevelItem(0).text(1))
        self.assertIn("第 2 页签", tab.items.topLevelItem(30).text(1))
        self.assertIn("文档", tab.items.topLevelItem(46).text(1))
        for index in (46, 47):
            self.assertFalse(tab.items.topLevelItem(index).flags() & Qt.ItemIsUserCheckable)
        tab.btn_all.click()
        self.app.processEvents()
        self.assertEqual(tab.btn_retry.text(), "识别所选（46）")
        self.assertEqual((self.window.width(),self.window.height()),(960,620))
        self.assertGreaterEqual(tab.tabs.width(), tab.tabs.sizeHint().width())
        self.assertGreaterEqual(tab.btn_retry.width(), tab.btn_retry.sizeHint().width())
        self.assertLess(tab.btn_all.geometry().right(), tab.btn_retry.geometry().left())
        tab.btn_retry.click()
        course, requests = engine.video_batch.call_args.args
        self.assertFalse(course["ai"]["quiz"])
        self.assertFalse(course["ai"]["discussion"])
        self.assertEqual(len(requests),46)
        self.assertEqual(requests[30], dict(section_id="s",item_id="dct2:30",action="legacy"))
        engine.video_ai_ready.assert_not_called()
        self.assertFalse(tab.btn_all.isEnabled())
        self.assertFalse(tab._checked)

    def test_rescan_old_homework_only_then_select_verified_quizzes(self):
        tab, engine = self.tab, self.engine
        stale = [dict(kind="other", section_id="s" + str(i // 6), item_id="dct2:" + str(i),
                      chapter="绪论", title="作业 1", task_type="homework", reason="请在学习通中处理。")
                 for i in range(46)]
        video = snapshot()["pending"][0]
        engine.video_update.emit(dict(scope="first", pending=[video, *stale], tasks=[]))
        tab.ai_checks["discussion"].click()
        tab.btn_all.click()  # 跨栏残留的视频勾选不能进入重新识别。
        self.assertFalse(tab.btn_rescan.isVisible())
        tab.tabs.setCurrentIndex(2)
        self.app.processEvents()
        self.assertEqual(tab.btn_rescan.text(), "重新识别（46）")
        self.assertIn("重新识别", tab.items.topLevelItem(0).text(1))
        self.assertFalse(tab.btn_all.isEnabled())
        self.assertFalse(tab.btn_quizzes.isEnabled())
        self.assertFalse(tab.items.topLevelItem(0).flags() & Qt.ItemIsUserCheckable)
        engine.video_ai_ready.return_value = False
        tab.btn_rescan.click()
        engine.video_batch.assert_called_once_with(tab.selected_course, [
            dict(action="rescan", section_id=r["section_id"], item_id=r["item_id"]) for r in stale
        ], muted=True)
        engine.video_ai_ready.assert_not_called()
        self.assertFalse(tab._checked)
        self.assertFalse(tab.btn_rescan.isEnabled())
        self.assertFalse(tab.btn_start.isVisible())
        quizzes = [dict(r, title="章节测验", task_type="quiz", reason="勾选后可处理。") for r in stale[:44]]
        engine.video_update.emit(dict(scope="first", pending=[video, *quizzes, *stale[44:]], tasks=[]))
        engine.finish()
        engine.video_ai_ready.return_value = True
        self.assertEqual(tab.btn_rescan.text(), "重新识别（2）")
        self.assertFalse(tab._checked)
        tab.btn_quizzes.click()
        self.app.processEvents()
        self.assertEqual(tab.btn_retry.text(), "处理所选（44）")
        self.assertIn("草稿", tab.retry_tip.text())
        self.assertNotIn("发表", tab.retry_tip.text())
        self.assertEqual((self.window.width(), self.window.height()), (960, 620))
        self.assertGreaterEqual(tab.items.height(), 86)
        for widget in (tab.tabs, tab.btn_rescan, tab.btn_quizzes, tab.btn_all, tab.btn_retry):
            self.assertTrue(widget.isVisible())
            self.assertGreaterEqual(widget.width(), widget.sizeHint().width())
        tab.btn_retry.click()
        self.assertEqual(engine.video_batch.call_args.args[1], [
            dict(action="legacy", section_id=r["section_id"], item_id=r["item_id"]) for r in quizzes
        ])
        self.assertFalse(engine.started or engine.retried)

    def test_rescan_eligibility_and_quiz_only_clears_unrelated_actions(self):
        tab, engine = self.tab, self.engine
        old = snapshot()["pending"][-1]
        quiz = dict(old, item_id="fresh", task_type="quiz")
        rows = [*snapshot()["pending"], old, dict(old, item_id="unk", task_type="unknown"),
                dict(old, item_id="other", task_type="other"), dict(old, item_id=""),
                dict(old, item_id="doc", task_type="document"), dict(old, item_id="exam", task_type="exam"),
                dict(old, item_id="topic", task_type="discussion"), quiz]
        engine.video_update.emit(dict(scope="first", pending=rows, tasks=[*self.tasks, task("verify", "unknown")]))
        tab.ai_checks["discussion"].click()
        tab.btn_all.click()
        tab.tabs.setCurrentIndex(2)
        tab.btn_all.click()
        self.assertEqual(tab.btn_rescan.text(), "重新识别（3）")
        tab.set_external_busy(True)
        self.assertFalse(tab.btn_rescan.isEnabled())
        self.assertFalse(tab.btn_quizzes.isEnabled())
        tab.set_external_busy(False)
        tab.btn_quizzes.click()
        self.assertEqual(tab._checked, {("legacy", "s4", "fresh"), ("retry", "retry", "quiz", "pending"),
                                        ("retry", "disabled", "quiz", "off")})
        tab.ai_checks["quiz"].click()
        self.assertFalse(tab._checked)
        self.assertFalse(tab.btn_quizzes.isEnabled())
        self.assertTrue(tab.btn_rescan.isEnabled())
        tab.btn_rescan.click()
        self.assertEqual(engine.video_batch.call_args.args[1], [
            dict(action="rescan", section_id="s4", item_id=i) for i in ("quiz", "unk", "other")
        ])
        engine.video_ai_ready.assert_not_called()

    def test_mixed_batch_one_copy_per_task_and_cancelled_paper_omitted(self):
        tab, engine = self.tab, self.engine
        tab.tabs.setCurrentIndex(2)
        tab.btn_all.click()
        self.assertIn("逐项确认", tab.retry_tip.text())
        tab.tabs.setCurrentIndex(1)
        tab.btn_all.click()
        tab.check_muted.click()
        QTimer.singleShot(0, lambda: QApplication.activeModalWidget().reject())
        tab.btn_retry.click()
        engine.video_batch.assert_called_once_with(tab.selected_course,[
            dict(action="replay", section_id="s1", item_id="v1"),
            dict(action="legacy", section_id="s4", item_id="quiz"),
            dict(action="retry", type="quiz", state="pending", key="retry"),
            dict(action="verify", type="discussion", state="unknown", key="check"),
            dict(action="retry", type="quiz", state="off",key="disabled")], muted=False)
        self.assertFalse(engine.retried)
        self.assertFalse(tab.check_hidden.isChecked())
        self.assertFalse(tab._checked)
        self.assertFalse(tab.btn_retry.isEnabled())

    def test_bulk_confirmation_is_individual_and_rechecks_each_revision(self):
        tab, engine = self.tab, self.engine
        papers = [dict(paper(),key=str(i),revision="rev"+str(i)) for i in range(2)]
        engine.video_task_detail.side_effect = lambda course,key: papers[int(key)]
        engine.video_update.emit(dict(scope="first",tasks=papers,pending=[]))
        tab.tabs.setCurrentIndex(3)
        tab.btn_all.click()
        self.assertEqual(tab.btn_retry.text(), "逐份确认（2）")
        def first():
            dialog = QApplication.activeModalWidget()
            dialog.consent.click()
            dialog.submit.click()
            QTimer.singleShot(0, lambda: QApplication.activeModalWidget().reject())
        QTimer.singleShot(0, first)
        tab.btn_retry.click()
        _, requests = engine.video_batch.call_args.args
        self.assertEqual(len(requests),1)
        self.assertEqual(requests[0],dict(action="confirm", type="quiz",state="confirm",key="0",
                         revision="rev0",answers={q["id"]:q["answer"] for q in papers[0]["questions"]}))
        self.assertEqual(engine.video_task_detail.call_count, 2)
        engine.video_ai_ready.assert_not_called()

    def test_batch_switches_changed_or_account_stale(self):
        tab, engine = self.tab, self.engine
        tab.tabs.setCurrentIndex(2)
        tab.btn_all.click()
        tab.ai_checks["quiz"].click()
        self.assertEqual(len(tab._checked),2)
        self.assertTrue(all(k[0] in ("legacy","verify") for k in tab._checked))
        tab.ai_checks["quiz"].click()
        tab.tabs.setCurrentIndex(3)
        tab.btn_all.click()
        def change():
            dialog = QApplication.activeModalWidget()
            tab.course_combo.setCurrentIndex(1)
            dialog.consent.click()
            dialog.submit.click()
        QTimer.singleShot(0, change)
        tab.btn_retry.click()
        engine.video_batch.assert_not_called()

    def test_busy_stale_and_switched_class_cannot_act(self):
        tab, engine = self.tab, self.engine
        tab.set_external_busy(True)
        tab._task_buttons[0].click()
        engine.video_task_detail.assert_not_called()
        tab.set_external_busy(False)
        engine.video_task_detail.side_effect = None
        engine.video_task_detail.return_value = task("retry", "passed")
        tab._task_buttons[0].click()
        self.assertIn("变更", tab.hint.text())
        engine.video_task_detail.return_value = task("retry", "pending")

        def change():
            dialog = QApplication.activeModalWidget()
            tab.course_combo.setCurrentIndex(1)
            dialog.submit.click()

        QTimer.singleShot(0, change)
        tab._task_buttons[0].click()
        engine.video_task_action.assert_not_called()


if __name__ == "__main__":
    unittest.main()
