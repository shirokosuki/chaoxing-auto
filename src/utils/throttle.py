# -*- coding: utf-8 -*-
"""随机延时与限速：模拟真人操作节奏，降低被反爬识别的概率。

用法：
    t = Throttle(0.5, 2.0)      # 每次操作前 t.sleep()
    t2 = t.range(1.0, 3.0)      # 派生一个不同区间的限速器
    t3 = Throttle(enabled=False)  # 测试/调试：不走延时
"""
from __future__ import annotations

import random
import time


class Throttle:
    def __init__(self, min_delay: float = 0.5, max_delay: float = 2.0,
                 enabled: bool = True, rng=random):
        self.min_delay = float(min_delay)
        self.max_delay = float(max_delay)
        self.enabled = enabled
        self._rng = rng

    def _pick_delay(self) -> float:
        """计算本次延时（不真正阻塞），便于测试。"""
        if not self.enabled:
            return 0.0
        if self.min_delay >= self.max_delay:
            return self.min_delay
        return self._rng.uniform(self.min_delay, self.max_delay)

    def sleep(self) -> float:
        """阻塞一段随机时间，返回实际睡了的秒数。"""
        d = self._pick_delay()
        if d > 0:
            time.sleep(d)
        return d

    def range(self, min_delay: float, max_delay: float,
              enabled: bool = True) -> "Throttle":
        """派生一个新的限速器（共享随机源）。"""
        return Throttle(min_delay, max_delay, enabled, self._rng)

    def __repr__(self) -> str:
        return f"Throttle({self.min_delay}, {self.max_delay}, enabled={self.enabled})"
