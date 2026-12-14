# -*- coding: utf-8 -*-
"""Phase 3.4 验收：配置持久化（重启后保留）。"""
import os
import sys
import tempfile
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.config.manager import ConfigManager

PASS = []
FAIL = []


def check(c, m):
    (PASS if c else FAIL).append(m)
    print(f"  [{'PASS' if c else 'FAIL'}] {m}")


def main():
    tmp = Path(tempfile.gettempdir()) / "chaoxing_config_test.json"
    try:
        if tmp.exists():
            tmp.unlink()
        cm = ConfigManager(str(tmp))
        s = cm.settings
        s.llm.provider = "deepseek"
        s.llm.model = "deepseek-chat"
        s.llm.temperature = 0.7
        s.schedule.enabled = True
        s.schedule.interval_minutes = 45
        cm.save()
        check(tmp.exists(), "配置文件已写入")

        # 模拟"重启"：新建 manager 重新加载
        cm2 = ConfigManager(str(tmp))
        s2 = cm2.load()
        check(s2.llm.provider == "deepseek", f"provider 保留 ({s2.llm.provider})")
        check(s2.llm.model == "deepseek-chat", f"model 保留 ({s2.llm.model})")
        check(abs(s2.llm.temperature - 0.7) < 1e-9, f"temperature 保留 ({s2.llm.temperature})")
        check(s2.schedule.enabled is True, "schedule.enabled 保留")
        check(s2.schedule.interval_minutes == 45, f"interval 保留 ({s2.schedule.interval_minutes})")

        # 字段校验
        try:
            from src.config.models import Settings
            Settings(llm={"temperature": "abc"})
            check(False, "Pydantic 应拒绝非法字段")
        except Exception:
            check(True, "Pydantic 字段校验生效（非法 temperature 被拒）")

        print(f"\n结果: {len(PASS)} 通过, {len(FAIL)} 失败")
        return 1 if FAIL else 0
    finally:
        if tmp.exists():
            tmp.unlink()


if __name__ == "__main__":
    sys.exit(main())
