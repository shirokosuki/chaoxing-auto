# -*- coding: utf-8 -*-
"""配置与模型设置页离线回归。只访问临时目录，连接由本地替身接管。"""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from src.config.manager import ConfigManager, load_llm_config
from src.llm.factory import PRESETS
from src.ui.tabs.llm_tab import LLMTab
from src.ui.tabs.schedule_tab import ScheduleTab


class SafeSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, {name: "" for name in (
            "LLM_PROVIDER", "LLM_MODEL", "DEEPSEEK_API_KEY", "OPENAI_API_KEY",
            "LOCAL_API_KEY", "OLLAMA_API_KEY",
        )})
        env.start()
        self.addCleanup(env.stop)
        network = patch("src.llm.base.requests.post")
        self.post = network.start()
        self.addCleanup(network.stop)
        self.post.return_value.json.return_value = {"choices": [{"message": {"content": "OK"}}]}
        self.cfg = Path(folder.name) / "config.json"
        self.cm = ConfigManager(self.cfg)
        self.cm.env_path.write_text("DEEPSEEK_API_KEY=demo-deepseek\n", encoding="utf-8")
        self.tab = LLMTab(self.cm)
        self.schedule = ScheduleTab(self.cm)
        self.addCleanup(self.tab.close)
        self.addCleanup(self.schedule.close)

    def test_json_excludes_runtime_and_old_keys(self):
        self.cm.settings.llm.api_key = "demo-raw"
        self.assertNotIn("api_key", self.cm.settings.model_dump_json())
        self.cm.save()
        self.assertNotIn("demo-raw", self.cfg.read_text(encoding="utf-8"))
        self.cfg.write_text('{"llm": {"api_key": "legacy"}}', encoding="utf-8")
        self.assertEqual("", self.cm.load().llm.api_key)
        self.schedule.save()
        self.assertNotIn("api_key", self.cfg.read_text(encoding="utf-8"))

    def test_test_connection_then_schedule_save_does_not_leak(self):
        self.tab.ed_key.setText("demo-transient")
        self.tab.ed_model.setText("unsaved")
        self.assertTrue(self.tab.test_connection()[0])
        kwargs = self.post.call_args.kwargs
        self.assertEqual("Bearer demo-transient", kwargs["headers"]["Authorization"])
        self.assertEqual(15, kwargs["timeout"])
        self.assertFalse({"timeout", "max_retries"}.intersection(kwargs["json"]))
        self.schedule.t_enabled.setChecked(True)
        self.schedule.sp_interval.setValue(45)
        self.schedule.t_auto.setChecked(True)
        saved = Mock()
        self.schedule.saved.connect(saved)
        self.schedule.btn_save.click()
        saved.assert_called_once_with()
        data = json.loads(self.cfg.read_text(encoding="utf-8"))
        self.assertNotIn("api_key", data["llm"])
        self.assertNotEqual("unsaved", data["llm"]["model"])
        self.assertEqual({"enabled": True, "interval_minutes": 45, "auto_start": True},
                         data["schedule"])
        self.assertEqual("demo-deepseek", load_llm_config(self.cfg).api_key)

    def test_provider_changes_cannot_carry_over_credentials(self):
        self.assertEqual("demo-deepseek", self.tab._to_llmconfig().api_key)
        self.tab.ed_key.setText("demo-unsaved")
        self.tab.cb_provider.setCurrentText("openai")
        cfg = self.tab._to_llmconfig()
        self.assertEqual("", cfg.api_key)
        self.assertEqual(PRESETS["openai"]["base_url"], cfg.base_url)
        self.assertEqual(PRESETS["openai"]["model"], cfg.model)
        self.tab.ed_key.setText("demo-openai")
        self.tab.save()
        self.assertEqual("", self.tab.ed_key.text())
        self.assertEqual("demo-openai", load_llm_config(self.cfg).api_key)
        self.assertEqual("demo-openai", self.tab._to_llmconfig().api_key)
        self.tab.ed_key.setText("demo-new")
        self.tab.ed_base.setText("https://other.invalid/v1")
        self.assertEqual("", self.tab._to_llmconfig().api_key)
        self.tab.cb_provider.setCurrentText("deepseek")
        self.tab.save()
        self.assertEqual("demo-deepseek", load_llm_config(self.cfg).api_key)

    def test_save_failure_restores_environment_and_settings(self):
        old_env = self.cm.env_path.read_bytes()
        self.tab.cb_provider.setCurrentText("openai")
        self.tab.ed_key.setText("demo-openai")
        with patch.object(self.cm, "save", side_effect=OSError("read only")):
            with self.assertRaises(OSError):
                self.tab.save()
        self.assertEqual(old_env, self.cm.env_path.read_bytes())
        self.assertEqual("deepseek", self.cm.settings.llm.provider)

    def test_broken_config_is_preserved_and_rejected_by_engine(self):
        damaged = b'{"llm":'
        self.cfg.write_bytes(damaged)
        self.cm.load()
        self.assertTrue(self.cm.invalid_config)
        self.assertEqual(damaged, self.cfg.read_bytes())
        with self.assertRaises(ValueError):
            load_llm_config(self.cfg)
        self.cm.save()
        self.assertFalse(self.cm.invalid_config)
        backup, = self.cfg.parent.glob("*.bak")
        self.assertEqual(damaged, backup.read_bytes())
        self.assertEqual("deepseek", load_llm_config(self.cfg).provider)

    def test_custom_key_only_matches_saved_endpoint(self):
        self.tab.cb_provider.setCurrentText("custom")
        self.tab.ed_model.setText("demo-model")
        for url in ("", "https://user:pw@host.invalid/v1", "https://host.invalid/v1?key=x"):
            self.tab.ed_base.setText(url)
            with self.assertRaises(ValueError):
                self.tab.save()
        self.tab.ed_base.setText("https://a.invalid/v1")
        self.tab.ed_key.setText("demo-custom")
        self.tab.save()
        self.assertEqual("demo-custom", load_llm_config(self.cfg).api_key)
        self.tab.ed_base.setText("https://b.invalid/v1")
        self.assertEqual("", self.tab._to_llmconfig().api_key)
        self.tab.ed_base.setText("https://a.invalid/v1/")
        self.assertEqual("demo-custom", self.tab._to_llmconfig().api_key)
        self.assertNotIn("demo-custom", self.cfg.read_text(encoding="utf-8"))

    def test_env_provider_change_does_not_inherit_json_endpoint(self):
        self.cm.settings.llm.base_url = "https://old.invalid/v1"
        self.cm.save()
        self.cm.env_path.write_text("LLM_PROVIDER=openai\nOPENAI_API_KEY=demo-openai\n",
                                    encoding="utf-8")
        cfg = load_llm_config(self.cfg)
        self.assertEqual(PRESETS["openai"]["base_url"], cfg.base_url)
        self.assertEqual("demo-openai", cfg.api_key)

    def test_button_uses_worker_and_hides_exception_details(self):
        called = []

        def fake_post(*args, **kwargs):
            called.append(threading.get_ident())
            raise ValueError("do-not-display-this-secret")

        self.post.side_effect = fake_post
        loop = QEventLoop()
        self.tab.test_finished.connect(loop.quit)
        timeout = QTimer()
        timeout.setSingleShot(True)
        timeout.timeout.connect(loop.quit)
        timeout.start(3000)
        self.tab.btn_test.click()
        self.assertTrue(self.tab.testing)
        self.assertFalse(self.tab.btn_save.isEnabled())
        loop.exec()
        self.assertFalse(self.tab.testing)
        self.assertTrue(self.tab.btn_save.isEnabled())
        self.assertEqual(1, len(called))
        self.assertNotEqual(threading.get_ident(), called[0])
        self.assertNotIn("secret", self.tab.status.text())
        self.assertIn("失败", self.tab.status.text())


if __name__ == "__main__":
    unittest.main()
