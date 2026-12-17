from __future__ import annotations

import copy
from collections.abc import Sequence
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QStackedWidget, QWidget
from qfluentwidgets import SegmentedWidget
from surveycore.providers.contracts import SurveyQuestionMeta, ensure_survey_question_metas

from software.ui.helpers.theme_style import (
    apply_segmented_item_style,
    apply_transparent_stacked_widget,
    apply_transparent_surface,
)
from software.ui.pages.workbench.shared.layout_helpers import hbox, vbox

from .dimension_panel import DimensionGroupingPanel
from .rule_panel import ConditionRulePanel


class QuestionStrategyPage(QWidget):
    strategyChanged = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        apply_transparent_surface(self)
        self._build_ui()

    def _build_ui(self) -> None:
        self.segmented = SegmentedWidget(self)
        self.segmented.addItem(routeKey="rules", text="条件规则")
        self.segmented.addItem(routeKey="dimensions", text="维度分组")
        self.segmented.setFixedHeight(34)
        self.segmented.setItemFontSize(14)
        apply_segmented_item_style(self.segmented)

        self.stack = QStackedWidget(self)
        apply_transparent_stacked_widget(self.stack)
        self.rule_panel = ConditionRulePanel(self.stack)
        self.dimension_panel = DimensionGroupingPanel(self.stack)
        self.stack.addWidget(self.rule_panel)
        self.stack.addWidget(self.dimension_panel)

        vbox(
            self,
            margins=(0, 2, 0, 0),
            spacing=12,
            items=(hbox(margins=0, items=(self.segmented, None)), (self.stack, 1)),
        )

        self.segmented.currentItemChanged.connect(self._on_segment_changed)
        self.rule_panel.changed.connect(self.strategyChanged.emit)
        self.dimension_panel.changed.connect(self.strategyChanged.emit)
        self.segmented.setCurrentItem("rules")
        self.stack.setCurrentWidget(self.rule_panel)

    def _on_segment_changed(self, route_key: str) -> None:
        self.stack.setCurrentWidget(
            self.dimension_panel if route_key == "dimensions" else self.rule_panel
        )

    def set_questions_info(self, info: Sequence[SurveyQuestionMeta]) -> None:
        questions = ensure_survey_question_metas(info or [])
        self.rule_panel.set_questions_info(questions)
        self.dimension_panel.set_entries(self.dimension_panel._entries, questions)

    def set_entries(
        self, entries: Sequence[Any], info: Sequence[SurveyQuestionMeta] | None = None
    ) -> None:
        self.dimension_panel.set_entries(entries, info)

    def get_entries(self) -> list[Any]:
        return copy.deepcopy(self.dimension_panel._entries)

    def set_rules(self, rules: Sequence[dict[str, Any]]) -> None:
        self.rule_panel.set_rules(rules)

    def get_rules(self) -> list[dict[str, Any]]:
        return self.rule_panel.get_rules()

    def set_dimension_groups(self, groups: Sequence[Any]) -> None:
        self.dimension_panel.set_dimension_groups(groups)

    def get_dimension_groups(self) -> list[str]:
        return self.dimension_panel.get_dimension_groups()
