from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, CardWidget, ComboBox
from surveycore.core.questions.config import QuestionEntry

from software.ui.helpers.theme_style import apply_font
from software.ui.pages.workbench.shared.layout_helpers import hbox, vbox

from .location_options import (
    AUTO_LOCATION_TEXT,
    LocationNode,
    _normalize_area_display_name,
    _normalize_province_display_name,
    load_location_provinces,
)
from .utils import _apply_label_color


def _select_combo_by_text(combo: ComboBox, target: str) -> None:
    idx = 0
    if target:
        for i in range(combo.count()):
            if combo.itemText(i) == target:
                idx = i
                break
    combo.setCurrentIndex(idx)


class WizardSectionsLocationMixin:
    if TYPE_CHECKING:
        location_combo_map: dict[int, list[ComboBox]]

    def _build_location_section(
        self, idx: int, entry: QuestionEntry, card: CardWidget, card_layout: QVBoxLayout
    ) -> None:
        saved_parts = [
            str(item or "").strip() for item in list(getattr(entry, "location_parts", []) or [])[:3]
        ]
        container = QWidget(card)
        container.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        province_combo, city_combo, area_combo = (
            ComboBox(container),
            ComboBox(container),
            ComboBox(container),
        )
        for combo in (province_combo, city_combo, area_combo):
            combo.setMinimumWidth(150)
            combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            combo.addItem(AUTO_LOCATION_TEXT, userData="")

        for province in load_location_provinces():
            province_combo.addItem(
                str(
                    province.get("display_name")
                    or _normalize_province_display_name(province.get("name"))
                    or province.get("name")
                    or ""
                ).strip(),
                userData=province,
            )
        area_combo.setText(AUTO_LOCATION_TEXT)

        groups = []
        for label_text, combo in (
            ("省份", province_combo),
            ("城市", city_combo),
            ("区县", area_combo),
        ):
            group = QWidget(container)
            label = BodyLabel(label_text, group)
            apply_font(label, px=12)
            _apply_label_color(label, "#666666", "#bfbfbf")
            vbox(group, margins=0, spacing=3, items=(label, combo))
            groups.append((group, 1, Qt.AlignmentFlag.AlignTop))
        vbox(
            container,
            margins=(0, 2, 0, 0),
            spacing=8,
            items=(hbox(margins=0, spacing=10, items=groups),),
        )
        card_layout.addWidget(container)

        def populate_areas(city_data: LocationNode | None, preferred: str = "") -> None:
            area_combo.clear()
            area_combo.addItem(AUTO_LOCATION_TEXT, userData="")
            if isinstance(city_data, dict):
                for area in list(city_data.get("areas") or []):
                    if isinstance(area, dict) and (
                        name := _normalize_area_display_name(area.get("name"))
                    ):
                        area_combo.addItem(name, userData=area)
            _select_combo_by_text(area_combo, _normalize_area_display_name(preferred))

        def populate_cities(
            province_data: LocationNode | None, preferred_city: str = "", preferred_area: str = ""
        ) -> None:
            city_combo.clear()
            city_combo.addItem(AUTO_LOCATION_TEXT, userData="")
            if isinstance(province_data, dict):
                for city in list(province_data.get("cities") or []):
                    if isinstance(city, dict) and (
                        name := str(city.get("display_name") or city.get("name") or "").strip()
                    ):
                        city_combo.addItem(name, userData=city)
            _select_combo_by_text(city_combo, str(preferred_city or "").strip())
            populate_areas(city_combo.currentData(), preferred_area)

        province_combo.currentIndexChanged.connect(
            lambda _i: populate_cities(province_combo.currentData())
        )
        city_combo.currentIndexChanged.connect(lambda _i: populate_areas(city_combo.currentData()))

        if saved_parts and saved_parts[0]:
            _select_combo_by_text(province_combo, saved_parts[0])
        populate_cities(
            province_combo.currentData(),
            saved_parts[1] if len(saved_parts) > 1 else "",
            saved_parts[2] if len(saved_parts) > 2 else "",
        )
        self.location_combo_map[idx] = [province_combo, city_combo, area_combo]
