from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    BodyLabel,
    ComboBox,
    ExpandGroupSettingCard,
    FluentIcon,
    PasswordLineEdit,
    PlainTextEdit,
)

from software.application.ports import AiSettingsPort

if TYPE_CHECKING:
    from software.ui.pages.workbench.dashboard.page import DashboardPage

from software.core.config.schema import RuntimeConfig
from software.core.scheduled_ai_review import get_default_scheduled_ai_review_system_prompt
from software.integrations.ai.settings import UI_AI_PROTOCOLS
from software.ui.pages.workbench.runtime_panel.ai import (
    AIConnectionTestHelper,
    create_ai_test_spinner,
    get_combo_ai_protocol,
    normalize_ui_ai_protocol,
    resolve_ai_fields,
)
from software.ui.pages.workbench.shared.layout_helpers import (
    block_signals,
    hbox,
    make_button,
    make_line_edit,
    populate_combo,
    set_combo_by_data,
    vbox,
)
from software.ui.widgets.setting_cards import set_widget_enabled_with_opacity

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
        owner: DashboardPage,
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
        self._test_helper = AIConnectionTestHelper(owner, ai_settings, self.aiTestFinished)

        self._build_header_widgets()
        self._build_group_container(self._ai_settings.get_settings())
        self._bind_events()
        self.aiTestFinished.connect(self._on_ai_test_finished)
        self._sync_mode_state(_MODE_MANUAL, update_expand=True)
        self._loading = False

    def _build_header_widgets(self) -> None:
        self.modeCombo = populate_combo(
            ComboBox(self),
            (("手动补全", _MODE_MANUAL), ("AI 预填与复核", _MODE_AI)),
            current_data=_MODE_MANUAL,
            min_width=160,
        )
        self.addWidget(self.modeCombo)

    def _build_group_container(self, ai_config: dict[str, Any]) -> None:
        self._groupContainer = QWidget(self)
        c = self._groupContainer

        self.protocolCombo = populate_combo(
            ComboBox(c),
            ((label, key) for key, label in UI_AI_PROTOCOLS),
            current_data=normalize_ui_ai_protocol(ai_config.get("api_protocol")),
            min_width=260,
        )
        self.baseUrlEdit = make_line_edit(
            c,
            text=str(ai_config.get("base_url") or ""),
            placeholder="https://api.example.com/v1 或完整端点",
            min_width=280,
        )
        self.apiKeyEdit = make_line_edit(
            c,
            text=str(ai_config.get("api_key") or ""),
            placeholder="sk-...",
            min_width=280,
            cls=PasswordLineEdit,
        )
        self.modelEdit = make_line_edit(
            c,
            text=str(ai_config.get("model") or ""),
            placeholder="输入模型名称",
            min_width=280,
        )
        self.testSpinner = create_ai_test_spinner(c)
        self.testBtn = make_button("测试", c, icon=FluentIcon.SEND)
        self.promptEdit = PlainTextEdit(c)
        self.promptEdit.setPlaceholderText("留空使用默认预填与复核提示词...")
        self.promptEdit.setMinimumHeight(140)
        self.promptEdit.setMaximumHeight(190)
        self.promptEdit.setPlainText(self._default_prompt)

        align_right = Qt.AlignmentFlag.AlignRight
        vbox(
            c,
            margins=(48, 12, 48, 14),
            spacing=12,
            items=(
                hbox(items=(BodyLabel("AI 供应商协议", c), None, self.protocolCombo)),
                hbox(items=(BodyLabel("Base URL", c), None, self.baseUrlEdit)),
                hbox(items=(BodyLabel("API Key", c), None, self.apiKeyEdit)),
                hbox(items=(BodyLabel("模型 ID", c), None, self.modelEdit)),
                hbox(
                    items=(
                        BodyLabel("测试 AI 连接", c),
                        None,
                        (self.testSpinner, 0, align_right),
                        6,
                        (self.testBtn, 0, align_right),
                    )
                ),
                vbox(
                    margins=(0, 4, 0, 0),
                    spacing=6,
                    items=(BodyLabel("系统提示词", c), self.promptEdit),
                ),
            ),
        )
        self.addGroupWidget(self._groupContainer)
        self.setExpand(False)

    def _bind_events(self) -> None:
        self.modeCombo.currentIndexChanged.connect(self._on_mode_changed)
        self.protocolCombo.currentIndexChanged.connect(
            lambda: self._save_and_emit(
                provider="custom", api_protocol=get_combo_ai_protocol(self.protocolCombo)
            )
        )
        self.baseUrlEdit.editingFinished.connect(
            lambda: self._save_and_emit(base_url=self.baseUrlEdit.text())
        )
        self.apiKeyEdit.editingFinished.connect(
            lambda: self._save_and_emit(api_key=self.apiKeyEdit.text())
        )
        self.modelEdit.editingFinished.connect(
            lambda: self._save_and_emit(model=self.modelEdit.text().strip())
        )
        self.promptEdit.textChanged.connect(self._on_prompt_changed)
        self.testBtn.clicked.connect(self._on_test_clicked)

    def _save_and_emit(self, **kwargs: Any) -> None:
        if self._loading:
            return
        self._ai_settings.save_settings(**kwargs)
        self._emit_configuration()

    def current_mode(self) -> str:
        raw = str(self.modeCombo.currentData() or _MODE_MANUAL).strip().lower()
        return _MODE_AI if raw == _MODE_AI else _MODE_MANUAL

    def is_ai_mode(self) -> bool:
        return self.current_mode() == _MODE_AI

    def set_mode(self, mode: str) -> None:
        normalized = _MODE_AI if str(mode or "").strip().lower() == _MODE_AI else _MODE_MANUAL
        set_combo_by_data(self.modeCombo, normalized, fallback_index=-1)

    def prompt_text(self) -> str:
        return self.promptEdit.toPlainText().strip() or self._default_prompt

    def _emit_configuration(self) -> None:
        self.configurationChanged.emit(
            {
                "ai_mode": "provider",
                "ai_config_mode": "override",
                "ai_provider": "custom",
                "ai_api_key": self.apiKeyEdit.text().strip(),
                "ai_base_url": self.baseUrlEdit.text().strip(),
                "ai_api_protocol": get_combo_ai_protocol(self.protocolCombo),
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
        cfg.ai_api_protocol = get_combo_ai_protocol(self.protocolCombo)
        cfg.ai_model = self.modelEdit.text().strip()
        cfg.scheduled_ai_review_system_prompt = self.prompt_text()

    def apply_config(self, cfg: RuntimeConfig) -> None:
        fields = resolve_ai_fields(cfg, self._ai_settings)
        custom_prompt = str(getattr(cfg, "scheduled_ai_review_system_prompt", "") or "").strip()
        self._system_prompt = custom_prompt or self._default_prompt
        mode = (
            _MODE_AI if bool(getattr(cfg, "scheduled_ai_review_enabled", False)) else _MODE_MANUAL
        )
        self._loading = True
        try:
            with block_signals(
                self.protocolCombo,
                self.baseUrlEdit,
                self.apiKeyEdit,
                self.modelEdit,
                self.promptEdit,
                self.modeCombo,
            ):
                set_combo_by_data(
                    self.protocolCombo, normalize_ui_ai_protocol(fields["api_protocol"])
                )
                self.baseUrlEdit.setText(fields["base_url"])
                self.apiKeyEdit.setText(fields["api_key"])
                self.modelEdit.setText(fields["model"])
                self.promptEdit.setPlainText(self._system_prompt)
                set_combo_by_data(self.modeCombo, mode)
            self._sync_mode_state(mode, update_expand=True)
        finally:
            self._loading = False

    def _set_test_loading(self, loading: bool) -> None:
        self.testSpinner.setVisible(loading)
        self.testBtn.setEnabled(not loading)

    def _on_test_clicked(self) -> None:
        if self._loading:
            return
        self._test_helper.start(
            self._set_test_loading,
            self._on_ai_test_finished,
            api_key=self.apiKeyEdit.text(),
            base_url=self.baseUrlEdit.text(),
            api_protocol=get_combo_ai_protocol(self.protocolCombo),
            model=self.modelEdit.text().strip(),
        )

    def _on_ai_test_finished(self, success: bool, message: str) -> None:
        self._test_helper.finish(success, message, self._set_test_loading)


__all__ = ["ScheduledAIReviewSettingCard"]
