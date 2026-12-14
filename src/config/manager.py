# -*- coding: utf-8 -*-
"""普通配置保存到 JSON，模型凭据按服务商和接口地址隔离在 .env。"""
import hashlib
import os
from datetime import datetime
from pathlib import Path
from shutil import copyfile
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from dotenv import dotenv_values, set_key

from src.config.models import LLMSettings, Settings
from src.llm.base import LLMConfig
from src.llm.factory import PRESETS
from src.utils.constants import PROVIDERS
from src.utils.paths import CONFIG_PATH, ENV_PATH


def _endpoint(provider: str, base_url: str) -> str:
    if provider not in PROVIDERS:
        raise ValueError("请选择支持的模型服务商。")
    base = base_url.strip().rstrip("/") or PRESETS.get(provider, {}).get("base_url", "")
    try:
        url = urlsplit(base)
        valid = (url.scheme in ("http", "https") and url.hostname
                 and url.username is None and not url.query and not url.fragment
                 and not any(c.isspace() for c in base) and url.port != 0)
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("请输入包含 http:// 或 https:// 的接口地址，请勿在地址中填写密钥。")
    return base


def _key_name(provider: str, endpoint: str) -> str:
    """旧版 DeepSeek 环境变量只用于官方接口，换地址时不沿用原凭据。"""
    name = f"{provider.upper()}_API_KEY"
    if endpoint == PRESETS.get(provider, {}).get("base_url"):
        return name
    suffix = hashlib.sha256(endpoint.encode("utf-8")).hexdigest()[:16]
    return f"{name}_{suffix}"


def _write(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(data)
        Path(tmp.name).replace(path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


class ConfigManager:
    def __init__(self, path: str = str(CONFIG_PATH), env_path=None):
        self.path = Path(path)
        default_env = ENV_PATH if self.path == CONFIG_PATH else self.path.with_name(".env")
        self.env_path = Path(env_path or default_env)
        self._settings = Settings()
        self.invalid_config = False

    @property
    def settings(self) -> Settings:
        return self._settings

    def load(self) -> Settings:
        self.invalid_config = False
        if self.path.exists():
            try:
                self._settings = Settings.model_validate_json(self.path.read_text(encoding="utf-8-sig"))
            except ValueError:
                # 界面仍可打开并重新设置。后台任务不能沿用猜测的模型或地址。
                self.invalid_config = True
                self._settings = Settings()
            # 不信任旧 JSON 中意外落盘的密钥，下一次正常保存会自动去除该字段。
            self._settings.llm.api_key = ""
        return self._settings

    def save(self) -> str:
        if self.invalid_config and self.path.exists():
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            copyfile(self.path, self.path.with_suffix(f".{stamp}.bak"))
        _write(self.path, self._settings.model_dump_json(indent=2).encode("utf-8"))
        self.invalid_config = False
        return str(self.path)

    def _env(self) -> dict:
        # 每次读取新值，避免 load_dotenv 在进程中保留上一次保存的服务商和密钥。
        return dotenv_values(self.env_path, interpolate=False, encoding="utf-8-sig")

    def active_llm(self) -> LLMSettings:
        """编辑页面和任务引擎使用相同的配置优先级，不修改共享设置。"""
        env = self._env()
        s = self.settings.llm.model_copy(deep=True)
        provider = (env.get("LLM_PROVIDER") or os.getenv("LLM_PROVIDER") or s.provider).strip().lower()
        preset = PRESETS.get(provider, {})
        if provider != s.provider:
            s.provider = provider
            s.base_url = ""
            s.model = ""
            s.extra = {}
        s.base_url = s.base_url or preset.get("base_url", "")
        s.model = env.get("LLM_MODEL") or os.getenv("LLM_MODEL") or s.model or preset.get("model", "")
        s.api_key = ""
        return s

    def api_key(self, provider: str, base_url: str) -> str:
        name = _key_name(provider, _endpoint(provider, base_url))
        return self._env().get(name, os.getenv(name)) or ""

    def to_llm_config(self, s: LLMSettings) -> LLMConfig:
        base = _endpoint(s.provider, s.base_url)
        model = s.model.strip() or PRESETS.get(s.provider, {}).get("model", "")
        if not model:
            raise ValueError("请填写所使用的模型名称。")
        return LLMConfig(
            provider=s.provider, base_url=base, model=model,
            api_key=s.api_key or self.api_key(s.provider, base),
            temperature=s.temperature, top_p=s.top_p,
            max_tokens=s.max_tokens, extra=dict(s.extra),
        )

    def save_llm(self, s: LLMSettings) -> str:
        cfg = self.to_llm_config(s)
        self.env_path.parent.mkdir(parents=True, exist_ok=True)
        original = self.env_path.read_bytes() if self.env_path.exists() else None
        previous = self.settings.llm
        try:
            if s.api_key:
                set_key(self.env_path, _key_name(cfg.provider, cfg.base_url), s.api_key)
            set_key(self.env_path, "LLM_PROVIDER", cfg.provider)
            set_key(self.env_path, "LLM_MODEL", cfg.model)
            self.settings.llm = s.model_copy(update={
                "api_key": "", "base_url": cfg.base_url, "model": cfg.model,
            })
            return self.save()
        except (OSError, ValueError):
            self.settings.llm = previous
            if original is None:
                self.env_path.unlink(missing_ok=True)
            elif self.env_path.read_bytes() != original:
                _write(self.env_path, original)
            raise


def load_llm_config(config_path: str = str(CONFIG_PATH), env_path=None) -> LLMConfig:
    cm = ConfigManager(config_path, env_path)
    cm.load()
    if cm.invalid_config:
        raise ValueError("配置文件格式有误，请先在模型设置中确认并保存。")
    return cm.to_llm_config(cm.active_llm())
