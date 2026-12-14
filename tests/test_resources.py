# -*- coding: utf-8 -*-
"""资源占用离线验收：无头 Chromium 跑一个离线作业页，逐秒采样进程树 CPU/内存。

验收标准：CPU < 20%（峰/均），内存尽量压在 ~300MB（Chromium 进程树 + Python 合计 RSS）。
分两阶段：静置(约5s) → 轻量活动(滚动/多次回填/重绘)，观察占用随时间变化。
"""
import os
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, ".")

import psutil
from playwright.sync_api import sync_playwright

from src.core.stealth import StealthPatch

PAGE_URI = "file:///" + os.path.abspath("tests/fixtures/sample_task.html").replace("\\", "/")
INTERVAL_S = 1.0
IDLE_S = 5.0
BUSY_S = 6.0


def block_non_document(route):
    if route.request.resource_type == "document":
        route.continue_()
    else:
        route.abort()


def snap_procs(py_main, cache):
    """收集当前进程树，按 pid 缓存 Process 对象（cpu_percent 需要同对象二次调用）。"""
    live = {}
    for entry in py_main.children(recursive=True):
        pid = entry.pid
        cache[pid] = cache.get(pid, entry)
        live[pid] = cache[pid]
    # 清理已退出的 pid
    for pid in list(cache):
        if pid not in live:
            del cache[pid]
    return live.values()


def measure(procs):
    rss = 0
    cpu = 0.0
    for pr in procs:
        try:
            rss += pr.memory_info().rss
            cpu += pr.cpu_percent(interval=None)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return rss, cpu


def main():
    sp = StealthPatch()
    py_main = psutil.Process()
    cache = {}

    def mb(b):
        return b / 1024 / 1024

    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, args=sp.browser_args())
        ctx = browser.new_context(**sp.new_context_kwargs())
        page = ctx.new_page()
        sp.apply_init_script(page)
        page.route("**/*", block_non_document)
        page.goto(PAGE_URI, wait_until="domcontentloaded")
        page.wait_for_timeout(1500)

        # 首次采样（初始化 cpu_percent 计时基准）
        procs = list(snap_procs(py_main, cache))
        rss, _ = measure(procs)
        time.sleep(INTERVAL_S)

        header_printed = False
        rows = []

        def sample(label):
            procs = list(snap_procs(py_main, cache))
            rss, cpu = measure(procs)
            rows.append((label, mb(rss), cpu))
            print(f"  {label:<12} RSS={mb(rss):7.1f} MB   CPU={cpu:5.1f}%")
            return rss, cpu

        # 阶段1：静置
        print("=== 阶段1：静置（页面已加载，无操作）===")
        for i in range(1, int(IDLE_S / INTERVAL_S) + 1):
            sample(f"t={i}s 空闲")

        # 阶段2：轻量活动
        print("=== 阶段2：轻量活动（滚动 + 反复回填 + 重绘）===")
        for i in range(1, int(BUSY_S / INTERVAL_S) + 1):
            page.evaluate("""() => {
                window.scrollTo(0, (window.scrollY + 200) % document.body.scrollHeight);
                const ta = document.getElementById('answer900000');
                if (ta) ta.value = '邻接表测试填空...' + document.body.scrollHeight;
            }""")
            sample(f"t={i}s 活跃")

        browser.close()

    print()
    rss_vals = [r[1] for r in rows]
    cpu_vals = [r[2] for r in rows]
    peak_rss = max(rss_vals)
    avg_rss = sum(rss_vals) / len(rss_vals)
    peak_cpu = max(cpu_vals)
    avg_cpu = sum(cpu_vals) / len(cpu_vals)

    print("=== 汇总 ===")
    print(f"RSS: 峰值 {peak_rss:.1f} MB / 平均 {avg_rss:.1f} MB   (目标 ~300MB)")
    print(f"CPU: 峰值 {peak_cpu:.1f}% / 平均 {avg_cpu:.1f}%   (目标 <20%)")
    ok_rss = peak_rss < 400
    ok_cpu = peak_cpu < 20.0
    print(f"判定: RSS {'✅' if ok_rss else '⚠️ 超400MB'} | CPU {'✅' if ok_cpu else '❌'}")


if __name__ == "__main__":
    main()
