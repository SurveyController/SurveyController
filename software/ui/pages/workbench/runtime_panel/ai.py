from __future__ import annotations

import contextlib
import logging
from concurrent.futures import Future
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QObject, Qt, Signal, SignalInstance
from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    ComboBox,
    ExpandGroupSettingCard,
    FluentIcon,
    IndeterminateProgressRing,
    InfoBarPosition,
    PasswordLineEdit,
    PlainTextEdit,
    PushSettingCard,
    SettingCard,
    SettingCardGroup,
)

from software.application.ports import AiSettingsPort

if TYPE_CHECKING:
    from software.ui.pages.workbench.dashboard.page import DashboardPage

from software.core.config.schema import RuntimeConfig
from software.integrations.ai.settings import UI_AI_PROTOCOLS
from software.logging.log_utils import log_suppressed_exception
from software.ui.helpers.message_bar import InfoBar
from software.ui.pages.workbench.shared.layout_helpers import (
    attach_setting_card,
    make_line_edit,
    populate_combo,
    set_combo_by_data,
    vbox,
)
from software.ui.workers.ai_test_worker import ai_test_result


def normalize_ui_ai_protocol(value: Any) -> str:
    return "responses" if str(value or "").strip().lower() == "responses" else "chat_completions"


def get_combo_ai_protocol(combo: ComboBox) -> str:
    idx = combo.currentIndex()
    return normalize_ui_ai_protocol(combo.itemData(idx) if idx >= 0 else "chat_completions")


def create_ai_test_spinner(parent: QWidget) -> IndeterminateProgressRing:
    spinner = IndeterminateProgressRing(parent)
    spinner.setFixedSize(20, 20)
    spinner.setStrokeWidth(2)
    spinner.hide()
    return spinner


def resolve_ai_fields(cfg: RuntimeConfig, ai_settings: AiSettingsPort) -> dict[str, str]:
    if getattr(cfg, "ai_config_mode", "inherit") == "override":
        return {
            "provider": str(getattr(cfg, "ai_provider", "") or "custom"),
            "api_key": str(cfg.ai_api_key or ""),
            "base_url": str(cfg.ai_base_url or ""),
            "api_protocol": str(getattr(cfg, "ai_api_protocol", "") or "auto"),
            "model": str(cfg.ai_model or "").strip(),
            "system_prompt": str(getattr(cfg, "ai_system_prompt", "") or "").strip()
            or ai_settings.default_system_prompt(),
        }
    stored = ai_settings.get_settings()
    return {
        "provider": str(stored.get("provider") or "custom"),
        "api_key": str(stored.get("api_key") or ""),
        "base_url": str(stored.get("base_url") or ""),
        "api_protocol": str(stored.get("api_protocol") or "auto"),
        "model": str(stored.get("model") or "").strip(),
        "system_prompt": str(stored.get("system_prompt") or "").strip()
        or ai_settings.default_system_prompt(),
    }


class AIConnectionTestHelper:
    def __init__(
        self, owner: DashboardPage, ai_settings: AiSettingsPort, finished_signal: SignalInstance
    ) -> None:
        self._owner = owner
        self._ai_settings = ai_settings
        self._finished_signal = finished_signal
        self._future: Future[str] | None = None
        self._current_infobar: InfoBar | None = None

    def show_infobar(self, message: str, *, success: bool = True, duration: int = 2000) -> None:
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

    def start(self, set_loading: Any, on_finished: Any, **save_kwargs: Any) -> None:
        if self._future is not None and not self._future.done():
            return
        self._ai_settings.save_settings(provider="custom", **save_kwargs)
        set_loading(True)
        try:
            runtime_engine = self._owner.controller._async_engine_client
            future = runtime_engine.submit_ui_task(
                "ai_test_connection",
                self._ai_settings.test_connection,
            )
        except Exception as exc:
            on_finished(*ai_test_result(error=exc))
            return
        self._future = future
        future.add_done_callback(self._on_future_done)

    def _on_future_done(self, future: Future[str]) -> None:
        try:
            outcome = ai_test_result(result=str(future.result() or ""))
        except Exception as exc:
            outcome = ai_test_result(error=exc)
        try:
            self._finished_signal.emit(*outcome)
        except RuntimeError:
            logging.debug("AI 测试结果到达时设置页已关闭")

    def finish(self, success: bool, message: str, set_loading: Any) -> None:
        self._future = None
        set_loading(False)
        if success:
            self.show_infobar(message, success=True, duration=3000)
        else:
            logging.error("AI 连接测试失败: %s", message)
            self.show_infobar(message, success=False, duration=5000)


class AIPromptSettingCard(ExpandGroupSettingCard):
    def __init__(self, prompt_text: str, default_prompt: str, parent=None):
        super().__init__(
            FluentIcon.EDIT,
            "系统提示词",
            "在此处编辑 AI 填空的系统提示词",
            parent,
        )
        self._default_prompt = (default_prompt or "").strip() or (prompt_text or "").strip()
        self._group_container = QWidget(self)
        self.promptEdit = PlainTextEdit(self._group_container)
        self.promptEdit.setPlaceholderText("留空使用默认提示词...")
        self.promptEdit.setMinimumHeight(180)
        self.promptEdit.setMaximumHeight(230)
        self.promptEdit.setPlainText(prompt_text or self._default_prompt)
        vbox(self._group_container, margins=(48, 12, 48, 16), spacing=8, items=(self.promptEdit,))
        self.addGroupWidget(self._group_container)
        self.setExpand(True)

    def prompt_text(self) -> str:
        return self.promptEdit.toPlainText().strip() or self._default_prompt

    def set_default_prompt(self, default_prompt: str) -> None:
        self._default_prompt = (default_prompt or "").strip() or self._default_prompt

    def set_prompt_text(self, value: str, default_prompt: str | None = None) -> None:
        if default_prompt is not None:
            self.set_default_prompt(default_prompt)
        self.promptEdit.setPlainText((value or "").strip() or self._default_prompt)


class RuntimeAISection(QObject):
    aiTestFinished = Signal(bool, str)
    configurationChanged = Signal(dict)

    def __init__(
        self,
        parent_view: QWidget,
        owner: DashboardPage,
        *,
        ai_settings: AiSettingsPort,
    ):
        super().__init__(parent_view)
        self._owner = owner
        self._ai_settings = ai_settings
        self.group = SettingCardGroup("AI 填空助手", parent_view)
        self._ai_loading = True
        self._test_helper = AIConnectionTestHelper(owner, ai_settings, self.aiTestFinished)
        ai_config = self._ai_settings.get_settings()
        self._ai_system_prompt = (
            str(ai_config.get("system_prompt") or "").strip()
            or self._ai_settings.default_system_prompt()
        )
        self._build_ui(ai_config)
        self._bind_events()
        self.aiTestFinished.connect(self._on_ai_test_finished)
        self._update_ai_visibility()
        self._ai_loading = False

    def _emit_configuration(self) -> None:
        self.configurationChanged.emit(
            {
                "ai_mode": "provider",
                "ai_config_mode": "override",
                "ai_provider": "custom",
                "ai_api_key": self.ai_apikey_edit.text().strip(),
                "ai_base_url": self.ai_baseurl_edit.text().strip(),
                "ai_api_protocol": get_combo_ai_protocol(self.ai_provider_combo),
                "ai_model": self.ai_model_edit.text().strip(),
                "ai_system_prompt": self._ai_system_prompt,
            }
        )

    def _build_ui(self, ai_config):
        self.ai_provider_card = SettingCard(FluentIcon.CLOUD, "AI 供应商协议", "", self.group)
        self.ai_provider_combo = populate_combo(
            ComboBox(self.ai_provider_card),
            ((label, key) for key, label in UI_AI_PROTOCOLS),
            current_data=normalize_ui_ai_protocol(ai_config.get("api_protocol")),
            min_width=260,
        )
        self.ai_protocol_combo = self.ai_provider_combo
        attach_setting_card(self.group, self.ai_provider_card, self.ai_provider_combo)

        self.ai_baseurl_card = SettingCard(FluentIcon.LINK, "Base URL", "", self.group)
        self.ai_baseurl_edit = make_line_edit(
            self.ai_baseurl_card,
            text=ai_config.get("base_url") or "",
            placeholder="https://api.example.com/v1 或完整端点",
            min_width=280,
        )
        attach_setting_card(self.group, self.ai_baseurl_card, self.ai_baseurl_edit)

        self.ai_apikey_card = SettingCard(FluentIcon.FINGERPRINT, "API Key", "", self.group)
        self.ai_apikey_edit = make_line_edit(
            self.ai_apikey_card,
            text=ai_config.get("api_key") or "",
            placeholder="sk-...",
            min_width=280,
            cls=PasswordLineEdit,
        )
        attach_setting_card(self.group, self.ai_apikey_card, self.ai_apikey_edit)

        self.ai_model_card = SettingCard(FluentIcon.DEVELOPER_TOOLS, "模型 ID", "", self.group)
        self.ai_model_edit = make_line_edit(
            self.ai_model_card,
            text=ai_config.get("model") or "",
            placeholder="输入模型名称",
            min_width=280,
        )
        attach_setting_card(self.group, self.ai_model_card, self.ai_model_edit)

        self.ai_test_card = PushSettingCard(
            text="测试",
            icon=FluentIcon.SEND,
            title="测试 AI 连接",
            content="验证 API 配置是否正确",
            parent=self.group,
        )
        self.group.addSettingCard(self.ai_test_card)
        self.ai_test_spinner = create_ai_test_spinner(self.ai_test_card)
        insert_index = self.ai_test_card.hBoxLayout.indexOf(self.ai_test_card.button)
        if insert_index >= 0:
            self.ai_test_card.hBoxLayout.insertWidget(
                insert_index, self.ai_test_spinner, 0, Qt.AlignmentFlag.AlignRight
            )
            self.ai_test_card.hBoxLayout.insertSpacing(insert_index + 1, 6)

        self.ai_prompt_card = AIPromptSettingCard(
            self._ai_system_prompt,
            self._ai_settings.default_system_prompt(),
            self.group,
        )
        self.group.addSettingCard(self.ai_prompt_card)

    def _bind_events(self):
        self.ai_provider_combo.currentIndexChanged.connect(self._on_ai_provider_changed)
        self.ai_apikey_edit.editingFinished.connect(
            lambda: self._save_and_emit(api_key=self.ai_apikey_edit.text())
        )
        self.ai_baseurl_edit.editingFinished.connect(
            lambda: self._save_and_emit(base_url=self.ai_baseurl_edit.text())
        )
        self.ai_model_edit.editingFinished.connect(
            lambda: self._save_and_emit(model=self.ai_model_edit.text().strip())
        )
        self.ai_test_card.clicked.connect(self._on_ai_test_clicked)
        self.ai_prompt_card.promptEdit.textChanged.connect(self._on_ai_prompt_changed)

    def _save_and_emit(self, **kwargs: Any) -> None:
        if self._ai_loading:
            return
        self._ai_settings.save_settings(**kwargs)
        self._emit_configuration()

    def update_config(self, cfg: RuntimeConfig):
        cfg.ai_mode = "provider"
        cfg.ai_config_mode = "override"
        cfg.ai_provider = "custom"
        cfg.ai_api_key = self.ai_apikey_edit.text().strip()
        cfg.ai_base_url = self.ai_baseurl_edit.text().strip()
        cfg.ai_api_protocol = get_combo_ai_protocol(self.ai_provider_combo)
        cfg.ai_model = self.ai_model_edit.text().strip()
        cfg.ai_system_prompt = self._ai_system_prompt or self._ai_settings.default_system_prompt()

    def apply_config(self, cfg: RuntimeConfig):
        ai_config_present = getattr(cfg, "ai_config_mode", "inherit") == "override"
        fields = resolve_ai_fields(cfg, self._ai_settings)
        provider = fields["provider"]
        if provider not in self._ai_settings.providers:
            provider = "custom"
        cfg.ai_provider = provider
        cfg.ai_mode = "provider"
        cfg.ai_api_key = fields["api_key"]
        cfg.ai_base_url = fields["base_url"]
        cfg.ai_api_protocol = fields["api_protocol"]
        cfg.ai_model = fields["model"]
        cfg.ai_system_prompt = fields["system_prompt"]

        if ai_config_present:
            self._ai_settings.update_session(
                {
                    "provider": cfg.ai_provider,
                    "api_key": cfg.ai_api_key,
                    "base_url": cfg.ai_base_url,
                    "api_protocol": cfg.ai_api_protocol,
                    "model": cfg.ai_model,
                    "system_prompt": cfg.ai_system_prompt,
                }
            )

        self._ai_loading = True
        self._set_ai_controls_blocked(True)
        set_combo_by_data(self.ai_provider_combo, normalize_ui_ai_protocol(cfg.ai_api_protocol))
        self.ai_apikey_edit.setText(cfg.ai_api_key)
        self.ai_baseurl_edit.setText(cfg.ai_base_url)
        self.ai_model_edit.setText(cfg.ai_model)
        default_prompt = self._ai_settings.default_system_prompt()
        self._ai_system_prompt = cfg.ai_system_prompt or default_prompt
        self.ai_prompt_card.set_prompt_text(self._ai_system_prompt, default_prompt=default_prompt)
        self._update_ai_visibility()
        self._set_ai_controls_blocked(False)
        self._ai_loading = False

    def _set_ai_controls_blocked(self, blocked: bool):
        try:
            self.ai_provider_combo.blockSignals(blocked)
        except Exception as exc:
            log_suppressed_exception(
                "_set_ai_controls_blocked: combo blockSignals",
                exc,
                level=logging.WARNING,
            )

    def _set_ai_test_loading(self, loading: bool):
        self.ai_test_spinner.setVisible(loading)
        self.ai_test_card.button.setEnabled(not loading)

    def _update_ai_visibility(self):
        self.ai_baseurl_card.show()
        self.ai_model_edit.show()

    def _on_ai_provider_changed(self):
        if self._ai_loading:
            return
        self._save_and_emit(
            provider="custom",
            api_protocol=get_combo_ai_protocol(self.ai_provider_combo),
        )
        self._update_ai_visibility()

    def _on_ai_prompt_changed(self):
        if self._ai_loading:
            return
        self._ai_system_prompt = self.ai_prompt_card.prompt_text()
        self._save_and_emit(system_prompt=self._ai_system_prompt)

    def _on_ai_test_clicked(self):
        if self._ai_loading:
            return
        self._test_helper.start(
            self._set_ai_test_loading,
            self._on_ai_test_finished,
            api_key=self.ai_apikey_edit.text(),
            base_url=self.ai_baseurl_edit.text(),
            api_protocol=get_combo_ai_protocol(self.ai_provider_combo),
            model=self.ai_model_edit.text().strip(),
            system_prompt=self._ai_system_prompt,
        )

    def _on_ai_test_finished(self, success: bool, message: str):
        self._test_helper.finish(success, message, self._set_ai_test_loading)
