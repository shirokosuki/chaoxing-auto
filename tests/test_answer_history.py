"""答案历史离线回归。测试只使用内存数据库、模型替身和模拟剪贴板。"""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication

from src.core.fetcher import Question
from src.db.db import Database
from src.llm.base import LLMConfig
from src.llm.review_answer import AnswerReviewer
from src.ui.widgets.answer_history import AnswerHistoryDialog


class AnswerHistoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.db = Database(":memory:")
        self.addCleanup(self.db.close)
        self.q = Question("q", "单选题", "0", "<b>题干</b>", ["A. 一", "B. 二"])

    def dialog(self):
        dialog = AnswerHistoryDialog(self.db)
        self.addCleanup(dialog.close)
        return dialog

    def test_newest_first_including_legacy_rows_and_no_automatic_reuse(self):
        self.db.save_answer(Question("legacy", stem="旧题"), "旧答案")
        provider = Mock(config=LLMConfig(provider="fake", model="ModelX"))
        provider.chat.side_effect = ["A", "B"]
        review = AnswerReviewer(provider, db=self.db)
        review.answer_and_cache([self.q, self.q])
        self.assertEqual(2, provider.chat.call_count)
        self.assertEqual(1, len(self.db.list_questions()))
        rows = self.db.list_answer_history()
        self.assertEqual(["B", "A", "旧答案"], [r["answer"] for r in rows])
        self.assertEqual(self.q.stem, rows[0]["stem"])
        self.assertIsNone(rows[2]["stem"])
        dlg = self.dialog()
        self.assertEqual(3, dlg.table.rowCount())
        self.assertEqual("B", dlg.answer.toPlainText())
        self.assertIn(self.q.stem, dlg.question.toPlainText())
        self.assertIn("B. 二", dlg.question.toPlainText())
        self.assertEqual("ModelX", dlg.table.item(0, 1).text())
        self.assertTrue(dlg.table.item(0, 2).text())
        dlg.table.setCurrentCell(2, 0)
        self.assertEqual("旧答案", dlg.answer.toPlainText())
        self.assertIn("没有", dlg.question.toPlainText())

    def test_plain_text_selection_and_copy(self):
        text = '<img src="https://example.invalid/test">\n第二行'
        self.db.save_answer(self.q, text)
        dlg = self.dialog()
        dlg.answer.selectAll()
        self.assertTrue(dlg.answer.textCursor().hasSelection())
        self.assertEqual(text, dlg.answer.toPlainText())
        with patch.object(QApplication, "clipboard") as clipboard:
            dlg.copy_button.click()
            clipboard.return_value.setText.assert_called_once_with(text)

    def test_search_pagination_and_no_results(self):
        dlg = self.dialog()
        self.assertFalse(dlg.copy_button.isEnabled())
        self.db.upsert_question(self.q)
        self.db.save_answer(self.q, "100%_true", "provider", "ModelZ")
        for i in range(dlg.PAGE_SIZE):
            self.db.save_answer(self.q, f"答案{i}")
        dlg.reload()
        self.assertEqual(dlg.PAGE_SIZE, dlg.table.rowCount())
        dlg.next_page.click()
        self.assertEqual(1, dlg.table.rowCount())
        self.assertFalse(dlg.next_page.isEnabled())
        self.assertEqual("100%_true", dlg.answer.toPlainText())
        dlg.previous.click()
        self.assertFalse(dlg.previous.isEnabled())
        for query in ("%_", "modelz"):
            dlg.search.setText(query)
            dlg.reload()
            self.assertEqual(1, dlg.table.rowCount())
            self.assertEqual("100%_true", dlg.answer.toPlainText())
        dlg.search.setText("题干")
        dlg.reload()
        self.assertTrue(dlg.next_page.isEnabled())
        dlg.search.setText("其他题目")
        dlg.reload()
        self.assertEqual(0, dlg.table.rowCount())
        self.assertFalse(dlg.copy_button.isEnabled())
        self.assertFalse(dlg.answer.toPlainText())


if __name__ == "__main__":
    unittest.main()
