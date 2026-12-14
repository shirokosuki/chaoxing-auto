# -*- coding: utf-8 -*-
"""Phase 7 测试：throttle 限速 / stealth 反检测 / tray 运行态 / engine 集成。"""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtWidgets import QApplication

from src.core.engine import AutomationEngine
from src.core.state import EngineState
from src.core.stealth import STEALTH_JS, StealthPatch
from src.ui.tray import APP_TITLE, TrayIcon
from src.utils.constants import CHROME_UA
from src.utils.throttle import Throttle

app = QApplication.instance() or QApplication([])

checks = []
def check(name, cond):
    checks.append((name, bool(cond)))


class FixedRng:
    def uniform(self, a, b):
        return (a + b) / 2.0


# 1. throttle
thr = Throttle(enabled=False)
check("throttle disabled _pick_delay=0", thr._pick_delay() == 0.0)
check("throttle disabled sleep=0", thr.sleep() == 0.0)
thr2 = Throttle(1.0, 3.0, rng=FixedRng())
check("throttle 固定 rng 取中点 2.0", thr2._pick_delay() == 2.0)
check("throttle min>=max 取 min", Throttle(2.0, 2.0). _pick_delay() == 2.0)
r = thr2.range(4.0, 6.0)
check("throttle.range 派生新区间", (r.min_delay, r.max_delay) == (4.0, 6.0))

# 2. stealth
sp = StealthPatch()
check("stealth UA 真实", sp.new_context_kwargs()["user_agent"] == CHROME_UA)
check("stealth args 含 AutomationControlled",
      "--disable-blink-features=AutomationControlled" in sp.browser_args())
check("STEALTH_JS 不 patch webdriver（交给 AutomationControlled）", "webdriver" not in STEALTH_JS)
check("stealth new_context_kwargs 可覆盖", sp.new_context_kwargs(viewport={"w": 1})["viewport"] == {"w": 1})


class FakePage:
    def __init__(self):
        self.scripts = []
    def add_init_script(self, s):
        self.scripts.append(s)


fp = FakePage()
sp.apply_init_script(fp)
check("stealth apply_init_script 调用 page", fp.scripts == [STEALTH_JS])

# 3. tray 运行态 tooltip
class FakeWindow:
    def showNormal(self): pass
    def raise_(self): pass
    def activateWindow(self): pass


tray = TrayIcon(window=FakeWindow())
check("tray 默认 tooltip", tray.toolTip() == APP_TITLE)
tray.update_state("answering", {})
check("tray 运行态 tooltip 含 生成答案", "生成答案" in tray.toolTip())

# 4. engine 集成（throttle/stealth 注入 + 状态机）
eng = AutomationEngine(throttle=Throttle(enabled=False))
check("engine.throttle 为 Throttle", isinstance(eng.throttle, Throttle))
check("engine.stealth 为 StealthPatch", isinstance(eng.stealth, StealthPatch))
check("engine 初始 idle", eng.state is EngineState.IDLE)
got = []
eng.state_changed.connect(lambda name, ctx: got.append(name))
eng.pause()
check("engine pause→paused", eng.state is EngineState.PAUSED and got[-1] == "paused")
eng.resume()
check("engine resume→idle", eng.state is EngineState.IDLE)
check("engine._delay 返回 0", eng._delay() == 0.0)

# 汇总
failed = [n for n, ok in checks if not ok]
for n, ok in checks:
    print(("PASS " if ok else "FAIL ") + n)
print(f"--- {len(checks) - len(failed)}/{len(checks)} passed ---")
sys.exit(1 if failed else 0)
