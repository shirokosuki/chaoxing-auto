"""离线验证模型答案的公式分段。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.core.latex import split_latex


class LatexTests(unittest.TestCase):
    def test_order_and_punctuation(self):
        relation = r"1\prec2,\ 1\prec3,\ 4\prec2,\ 4\prec3"
        answer = "(a) \\(" + relation + "\\);\r\n(b) \\[x+y\\]，故 $x=1$。"
        self.assertEqual(split_latex(answer), [
            ("text", "(a) "), ("math", relation), ("text", ";\r\n(b) "),
            ("math", "x+y"), ("text", "，故 "), ("math", "x=1"), ("text", "。"),
        ])

    def test_display_formula_keeps_internal_lines(self):
        formula = "\\begin{aligned}\na&=b\\\\\nc&=d\n\\end{aligned}"
        for left, right in (("$$", "$$"), (r"\[", r"\]")):
            answer = f"解得\n{left}\n{formula}\n{right}\n所以成立。"
            self.assertEqual(split_latex(answer), [
                ("text", "解得\n"), ("math", formula), ("text", "\n所以成立。")])

    def test_adjacent_delimiters(self):
        self.assertEqual(split_latex(r"\(x\)\[y\]$z$$a$"), [
            ("math", "x"), ("math", "y"), ("math", "z"), ("math", "a")])
        self.assertEqual(split_latex("$ 2 + 1 $等于 $3$"), [
            ("math", "2 + 1"), ("text", "等于 "), ("math", "3")])

    def test_currency_and_escaped_delimiters(self):
        for source in (
            "单价 $5，总计 $10。", r"售价 \$5.99，原价 \$12", r"\$x\$",
            "Save $3.50 or $10 today", r"\\(x\\) 和 \\[y\\]",
        ):
            self.assertEqual(split_latex(source), [("text", source)])
        self.assertEqual(split_latex("原价 $10，现价 $5。$x^2$"), [
            ("text", "原价 $10，现价 $5。"), ("math", "x^2")])
        self.assertEqual(split_latex(r"$x+\text{\$5}$"), [("math", r"x+\text{\$5}")])

    def test_math_fences_and_inner_wrappers(self):
        for lang, marker, formula in [
            ("LaTeX", "```", r"\frac{a}{b}"),
            ("math", "~~~", r"\[\frac{a}{b}\]"),
            ("tex", "````", "$$\n\\frac{a}{b}\n$$"),
        ]:
            answer = f"计算\r\n{marker}{lang}\r\n{formula}\r\n{marker}\r\n完成"
            self.assertEqual(split_latex(answer), [
                ("text", "计算\r\n"), ("math", r"\frac{a}{b}"), ("text", "\r\n完成")])

    def test_no_math_in_code(self):
        for code in (
            r"`\(x\)`", "`` $x$ and `tick` ``", "<code>$x$</code>",
            "```python\ns = '$x$'\n\\sqrt{x}\n```", "~~~\n$y$\n~~~",
            "<pre class='code'>\n\\frac{a}{b}\n</pre>",
        ):
            self.assertEqual(split_latex(code + "\n$y$"), [("text", code + "\n"), ("math", "y")])

    def test_unpaired_delimiters_and_empty_math(self):
        for answer in (r"说明 \(x", r"\[x\)", "$x", "$$x$", r"\(\)", "$ $",
                       "```math\n$unfinished$", r"`unclosed $x$", "未完 $x\n第二行 $5"):
            self.assertEqual(split_latex(answer), [("text", answer)])
        self.assertEqual(split_latex(r"\(残缺，另有 \(x\)"), [("text", r"\(残缺，另有 "), ("math", "x")])

    def test_standalone_commands_only(self):
        source = "表达式：\n  \\frac{a}{b}；\r\nx=\\sqrt{2}。\n1\\prec2\n结束"
        self.assertEqual(split_latex(source), [
            ("text", "表达式：\n  "), ("math", r"\frac{a}{b}"), ("text", "；\r\n"),
            ("math", r"x=\sqrt{2}"), ("text", "。\n"), ("math", r"1\prec2"), ("text", "\n结束")])
        self.assertEqual(split_latex(r"\sum_{i=1}^n i"), [("math", r"\sum_{i=1}^n i")])

    def test_ordinary_text_preserved(self):
        self.assertEqual(split_latex(""), [])
        for answer in (
            "A", "第一行。\n\n第二行。\r\n", "x=1，y=2", "1 + 1 = 2", r"C:\alpha\bar",
            r"普通句子 \frac{a}{b} 不自动分段。", r"Use \sqrt{x} for roots.",
            r"\\frac{a}{b}", r"\frac{x}{y", r"\notacommand{a}", "  ",
        ):
            self.assertEqual(split_latex(answer), [("text", answer)])


if __name__ == "__main__":
    unittest.main()
