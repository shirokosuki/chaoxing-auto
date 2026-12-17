"""普通作业的选项映射与模型提示，完全离线。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.answerer import Answerer
from src.core.choice_answers import parse_choice
from src.core.fetcher import Question


class ChoiceAnswers(unittest.TestCase):
    def test_letters_and_separators(self):
        opts = ["甲", "乙", "丙", "丁"]
        for answer in ("B", "答案选B", "正确答案是：ｂ。", "Answer: **B**"):
            self.assertEqual(parse_choice(answer, opts, "0"), {1})
        for answer in ("ACD", "a，Ｃ、D", "选择：D | A; C", "C\nD A", "0,2,3"):
            self.assertEqual(parse_choice(answer, opts, "1"), {0, 2, 3})
        self.assertEqual(parse_choice("F", [""] * 6, "0"), {5})
        self.assertEqual(parse_choice("AC", ["P", "AC", "Q", "R"], "1"), {0, 2})
        self.assertEqual(parse_choice("A、C", ["C", "B", "A"], "1"), {0, 2})

    def test_text_matches_the_entire_option(self):
        opts = ["Only 1,200 books.", "Exactly 4,500 books.", "Exactly 6,000 books."]
        for answer in ("Exactly 4,500 books.", "B. Exactly 4,500 books.", "答案：Exactly 4,500 books"):
            self.assertEqual(parse_choice(answer, opts, "0"), {1})
        self.assertEqual(parse_choice("1", ["1", "2"], "0"), {0})
        self.assertEqual(parse_choice("2,4", ["2", "3", "4", "5"], "1"), {0, 2})
        self.assertEqual(parse_choice("甲、丙", ["甲", "乙", "丙"], "1"), {0, 2})
        self.assertEqual(parse_choice("0", ["甲", "乙"], "0"), {0})
        with self.assertRaises(ValueError):
            parse_choice("甲", ["甲", "甲", "乙"], "0")

    def test_judgment_follows_page_order(self):
        for answer in ("正确", "true", "T", "√", "B"):
            self.assertEqual(parse_choice(answer, ["错", "对"], "3"), {1})
        for answer in ("错误", "false", "F", "×", "A"):
            self.assertEqual(parse_choice(answer, ["False", "True"], "3"), {0})
        self.assertEqual(parse_choice("错", ["正确", "错误"], "3"), {1})
        with self.assertRaises(ValueError):
            parse_choice("正确", ["", ""], "3")

    def test_no_partial_or_guessed_answers(self):
        opts = ["甲", "乙", "丙"]
        for answer in ("", "答案：", "A或B", "A1", "A,D", "AA", "A. 乙", "B because 1+1=2",
                       "More than 2 books.", "我认为是第三项 2", "0,3", "2.5", "-1"):
            with self.subTest(answer=answer), self.assertRaises(ValueError):
                parse_choice(answer, opts, "1")
        for code in ("0", "3"):
            with self.assertRaises(ValueError):
                parse_choice("AB", opts[:2], code)

    def test_prompt_keeps_stem_and_option_order(self):
        q = Question("1", "判断题", "3", "A claim.", ["错", "对"])
        prompt = Answerer(None).build_prompt(q)
        self.assertIn("判断题", prompt)
        self.assertIn("A claim.", prompt)
        self.assertLess(prompt.index("A. 错"), prompt.index("B. 对"))
        self.assertNotIn("选项", Answerer(None).build_prompt(Question("2", "简答题", "4", "写一段话")))


if __name__ == "__main__":
    unittest.main()
