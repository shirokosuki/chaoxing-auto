# -*- coding: utf-8 -*-
"""Phase 10 反检测在线实测：访问 bot.sannysoft.com，核对各项检测能否识破自动化。

仅访问 bot.sannysoft.com，不涉及任何真实账号 / 学习通操作。
用法：python scripts/bot_check.py   （可选 --shot 保存全页截图）
"""
import argparse
import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))

from playwright.sync_api import sync_playwright  # noqa: E402

from src.core.stealth import StealthPatch  # noqa: E402

URL = "https://bot.sannysoft.com/"

# bot.sannysoft.com 结果行：key -> 期望关键字（出现即算安全）
# 该站表格第二列给出 "missing (passed)" / "present (failed)" 之类结论。
CRITICAL_ROWS = {
    "WebDriver": "passed",
    "User Agent": None,          # 单独校验不含 Headless
    "Chrome": "present",         # window.chrome 应存在
    "Permissions": "passed",
    "Plugins": "0",              # 期望字符串里不要出现 "0"（plugins.length>0）
    "Languages": None,
    "WebGL Vendor": None,
    "WebGL Renderer": None,
    "Connection": None,
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shot", action="store_true", help="保存全页截图 bot_sannysoft.png")
    ap.add_argument("--headed", action="store_true", help="有头模式（本机有桌面时更接近真实环境）")
    args = ap.parse_args()

    sp = StealthPatch()
    fails: list[str] = []
    report: list[str] = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not args.headed, args=sp.browser_args())
        ctx = browser.new_context(**sp.new_context_kwargs())
        page = ctx.new_page()
        sp.apply_init_script(page)

        print(f"访问 {URL} ...")
        page.goto(URL, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_selector("table", timeout=30000)
        page.wait_for_timeout(7000)  # 等 WebGL/权限等异步检测跑完

        # 1) 抓取站点自身的结果表
        rows = page.evaluate(
            """() => {
                const out = [];
                document.querySelectorAll('table tr').forEach(tr => {
                    const cells = Array.from(tr.querySelectorAll('td'))
                        .map(td => (td.textContent || '').trim())
                        .filter(Boolean);
                    if (cells.length) out.push(cells);
                });
                return out;
            }"""
        )

        print("\n===== bot.sannysoft.com 结果表 =====")
        for cells in rows:
            print("  " + " | ".join(cells))
            report.append(" | ".join(cells))

        # 2) 关键特征的直接判定（与站点结论互相印证）
        vals = page.evaluate(
            """() => {
                const gl = (() => {
                    try {
                        const c = document.createElement('canvas');
                        const g = c.getContext('webgl');
                        if (!g) return {ok:false};
                        const e = g.getExtension('WEBGL_debug_renderer_info');
                        return {ok:true,
                            vendor: e ? g.getParameter(e.UNMASKED_VENDOR_WEBGL) : g.getParameter(g.VENDOR),
                            renderer: e ? g.getParameter(e.UNMASKED_RENDERER_WEBGL) : g.getParameter(g.RENDERER)};
                    } catch (err) { return {ok:false}; }
                })();
                return {
                    webdriver: navigator.webdriver,
                    ua: navigator.userAgent,
                    plugins_len: navigator.plugins.length,
                    chrome_runtime: !!(window.chrome && window.chrome.runtime),
                    languages: JSON.stringify(navigator.languages),
                    webgl: gl,
                };
            }"""
        )

        print("\n===== 直接判定 =====")
        def verdict(name, ok, detail=""):
            mark = "PASS" if ok else "FAIL"
            if not ok:
                fails.append(name)
            print(f"  [{mark}] {name}" + (f"  ({detail})" if detail else ""))

        verdict("navigator.webdriver 未暴露", vals["webdriver"] in (None, False), repr(vals["webdriver"]))
        verdict("UA 不含 HeadlessChrome", "HeadlessChrome" not in vals["ua"], vals["ua"])
        verdict("window.chrome.runtime 存在", vals["chrome_runtime"])
        verdict("navigator.plugins.length > 0", vals["plugins_len"] > 0, f"length={vals['plugins_len']}")
        verdict("languages 为 zh-CN 系", "zh-CN" in vals["languages"], vals["languages"])
        verdict("WebGL vendor 非 SwiftShader", vals["webgl"]["ok"] and "SwiftShader" not in vals["webgl"].get("vendor", ""),
                vals["webgl"].get("vendor"))
        verdict("WebGL renderer 非 SwiftShader", vals["webgl"]["ok"] and "SwiftShader" not in vals["webgl"].get("renderer", ""),
                vals["webgl"].get("renderer"))

        if args.shot:
            page.screenshot(path="bot_sannysoft.png", full_page=True)
            print("\n已保存全页截图: bot_sannysoft.png")

        browser.close()

    print()
    if fails:
        print(f"结论：{len(fails)} 项未通过 -> {fails}")
        sys.exit(1)
    print("结论：全部通过（bot.sannysoft.com 未识破自动化）")


if __name__ == "__main__":
    main()
