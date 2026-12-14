# -*- coding: utf-8 -*-
"""离线单测：LLM 请求重试（超时/5xx/429 退避重试，4xx 立即抛，超上限抛 RuntimeError）。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import requests
import src.llm.base as base_mod
from src.llm.base import LLMConfig, OpenAICompatProvider

PASS, FAIL = [], []


def check(c, m):
    (PASS if c else FAIL).append(m)
    print(f"  [{'PASS' if c else 'FAIL'}] {m}")


def ok_resp(content="HELLO"):
    r = requests.Response()
    r.status_code = 200
    r._content = json.dumps({"choices": [{"message": {"content": content}}]}).encode("utf-8")
    return r


def err_resp(status):
    r = requests.Response()
    r.status_code = status
    r._content = b'{"error":"x"}'
    return r


def make_provider(extra):
    cfg = LLMConfig(provider="deepseek", api_key="sk-test", base_url="https://x.test/v1",
                    model="deepseek-flash", extra=extra)
    return OpenAICompatProvider(cfg)


def patch_post(fn):
    orig = base_mod.requests.post
    base_mod.requests.post = fn
    return orig


def test_retry_then_success():
    calls = {"n": 0}

    def fake_post(url, headers=None, json=None, timeout=None):
        calls["n"] += 1
        if calls["n"] < 3:
            raise requests.exceptions.Timeout("timeout")
        return ok_resp("RETRY_OK")

    orig = patch_post(fake_post)
    try:
        prov = make_provider({"max_retries": 3, "retry_backoff": 0.0, "timeout": 5})
        out = prov.chat([{"role": "user", "content": "hi"}])
        check(out == "RETRY_OK", f"超时 2 次后第 3 次成功（实际 {out!r}）")
        check(calls["n"] == 3, f"共调用 3 次（实际 {calls['n']}）")
    finally:
        base_mod.requests.post = orig


def test_5xx_retry_then_success():
    calls = {"n": 0}

    def fake_post(url, headers=None, json=None, timeout=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return err_resp(500)
        return ok_resp("OK_AFTER_500")

    orig = patch_post(fake_post)
    try:
        prov = make_provider({"max_retries": 3, "retry_backoff": 0.0, "timeout": 5})
        out = prov.chat([{"role": "user", "content": "hi"}])
        check(out == "OK_AFTER_500", f"500 后重试成功（实际 {out!r}）")
        check(calls["n"] == 2, f"共调用 2 次（实际 {calls['n']}）")
    finally:
        base_mod.requests.post = orig


def test_exhaust_raises_runtime():
    calls = {"n": 0}

    def fake_post(url, headers=None, json=None, timeout=None):
        calls["n"] += 1
        raise requests.exceptions.Timeout("timeout")

    orig = patch_post(fake_post)
    try:
        prov = make_provider({"max_retries": 2, "retry_backoff": 0.0, "timeout": 5})
        raised = None
        try:
            prov.chat([{"role": "user", "content": "hi"}])
        except RuntimeError as e:
            raised = e
        check(isinstance(raised, RuntimeError) and "已重试 2 次" in str(raised),
              f"重试上限后抛 RuntimeError（实际 {raised}）")
        check(calls["n"] == 3, f"共调用 3 次 = 1 次初始 + 2 次重试（实际 {calls['n']}）")
    finally:
        base_mod.requests.post = orig


def test_4xx_no_retry():
    calls = {"n": 0}

    def fake_post(url, headers=None, json=None, timeout=None):
        calls["n"] += 1
        return err_resp(401)

    orig = patch_post(fake_post)
    try:
        prov = make_provider({"max_retries": 3, "retry_backoff": 0.0, "timeout": 5})
        raised = None
        try:
            prov.chat([{"role": "user", "content": "hi"}])
        except requests.exceptions.HTTPError as e:
            raised = e
        check(isinstance(raised, requests.exceptions.HTTPError), "4xx(401) 立即抛 HTTPError 不回填重试")
        check(calls["n"] == 1, f"仅调用 1 次（实际 {calls['n']}）")
    finally:
        base_mod.requests.post = orig


def main():
    test_retry_then_success()
    test_5xx_retry_then_success()
    test_exhaust_raises_runtime()
    test_4xx_no_retry()
    print(f"\n结果: {len(PASS)} 通过, {len(FAIL)} 失败")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
