from typing import TypedDict

from PySide6.QtWidgets import QWidget
from qfluentwidgets import LineEdit, PlainTextEdit, PushButton
from surveycore.models import OptionFillText

from software.ui.widgets.no_wheel import NoWheelSlider

from .fill_mode_selector import FillModeSelector, _AiFlagProxy, _ModeGroupProxy

type Weights = list[float] | list[int] | list[list[int]]
type TextEditsValue = list[LineEdit] | list[list[LineEdit]]


class OptionFillState(TypedDict, total=False):
    edits: list[LineEdit]
    edit: PlainTextEdit
    add_btn: PushButton
    rows_container: QWidget
    symbolic_edit: LineEdit
    initial_texts: list[str]
    initial_text: str
    initial_value: OptionFillText
    group: _ModeGroupProxy
    min_edit: LineEdit
    max_edit: LineEdit
    ai_cb: _AiFlagProxy
    selector: FillModeSelector


class AttachedSelect(TypedDict):
    option_index: int
    option_text: str
    select_options: list[str]


class AttachedSelectConfig(AttachedSelect):
    sliders: list[NoWheelSlider]


class AttachedSelectResult(AttachedSelect):
    weights: list[int]
