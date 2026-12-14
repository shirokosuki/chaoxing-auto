# -*- coding: utf-8 -*-
"""模型配置、按接口保存密钥及异步连接测试。"""
from __future__ import annotations

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QScrollArea, QSpinBox, QVBoxLayout, QWidget)

from src.config.manager import ConfigManager
from src.config.models import LLMSettings
from src.llm.base import LLMConfig
from src.llm.factory import PRESETS, create_provider
from src.ui.theme import icon
from src.ui.widgets.common import Card, FlatButton, LabeledField, PageHeader
from src.utils.constants import PROVIDERS
from src.utils.paths import CONFIG_PATH


def _test_provider(cfg: LLMConfig, factory) -> tuple[bool, str]:
    """只测试当前表单，不将回复正文或含凭据的网络异常显示到屏幕。"""
    cfg.extra.update(timeout=15, max_retries=0)
    try:
        reply = factory(cfg).chat([{"role": "user", "content": "请只回复 OK"}])
        if not reply or not str(reply).strip():
            return False, "模型没有返回内容，请检查模型名称。"
        return True, "连接成功"
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status in (401, 403):
            return False, "认证失败，请检查密钥和访问权限。"
        if status == 429:
            return False, "请求受限，请检查额度或稍后重试。"
        if status:
            return False, f"请求失败（HTTP {status}），请检查接口和模型名称。"
        return False, "连接失败，请检查网络、接口地址和模型名称。"


class _Result(QObject):
    ready = Signal(bool, str)


class _ConnectionTest(QRunnable):
    def __init__(self, cfg, factory):
        super().__init__()
        self.cfg = cfg
        self.factory = factory
        self.result = _Result()

    def run(self):
        self.result.ready.emit(*_test_provider(self.cfg, self.factory))


class LLMTab(QWidget):
    saved = Signal()
    test_finished = Signal()

    def __init__(self, config_manager=None, config_path: str = str(CONFIG_PATH),
                 provider_factory=None, parent=None):
        super().__init__(parent)
        self.cm = config_manager or ConfigManager(config_path)
        self.cm.load()
        self._provider_factory = provider_factory or create_provider
        self._test = None
        self.setObjectName("page")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(18)
        header = PageHeader("模型设置", "连接云端或本地模型，调整答案生成参数。")
        self.btn_test = header.add(FlatButton("测试连接"))
        self.btn_test.setIcon(icon("refresh"))
        self.btn_save = header.add(FlatButton("保存设置", "primary"))
        self.btn_save.setIcon(icon("check", "#FFFFFF"))
        lay.addWidget(header)

        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setWidgetResizable(True)
        self._form = QWidget()
        body = QVBoxLayout(self._form)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(18)
        scroll.setWidget(self._form)
        lay.addWidget(scroll, 1)

        service = Card()
        heading = QHBoxLayout()
        title = QLabel("模型服务")
        title.setObjectName("cardTitle")
        heading.addWidget(title)
        self.status = QLabel()
        self.status.setObjectName("muted")
        self.status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.status.setWordWrap(True)
        heading.addWidget(self.status, 1)
        service.layout().addLayout(heading)

        self.cb_provider = QComboBox()
        self.cb_provider.addItems(PROVIDERS)
        self.ed_model = QLineEdit()
        self.ed_model.setPlaceholderText("输入已部署的模型名称")
        self.ed_base = QLineEdit()
        self.ed_base.setPlaceholderText("https://example.com/v1")
        self.ed_key = QLineEdit()
        self.ed_key.setEchoMode(QLineEdit.Password)
        self._eye = self.ed_key.addAction(icon("eye"), QLineEdit.TrailingPosition)
        self._eye.setToolTip("显示新输入的密钥")
        self._eye.triggered.connect(self._toggle_key)
        fields = QGridLayout()
        fields.setHorizontalSpacing(18)
        fields.setVerticalSpacing(12)
        fields.setColumnStretch(0, 1)
        fields.setColumnStretch(1, 1)
        fields.addWidget(LabeledField("服务商", self.cb_provider), 0, 0)
        fields.addWidget(LabeledField("模型名称", self.ed_model), 0, 1)
        fields.addWidget(LabeledField("接口地址", self.ed_base), 1, 0)
        fields.addWidget(LabeledField("API 密钥", self.ed_key), 1, 1)
        service.layout().addLayout(fields)
        hint = QHBoxLayout()
        shield = QLabel()
        shield.setPixmap(icon("shield", "#087F70").pixmap(17, 17))
        hint.addWidget(shield)
        note = QLabel("密钥按接口保存在本机 .env 文件中。使用云端模型时，题目和配图会发送给服务商。")
        note.setObjectName("muted")
        note.setWordWrap(True)
        hint.addWidget(note, 1)
        service.layout().addLayout(hint)
        body.addWidget(service)

        params = Card("生成参数")
        self.sp_temp = QDoubleSpinBox()
        self.sp_temp.setRange(0.0, 2.0)
        self.sp_temp.setSingleStep(0.1)
        self.sp_topp = QDoubleSpinBox()
        self.sp_topp.setRange(0.0, 1.0)
        self.sp_topp.setSingleStep(0.05)
        self.sp_max = QSpinBox()
        self.sp_max.setRange(64, 32768)
        self.sp_max.setSingleStep(256)
        row = QHBoxLayout()
        row.setSpacing(18)
        row.addWidget(LabeledField("温度", self.sp_temp), 1)
        row.addWidget(LabeledField("采样阈值（Top P）", self.sp_topp), 1)
        row.addWidget(LabeledField("输出上限（Token）", self.sp_max), 1)
        params.layout().addLayout(row)
        desc = params.add(QLabel("温度越低，回答通常越稳定。输出上限控制每道题的回答长度。"))
        desc.setObjectName("muted")
        desc.setWordWrap(True)
        body.addWidget(params)
        body.addStretch(1)

        self._load_fields()
        if self.cm.invalid_config:
            self._show_status(False, "配置文件格式有误，保存时会备份原文件。")
        self.cb_provider.currentTextChanged.connect(self._on_provider_changed)
        self.ed_base.textChanged.connect(self._reset_key)
        self.btn_save.clicked.connect(self._on_save)
        self.btn_test.clicked.connect(self._on_test)
        for field in (self.ed_model, self.ed_base, self.ed_key):
            field.textEdited.connect(self.status.clear)
        for field in (self.sp_temp, self.sp_topp, self.sp_max):
            field.valueChanged.connect(self.status.clear)

    @property
    def testing(self) -> bool:
        return self._test is not None

    def _load_fields(self):
        s = self.cm.active_llm()
        self.cb_provider.setCurrentText(s.provider)
        self.ed_model.setText(s.model)
        self.ed_base.setText(s.base_url)
        self.sp_temp.setValue(s.temperature)
        self.sp_topp.setValue(s.top_p)
        self.sp_max.setValue(s.max_tokens)
        self._reset_key()

    def _on_provider_changed(self, provider: str):
        preset = PRESETS.get(provider, {})
        saved = self.cm.settings.llm
        if provider == saved.provider:
            self.ed_base.setText(saved.base_url or preset.get("base_url", ""))
            self.ed_model.setText(saved.model or preset.get("model", ""))
        else:
            self.ed_base.setText(preset.get("base_url", ""))
            self.ed_model.setText(preset.get("model", ""))
        self._reset_key()
        self.status.clear()

    def _toggle_key(self):
        show = self.ed_key.echoMode() == QLineEdit.Password
        self.ed_key.setEchoMode(QLineEdit.Normal if show else QLineEdit.Password)
        self._eye.setIcon(icon("eye_off" if show else "eye"))
        self._eye.setToolTip("隐藏密钥" if show else "显示新输入的密钥")

    def hideEvent(self, event):
        if self.ed_key.echoMode() == QLineEdit.Normal:
            self._toggle_key()
        super().hideEvent(event)

    def _reset_key(self):
        self.ed_key.clear()
        if self.ed_key.echoMode() == QLineEdit.Normal:
            self._toggle_key()
        provider = self.cb_provider.currentText()
        try:
            stored = self.cm.api_key(provider, self.ed_base.text())
        except (ValueError, OSError):
            stored = False
        prompt = "本地服务可留空" if provider in ("local", "ollama") else "输入此接口的密钥"
        self.ed_key.setPlaceholderText("已配置，留空沿用" if stored else prompt)

    def _collect(self) -> LLMSettings:
        # 表单未保存前不修改共享对象，避免定时刷新页误保存未确认的参数。
        previous = self.cm.settings.llm
        provider = self.cb_provider.currentText()
        return LLMSettings(
            provider=provider, api_key=self.ed_key.text().strip(),
            base_url=self.ed_base.text().strip(), model=self.ed_model.text().strip(),
            temperature=self.sp_temp.value(), top_p=self.sp_topp.value(),
            max_tokens=self.sp_max.value(),
            extra=previous.extra if previous.provider == provider else {},
        )

    def _to_llmconfig(self) -> LLMConfig:
        return self.cm.to_llm_config(self._collect())

    def _show_status(self, ok: bool, message: str):
        self.status.setStyleSheet("color: #087F70;" if ok else "color: #B43737;")
        self.status.setText(message)

    def save(self) -> str:
        path = self.cm.save_llm(self._collect())
        self._load_fields()
        self._show_status(True, "已保存，下次任务生效")
        self.saved.emit()
        return path

    def _on_save(self):
        try:
            self.save()
        except ValueError as exc:
            self._show_status(False, str(exc))
        except OSError:
            self._show_status(False, "保存失败，请检查配置目录的写入权限。")

    def test_connection(self) -> tuple:
        """保留脚本调用接口。界面使用异步任务。"""
        try:
            return _test_provider(self._to_llmconfig(), self._provider_factory)
        except (OSError, ValueError) as exc:
            return False, str(exc)

    def _on_test(self):
        if self.testing:
            return
        try:
            cfg = self._to_llmconfig()
        except (OSError, ValueError) as exc:
            self._show_status(False, str(exc))
            return
        self._test = _ConnectionTest(cfg, self._provider_factory)
        self._test.result.ready.connect(self._on_result, Qt.QueuedConnection)
        self._form.setEnabled(False)
        self.btn_save.setEnabled(False)
        self.btn_test.setEnabled(False)
        self.btn_test.setText("连接中…")
        self.status.clear()
        QThreadPool.globalInstance().start(self._test)

    @Slot(bool, str)
    def _on_result(self, ok, message):
        self._test = None
        self._form.setEnabled(True)
        self.btn_save.setEnabled(True)
        self.btn_test.setEnabled(True)
        self.btn_test.setText("测试连接")
        self._show_status(ok, message)
        self.test_finished.emit()
