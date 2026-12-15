# -*- coding: utf-8 -*-
"""Phase 2.7 验收：答案回填（简答/单选/多选/填空）+ 保存/提交按钮定位（离线，不真提交）。"""
import os
import sys
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from playwright.sync_api import sync_playwright

from src.core.fetcher import Question, QuestionFetcher
from src.core.submitter import Submitter

PASS = []
FAIL = []


def check(c, m):
    (PASS if c else FAIL).append(m)
    print(f"  [{'PASS' if c else 'FAIL'}] {m}")


def block_non_document(route):
    if route.request.resource_type == "document" and route.request.url.startswith("file:"):
        route.continue_()
    else:
        route.abort()


def main():
    html_uri = (Path(__file__).parent / "fixtures/sample_task.html").as_uri()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(offline=True, service_workers="block")
        page.route("**/*", block_non_document)
        page.goto(html_uri, wait_until="domcontentloaded", timeout=30000)

        # 1) 解析题
        questions = QuestionFetcher().parse(page)
        check(len(questions) == 1, f"解析出 1 道题 (实际 {len(questions)})")

        s = Submitter()

        # 2) 回填简答题（离线：UE 未加载 -> 直接写 textarea.value）
        q = questions[0]
        ans = "邻接表: a->b,c; b->a,c,d; c->a,b; d->b | 最小生成树: (a,c),(c,b),(b,d)"
        n = s.fill(page, questions, {q.id: ans})
        check(n == 1, f"回填简答题成功 (filled={n})")
        val = page.evaluate("document.getElementById('answer900000').value")
        check(val == ans, f"textarea.value == 答案 (len={len(val)})")

        # 3) 注入 单选/多选/填空 各一题（纯 DOM，无网络）
        page.evaluate("""() => {
            function mkQ(id, code, name) {
                var d = document.createElement('div');
                d.className = 'questionLi';
                d.id = 'question' + id;
                d.setAttribute('data', id);
                d.setAttribute('typename', name);
                d.innerHTML = '<h3 class="mark_name">' + name + '</h3>' +
                    '<input type="hidden" id="answertype' + id + '" value="' + code + '">';
                document.body.appendChild(d);
                return d;
            }
            function addIn(d, type, name) {
                var inp = document.createElement('input');
                inp.type = type;
                if (name) { inp.name = name; }
                d.appendChild(inp);
            }
            var a = mkQ('900001', '0', '单选题');
            addIn(a, 'radio', 'g900001'); addIn(a, 'radio', 'g900001'); addIn(a, 'radio', 'g900001');
            var b = mkQ('900002', '1', '多选题');
            addIn(b, 'checkbox', 'g900002'); addIn(b, 'checkbox', 'g900002');
            addIn(b, 'checkbox', 'g900002'); addIn(b, 'checkbox', 'g900002');
            var c = mkQ('900003', '2', '填空题');
            addIn(c, 'text', ''); addIn(c, 'text', ''); addIn(c, 'text', '');
        }""")

        qsingle = Question("900001", "单选题", "0", "单选", ["甲", "乙", "丙"])
        qmulti = Question("900002", "多选题", "1", "多选", ["甲", "乙", "丙", "丁"])
        qblank = Question("900003", "填空题", "2", "填空", [])

        checked = "() => { var b = document.getElementById('%s'); var out = []; b.querySelectorAll('input[type=radio],input[type=checkbox]').forEach(function(x){ out.push(x.checked); }); return out; }"

        check(s.fill(page, [qsingle], {"900001": "B"}) == 1, "单选回填 OK")
        c1 = page.evaluate(checked % "question900001")
        check(c1 == [False, True, False], f"单选勾选 B {c1}")

        check(s.fill(page, [qmulti], {"900002": "ACD"}) == 1, "多选回填 OK")
        c2 = page.evaluate(checked % "question900002")
        check(c2 == [True, False, True, True], f"多选勾选 ACD {c2}")

        check(s.fill(page, [qblank], {"900003": "X|Y|Z"}) == 1, "填空回填 OK")
        bv = page.evaluate("() => { var b = document.getElementById('question900003'); var out = []; b.querySelectorAll('input[type=text]').forEach(function(x){ out.push(x.value); }); return out; }")
        check(bv == ["X", "Y", "Z"], f"填空三格 = X/Y/Z {bv}")

        # 4) 保存/提交按钮定位（不点击，避免离线 POST）
        check(page.query_selector("a[onclick*='saveWork']") is not None, "存在「暂时保存」按钮")
        check(page.query_selector("a[onclick*='submitValidate']") is not None, "存在「提交」按钮")

        # 5) 判断/字母映射（纯逻辑）
        check(Submitter._parse_indices("对") == {0} and Submitter._parse_indices("错") == {1}, "判断 对→{0} 错→{1}")
        check(Submitter._parse_indices("ABD") == {0, 1, 3}, "多字母 ABD → {0,1,3}")
        check(Submitter._parse_indices("答案选B") == {1}, "兜底抠字母「答案选B」→ {1}")
        check(Submitter._to_html("a" + chr(10) + "b") == "<p>a</p><p>b</p>", "_to_html 换行分段")

        browser.close()

    print(f"\n结果: {len(PASS)} 通过, {len(FAIL)} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
