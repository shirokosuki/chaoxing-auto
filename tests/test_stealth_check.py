# -*- coding: utf-8 -*-
"""反检测离线自检：无头 Chromium 实际读取可检测特征，逐项核对（不联网、不提交）。"""
import sys
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, ".")
from playwright.sync_api import sync_playwright
from src.core.stealth import StealthPatch
from src.utils.constants import CHROME_UA

sp = StealthPatch()
fails = []

def check(name, ok, detail=""):
    mark = "PASS" if ok else "FAIL"
    if not ok:
        fails.append(name)
    print(f"  [{mark}] {name}" + (f"  ({detail})" if detail else ""))

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True, args=sp.browser_args())
    ctx = browser.new_context(**sp.new_context_kwargs())
    page = ctx.new_page()
    sp.apply_init_script(page)
    page.goto("about:blank")

    r = page.evaluate("""() => {
        const out = {
          webdriver: navigator.webdriver,
          ua: navigator.userAgent,
          languages: JSON.stringify(navigator.languages),
          plugins_len: navigator.plugins.length,
          plugins_has_pdf: Array.from({length: navigator.plugins.length}, (_,i) => navigator.plugins[i] && navigator.plugins[i].name).some(n => n && n.toLowerCase().includes('pdf')),
          chrome_runtime: !!(window.chrome && window.chrome.runtime),
          outerW: window.outerWidth,
          outerH: window.outerHeight,
          innerW: window.innerWidth,
          innerH: window.innerHeight,
        };
        return out;
    }""")

    # bot.sannysoft.com 实际门禁条件（本脚本原地复刻 _.has / instanceof / toString 判定）
    gate = page.evaluate("""() => {
        const ownWebdriver = Object.prototype.hasOwnProperty.call(navigator, 'webdriver');
        let pluginsOk = true;
        try {
            pluginsOk = (navigator.plugins instanceof PluginArray)
                && navigator.plugins.length > 0
                && Object.prototype.toString.call(navigator.plugins[0]) === '[object Plugin]';
        } catch (e) { pluginsOk = false; }
        return {
            webdriver_own: ownWebdriver,
            webdriver_value: navigator.webdriver,
            plugins_is_parray: pluginsOk,
            plugins0_tostring: Object.prototype.toString.call(navigator.plugins[0]),
            notif_permission: Notification.permission,
        };
    }""")

    print("=== 反检测离线自检结果 ===")
    # webdriver：--disable-blink-features 后基线为 false（非 undefined），故断言「非真」。
    check("navigator.webdriver 非 true (false/undefined)", r["webdriver"] in (None, False), f"实际={r['webdriver']!r}")
    check("UA 不含 HeadlessChrome", "HeadlessChrome" not in r["ua"], r["ua"])
    check("UA == 预设 CHROME_UA", r["ua"] == CHROME_UA)
    check("languages 含 zh-CN", "zh-CN" in r["languages"])
    check("plugins.length > 0", r["plugins_len"] > 0, f"实际={r['plugins_len']}")
    check("plugins 含 PDF Viewer", r["plugins_has_pdf"], f"实际 length={r['plugins_len']}")
    check("window.chrome.runtime 存在", r["chrome_runtime"])
    check("outerWidth == innerWidth (非0)", r["outerW"] == r["innerW"] and r["innerW"] > 0,
          f"outer={r['outerW']}, inner={r['innerW']}")
    check("outerHeight == innerHeight (非0)", r["outerH"] == r["innerH"] and r["innerH"] > 0,
          f"outer={r['outerH']}, inner={r['innerH']}")

    # —— bot.sannysoft 原样门禁 ——
    check("webdriver 无实例自有属性 (_.has=伪)",
          gate["webdriver_own"] is False, f"own={gate['webdriver_own']}")
    check("plugins instanceof PluginArray 且 [0].toString()=='[object Plugin]'",
          gate["plugins_is_parray"] is True, f"tostr={gate['plugins0_tostring']!r}")
    check("Notification.permission != 'denied'",
          gate["notif_permission"] != "denied", f"perm={gate['notif_permission']!r}")

    try:
        gl = page.evaluate("""() => {
            const c = document.createElement('canvas');
            const gl = c.getContext('webgl');
            if (!gl) return null;
            const ext = gl.getExtension('WEBGL_debug_renderer_info');
            const dbg = ext ? gl.getParameter(ext.UNMASKED_VENDOR_WEBGL) : gl.getParameter(gl.VENDOR);
            const rnd = ext ? gl.getParameter(ext.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER);
            return {vendor: dbg, renderer: rnd};
        }""")
        if gl is None:
            check("WebGL 可读 vendor/renderer", False, "context 为 null")
        else:
            check("WebGL vendor 非 SwiftShader", "SwiftShader" not in str(gl["vendor"]), f"vendor={gl['vendor']!r}")
            check("WebGL renderer 非 SwiftShader", "SwiftShader" not in str(gl["renderer"]), f"renderer={gl['renderer']!r}")
    except Exception as e:  # noqa: BLE001
        check("WebGL 检查无异常", False, repr(e))

    browser.close()

print()
if fails:
    print(f"结果: {len(fails)} 项未通过 -> {fails}")
    sys.exit(1)
print("结果: 全部通过（离网反检测特征自检）")
