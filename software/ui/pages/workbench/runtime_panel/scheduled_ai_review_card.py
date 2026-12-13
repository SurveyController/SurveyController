from __future__ import annotations

import contextlib
import logging
from concurrent.futures import Future
from typing import Any, cast

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    ComboBox,
    ExpandGroupSettingCard,
    FluentIcon,
    IndeterminateProgressRing,
    InfoBarPosition,
    LineEdit,
    PasswordLineEdit,
    PlainTextEdit,
    PushButton,
)

from software.application.ports import AiSettingsPort
from software.core.config.schema import RuntimeConfig
from software.core.scheduled_ai_review import get_default_scheduled_ai_review_system_prompt
from software.integrations.ai.settings import UI_AI_PROTOCOLS
from software.ui.helpers.message_bar import InfoBar
from software.ui.pages.workbench.runtime_panel.ai import normalize_ui_ai_protocol
from software.ui.widgets.setting_cards import set_widget_enabled_with_opacity
from software.ui.workers.ai_test_worker import ai_test_result

_MODE_MANUAL = "manual"
_MODE_AI = "ai"
_MODE_SUBTITLES = {
    _MODE_MANUAL: "问卷开放瞬间若有题目未命中预填规则或存在歧义，暂停提交并弹出快速补全窗口",
    _MODE_AI: "问卷开放后将预填规则作为上下文交给 AI，自动补全未匹配题目并复核全部答案后直接提交",
}


class ScheduledAIReviewSettingCard(ExpandGroupSettingCard):
    modeChanged = Signal(str)
    aiTestFinished = Signal(bool, str)
    configurationChanged = Signal(dict)

    def __init__(
        self,
        owner: QWidget,
        *,
        ai_settings: AiSettingsPort,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(
            FluentIcon.ROBOT,
            "未匹配题目与复核方式",
            _MODE_SUBTITLES[_MODE_MANUAL],
            parent,
        )
        self._owner = owner
        self._ai_settings = ai_settings
        self._default_prompt = get_default_scheduled_ai_review_system_prompt()
        self._system_prompt = self._default_prompt
        self._loading = True
        self._ai_test_future: Future[Any] | None = None
        self._current_infobar: InfoBar | None = None

        self._build_header_widgets()
        self._build_group_container(self._ai_settings.get_settings())
        self._bind_events()
        self.aiTestFinished.connect(self._on_ai_test_finished)
        self._sync_mode_state(_MODE_MANUAL, update_expand=True)
        self._loading = False

    def _build_header_widgets(self) -> None:
        self.modeCombo = ComboBox(self)
        self.modeCombo.setMinimumWidth(160)
        self.modeCombo.addItem("手动补全", userData=_MODE_MANUAL)
        self.modeCombo.addItem("AI 预填与复核", userData=_MODE_AI)
        self.modeCombo.setCurrentIndex(0)
        self.addWidget(self.modeCombo)

    def _build_group_container(self, ai_config: dict[str, Any]) -> None:
        self._groupContainer = QWidget(self)
        layout = QVBoxLayout(self._groupContainer)
        layout.setContentsMargins(48, 12, 48, 14)
        layout.setSpacing(12)

        protocol_row = QHBoxLayout()
        protocol_row.addWidget(BodyLabel("AI 供应商协议", self._groupContainer))
        protocol_row.addStretch(1)
        self.protocolCombo = ComboBox(self._groupContainer)
        self.protocolCombo.setMinimumWidth(260)
        for protocol_key, label in UI_AI_PROTOCOLS:
            self.protocolCombo.addItem(label, userData=protocol_key)
        saved_protocol = normalize_ui_ai_protocol(ai_config.get("api_protocol"))
        idx = self.protocolCombo.findData(saved_protocol)
        if idx >= 0:
            self.protocolCombo.setCurrentIndex(idx)
        protocol_row.addWidget(self.protocolCombo)
        layout.addLayout(protocol_row)

        baseurl_row = QHBoxLayout()
        baseurl_row.addWidget(BodyLabel("Base URL", self._groupContainer))
        baseurl_row.addStretch(1)
        self.baseUrlEdit = LineEdit(self._groupContainer)
        self.baseUrlEdit.setMinimumWidth(280)
        self.baseUrlEdit.setPlaceholderText("https://api.example.com/v1 或完整端点")
        self.baseUrlEdit.setText(str(ai_config.get("base_url") or ""))
        baseurl_row.addWidget(self.baseUrlEdit)
        layout.addLayout(baseurl_row)

        apikey_row = QHBoxLayout()
        apikey_row.addWidget(BodyLabel("API Key", self._groupContainer))
        apikey_row.addStretch(1)
        self.apiKeyEdit = PasswordLineEdit(self._groupContainer)
        self.apiKeyEdit.setMinimumWidth(280)
        self.apiKeyEdit.setPlaceholderText("sk-...")
        self.apiKeyEdit.setText(str(ai_config.get("api_key") or ""))
        apikey_row.addWidget(self.apiKeyEdit)
        layout.addLayout(apikey_row)

        model_row = QHBoxLayout()
        model_row.addWidget(BodyLabel("模型 ID", self._groupContainer))
        model_row.addStretch(1)
        self.modelEdit = LineEdit(self._groupContainer)
        self.modelEdit.setMinimumWidth(280)
        self.modelEdit.setPlaceholderText("输入模型名称")
        self.modelEdit.setText(str(ai_config.get("model") or ""))
        model_row.addWidget(self.modelEdit)
        layout.addLayout(model_row)

        test_row = QHBoxLayout()
        test_row.addWidget(BodyLabel("测试 AI 连接", self._groupContainer))
        test_row.addStretch(1)
        self.testSpinner = IndeterminateProgressRing(self._groupContainer)
        self.testSpinner.setFixedSize(20, 20)
        self.testSpinner.setStrokeWidth(2)
        self.testSpinner.hide()
        self.testBtn = PushButton("测试", self._groupContainer)
        self.testBtn.setIcon(FluentIcon.SEND)
        test_row.addWidget(self.testSpinner, 0, Qt.AlignmentFlag.AlignRight)
        test_row.addSpacing(6)
        test_row.addWidget(self.testBtn, 0, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(test_row)

        prompt_section = QVBoxLayout()
        prompt_section.setContentsMargins(0, 4, 0, 0)
        prompt_section.setSpacing(6)
        prompt_section.addWidget(BodyLabel("系统提示词", self._groupContainer))
        self.promptEdit = PlainTextEdit(self._groupContainer)
        self.promptEdit.setPlaceholderText("留空使用默认预填与复核提示词...")
        self.promptEdit.setMinimumHeight(140)
        self.promptEdit.setMaximumHeight(190)
        self.promptEdit.setPlainText(self._default_prompt)
        prompt_section.addWidget(self.promptEdit)
        layout.addLayout(prompt_section)

        self.addGroupWidget(self._groupContainer)
        self.setExpand(False)

    def _bind_events(self) -> None:
        self.modeCombo.currentIndexChanged.connect(self._on_mode_changed)
        self.protocolCombo.currentIndexChanged.connect(self._on_protocol_changed)
        self.baseUrlEdit.editingFinished.connect(self._on_baseurl_changed)
        self.apiKeyEdit.editingFinished.connect(self._on_apikey_changed)
        self.modelEdit.editingFinished.connect(self._on_model_changed)
        self.promptEdit.textChanged.connect(self._on_prompt_changed)
        self.testBtn.clicked.connect(self._on_test_clicked)

    def current_mode(self) -> str:
        raw = str(self.modeCombo.currentData() or _MODE_MANUAL).strip().lower()
        return _MODE_AI if raw == _MODE_AI else _MODE_MANUAL

    def is_ai_mode(self) -> bool:
        return self.current_mode() == _MODE_AI

    def set_mode(self, mode: str) -> None:
        normalized = _MODE_AI if str(mode or "").strip().lower() == _MODE_AI else _MODE_MANUAL
        idx = self.modeCombo.findData(normalized)
        if idx >= 0:
            self.modeCombo.setCurrentIndex(idx)

    def prompt_text(self) -> str:
        return self.promptEdit.toPlainText().strip() or self._default_prompt

    def _get_current_protocol_value(self) -> str:
        idx = self.protocolCombo.currentIndex()
        raw = self.protocolCombo.itemData(idx) if idx >= 0 else "chat_completions"
        return normalize_ui_ai_protocol(raw)

    def _emit_configuration(self) -> None:
        self.configurationChanged.emit(
            {
                "ai_mode": "provider",
                "ai_config_mode": "override",
                "ai_provider": "custom",
                "ai_api_key": self.apiKeyEdit.text().strip(),
                "ai_base_url": self.baseUrlEdit.text().strip(),
                "ai_api_protocol": self._get_current_protocol_value(),
                "ai_model": self.modelEdit.text().strip(),
                "scheduled_ai_review_system_prompt": self._system_prompt,
            }
        )

    def _sync_mode_state(self, mode: str, *, update_expand: bool = True) -> None:
        is_ai = mode == _MODE_AI
        self.card.setContent(_MODE_SUBTITLES[_MODE_AI if is_ai else _MODE_MANUAL])
        set_widget_enabled_with_opacity(self._groupContainer, is_ai)
        if update_expand:
            self.setExpand(is_ai)

    def _on_mode_changed(self) -> None:
        mode = self.current_mode()
        self._sync_mode_state(mode, update_expand=True)
        if not self._loading:
            self.modeChanged.emit(mode)

    def _on_protocol_changed(self) -> None:
        if self._loading:
            return
        self._ai_settings.save_settings(
            provider="custom",
            api_protocol=self._get_current_protocol_value(),
        )
        self._emit_configuration()

    def _on_baseurl_changed(self) -> None:
        if self._loading:
            return
        self._ai_settings.save_settings(base_url=self.baseUrlEdit.text())
        self._emit_configuration()

    def _on_apikey_changed(self) -> None:
        if self._loading:
            return
        self._ai_settings.save_settings(api_key=self.apiKeyEdit.text())
        self._emit_configuration()

    def _on_model_changed(self) -> None:
        if self._loading:
            return
        self._ai_settings.save_settings(model=self.modelEdit.text().strip())
        self._emit_configuration()

    def _on_prompt_changed(self) -> None:
        if self._loading:
            return
        self._system_prompt = self.prompt_text()
        self._emit_configuration()

    def update_config(self, cfg: RuntimeConfig) -> None:
        is_ai = self.is_ai_mode()
        cfg.scheduled_ai_review_enabled = is_ai
        cfg.scheduled_wait_manual_completion = not is_ai
        cfg.ai_mode = "provider"
        cfg.ai_config_mode = "override"
        cfg.ai_provider = "custom"
        cfg.ai_api_key = self.apiKeyEdit.text().strip()
        cfg.ai_base_url = self.baseUrlEdit.text().strip()
        cfg.ai_api_protocol = self._get_current_protocol_value()
        cfg.ai_model = self.modelEdit.text().strip()
        cfg.scheduled_ai_review_system_prompt = self.prompt_text()

    def apply_config(self, cfg: RuntimeConfig) -> None:
        ai_config_present = getattr(cfg, "ai_config_mode", "inherit") == "override"
        if ai_config_present:
            api_key = str(cfg.ai_api_key or "")
            base_url = str(cfg.ai_base_url or "")
            api_protocol = normalize_ui_ai_protocol(cfg.ai_api_protocol)
            model = str(cfg.ai_model or "").strip()
        else:
            stored = self._ai_settings.get_settings()
            api_key = str(stored.get("api_key") or "")
            base_url = str(stored.get("base_url") or "")
            api_protocol = normalize_ui_ai_protocol(stored.get("api_protocol"))
            model = str(stored.get("model") or "").strip()

        custom_prompt = str(getattr(cfg, "scheduled_ai_review_system_prompt", "") or "").strip()
        self._system_prompt = custom_prompt or self._default_prompt
        mode = (
            _MODE_AI if bool(getattr(cfg, "scheduled_ai_review_enabled", False)) else _MODE_MANUAL
        )

        self._loading = True
        try:
            with QSignalBlocker(self.protocolCombo):
                idx = self.protocolCombo.findData(api_protocol)
                self.protocolCombo.setCurrentIndex(idx if idx >= 0 else 0)
            with QSignalBlocker(self.baseUrlEdit):
                self.baseUrlEdit.setText(base_url)
            with QSignalBlocker(self.apiKeyEdit):
                self.apiKeyEdit.setText(api_key)
            with QSignalBlocker(self.modelEdit):
                self.modelEdit.setText(model)
            with QSignalBlocker(self.promptEdit):
                self.promptEdit.setPlainText(self._system_prompt)
            with QSignalBlocker(self.modeCombo):
                mode_idx = self.modeCombo.findData(mode)
                self.modeCombo.setCurrentIndex(mode_idx if mode_idx >= 0 else 0)
            self._sync_mode_state(mode, update_expand=True)
        finally:
            self._loading = False

    def _set_test_loading(self, loading: bool) -> None:
        self.testSpinner.setVisible(loading)
        self.testBtn.setEnabled(not loading)

    def _show_infobar(self, message: str, success: bool = True, duration: int = 2000) -> None:
        if self._current_infobar is not None:
            with contextlib.suppress(RuntimeError, AttributeError):
                self._current_infobar.close()
            self._current_infobar = None
        infobar_func = InfoBar.success if success else InfoBar.error
        self._current_infobar = infobar_func(
            "",
            message,
            parent=self._owner.window(),
            position=InfoBarPosition.TOP,
            duration=duration,
        )

    def _on_test_clicked(self) -> None:
        if self._loading:
            return
        if self._ai_test_future is not None and not self._ai_test_future.done():
            return
        self._ai_settings.save_settings(
            provider="custom",
            api_key=self.apiKeyEdit.text(),
            base_url=self.baseUrlEdit.text(),
            api_protocol=self._get_current_protocol_value(),
            model=self.modelEdit.text().strip(),
        )
        self._set_test_loading(True)
        try:
            runtime_engine = cast(Any, self._owner).controller._async_engine_client
            future = runtime_engine.submit_ui_task(
                "ai_test_connection",
                self._ai_settings.test_connection,
            )
        except Exception as exc:
            self._on_ai_test_finished(*ai_test_result(error=exc))
            return
        self._ai_test_future = future
        future.add_done_callback(self._on_ai_test_future_done)

    def _on_ai_test_future_done(self, future: Future[Any]) -> None:
        try:
            result = future.result()
        except Exception as exc:
            outcome = ai_test_result(error=exc)
        else:
            outcome = ai_test_result(result=str(result or ""))
        try:
            self.aiTestFinished.emit(*outcome)
        except RuntimeError:
            logging.debug("AI 测试结果到达时设置页已关闭")

    def _on_ai_test_finished(self, success: bool, message: str) -> None:
        self._ai_test_future = None
        self._set_test_loading(False)
        if success:
            self._show_infobar(message, success=True, duration=3000)
        else:
            logging.error("AI 连接测试失败: %s", message)
            self._show_infobar(message, success=False, duration=5000)


__all__ = ["ScheduledAIReviewSettingCard"]
