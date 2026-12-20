from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget
from qfluentwidgets import ComboBox, LineEdit
from surveycore.core.questions.config import QuestionEntry
from surveycore.providers.contracts import SurveyQuestionMeta

from CI.unit_tests.app._helpers import init_wizard_host_maps
from software.ui.pages.workbench.question_editor.constants import _get_entry_type_label
from software.ui.pages.workbench.question_editor.location_options import AUTO_LOCATION_TEXT
from software.ui.pages.workbench.question_editor.wizard_cards import WizardCardsMixin
from software.ui.pages.workbench.question_editor.wizard_logic_tree import LogicTreeState
from software.ui.pages.workbench.question_editor.wizard_sections_location import (
    WizardSectionsLocationMixin,
)


def _media(scope: str, url: str, index: int | None = None) -> dict:
    return {
        "kind": "image",
        "scope": scope,
        "source_url": url,
        "label": "",
        **({} if index is None else {"index": index}),
    }


class _Host(WizardCardsMixin, WizardSectionsLocationMixin):
    def __init__(self) -> None:
        init_wizard_host_maps(self)
        self.info = [
            SurveyQuestionMeta(
                num=11,
                display_num=21,
                title="题干",
                option_texts=["甲", ""],
                row_texts=["", "第二行"],
                question_media=[
                    _media("title", "https://example.com/title.png"),
                    _media("option", "https://example.com/opt.png", 1),
                    _media("row", "https://example.com/row.png", 0),
                ],
                slider_min="3",
                slider_max="2",
                required=True,
                has_display_condition=True,
                has_dependent_display_logic=True,
                has_jump=True,
            )
        ]
        self.entries = [QuestionEntry("single", [1, 2], question_num=11)]
        self._entry_snapshots = [
            QuestionEntry("single", [9, 8], question_num=88, attached_option_selects=[{"x": 1}])
        ]
        self._logic_tree_state = LogicTreeState(
            has_unknown_logic=False,
            inbound_summary={0: "来自第1题"},
            outbound_summary={0: "跳到第2题"},
        )

    def _navigate_to_question(self, question_idx: int, animate: bool = False) -> None:
        del question_idx, animate

    def get_multi_text_blank_modes(self):
        return {}

    def _refresh_ratio_preview_label(self, label, sliders, option_names, prefix: str) -> None:
        label.setText(f"{prefix}{','.join(option_names)}={sum(s.value() for s in sliders)}")


def test_helper_methods_cover_weights_labels_media_badges_and_restore(qtbot) -> None:
    host, parent = _Host(), QWidget()
    qtbot.addWidget(parent)
    assert host._resolve_matrix_weights(
        QuestionEntry("matrix", [[0, 2], [3]], custom_weights=[[1, -2, 9]], rows=2), 2, 2
    ) == [[1.0, 0.0], [1.0, 0.0]]
    assert host._resolve_matrix_weights(QuestionEntry("matrix", [0, 0, 3], rows=2), 2, 2) == [
        [1.0, 1.0],
        [1.0, 1.0],
    ]
    assert host._format_question_label(0) == "第21题"
    assert host.entries[0].question_num == 11
    assert host._media_items_for(0, "title")[0]["scope"] == "title"
    assert host._display_text_for_option(0, 1, "") == "选项 2"
    assert host._display_text_for_row(0, 0, "") == "第 1 行"
    assert host._resolve_slider_bounds(0, QuestionEntry("slider", [1], custom_weights=[8])) == (
        3,
        8,
    )
    badges = host._build_header_badges(
        0, QuestionEntry("single", [1], question_num=11), host.info[0], parent
    )
    assert [b.text() for b in badges] == [
        "单选题",
        "必答",
        "图片题",
        "条件显示",
        "控制后续",
        "跳题",
    ]
    host.entries[0].question_num, host.entries[0].attached_option_selects = 999, []
    host._restore_entries()
    assert host.entries[0].question_num == 88 and host.entries[0].attached_option_selects == [
        {"x": 1}
    ]


def test_location_entry_and_attached_select_section(qtbot) -> None:
    host, parent = _Host(), QWidget()
    host.info[0] = SurveyQuestionMeta(
        num=1,
        title="您所在的地区",
        type_code="1",
        is_text_like=True,
        is_location=True,
        required=True,
    )
    host.entries[0] = QuestionEntry(
        "text", [1.0], texts=["无"], question_num=1, question_title="您所在的地区", is_location=True
    )
    qtbot.addWidget(parent)
    card = host._build_entry_card(0, host.entries[0], parent)
    qtbot.addWidget(card)
    assert _get_entry_type_label(host.entries[0]) == "地区题"
    assert host._build_header_badges(0, host.entries[0], host.info[0], parent)[0].text() == "地区题"
    assert 0 not in host.text_edit_map and 0 not in host.text_add_btn_map
    assert all(e.placeholderText() != "候选答案" for e in card.findChildren(LineEdit))
    assert len(card.findChildren(ComboBox)) == 3 and 0 in host.location_combo_map

    province_combo, city_combo, area_combo = host.location_combo_map[0]
    assert province_combo.itemText(0) == AUTO_LOCATION_TEXT
    assert city_combo.count() == 1 and area_combo.count() == 1
    province_combo.setCurrentIndex(1)
    qtbot.wait(20)
    assert city_combo.count() == 2
    city_combo.setCurrentIndex(
        next(i for i in range(city_combo.count()) if city_combo.itemText(i) == "北京市")
    )
    qtbot.wait(20)
    assert area_combo.count() > 1
    assert any(area_combo.itemText(i) == "东城区" for i in range(area_combo.count()))

    host2, card2 = _Host(), QWidget()
    host2.entries[0] = QuestionEntry(
        "single",
        [1, 2],
        question_num=11,
        attached_option_selects=[
            dict(
                option_index=1,
                option_text="很长很长的选项文本",
                select_options=["A", "B"],
                weights=[0, 4],
            ),
            dict(option_index=2, option_text="坏数据", select_options=[]),
        ],
    )
    qtbot.addWidget(card2)
    host2._build_attached_select_section(0, host2.entries[0], card2, QVBoxLayout(card2))
    stored = host2.attached_select_slider_map[0][0]
    assert stored["option_index"] == 1 and stored["select_options"] == ["A", "B"]
    assert [s.value() for s in stored["sliders"]] == [0, 4]
