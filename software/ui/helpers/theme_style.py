from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QWidget
from qfluentwidgets import ScrollArea, isDarkTheme


def apply_transparent_surface(widget: QWidget, *, borderless: bool = False) -> None:
    widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
    widget.setAutoFillBackground(False)
    if borderless:
        widget.setStyleSheet("background: transparent; border: none;")


def apply_transparent_scroll_area(scroll: ScrollArea) -> None:
    scroll.enableTransparentBackground()
    viewport = scroll.viewport()
    if viewport is not None:
        viewport.setAutoFillBackground(False)
        viewport.setStyleSheet("background: transparent;")


def apply_transparent_stacked_widget(stack: QWidget) -> None:
    stack.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
    stack.setAutoFillBackground(False)
    class_name = type(stack).__name__
    stack.setStyleSheet(f"{class_name} {{ background: transparent; border: none; }}")


def apply_font(
    widget: QWidget,
    *,
    px: int | None = None,
    weight: QFont.Weight | None = None,
    bold: bool = False,
    letter_spacing: float | None = None,
) -> None:
    font_getter = getattr(widget, "font", None)
    font_setter = getattr(widget, "setFont", None)
    if not callable(font_getter) or not callable(font_setter):
        return
    font = font_getter()
    if px is not None:
        font.setPixelSize(px)
    if weight is not None:
        font.setWeight(weight)
    elif bold:
        font.setBold(True)
    if letter_spacing is not None:
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, letter_spacing)
    font_setter(font)


def apply_text_color(widget: QWidget, light: str, dark: str) -> None:
    setter = getattr(widget, "setTextColor", None)
    if callable(setter):
        setter(QColor(light), QColor(dark))
        return
    palette_getter = getattr(widget, "palette", None)
    palette_setter = getattr(widget, "setPalette", None)
    if not callable(palette_getter) or not callable(palette_setter):
        return
    color_hex = dark if isDarkTheme() else light
    palette = palette_getter()
    palette.setColor(QPalette.ColorRole.WindowText, QColor(color_hex))
    palette_setter(palette)


def apply_muted_text_color(widget: QWidget, *, subtle: bool = False) -> None:
    if subtle:
        apply_text_color(widget, "#7a7a7a", "#9e9e9e")
    else:
        apply_text_color(widget, "#606060", "#a6a6a6")


def apply_accent_text_color(widget: QWidget, color: str | None = None) -> None:
    if color:
        apply_text_color(widget, color, color)
    else:
        apply_text_color(widget, "#0078d4", "#60cdff")


def apply_warning_text_color(widget: QWidget) -> None:
    apply_text_color(widget, "#d46b08", "#ffb74d")


def apply_error_text_color(widget: QWidget) -> None:
    apply_text_color(widget, "#c42b1c", "#ff6b6b")


def apply_log_terminal_style(editor: QWidget, *, dark: bool) -> None:
    if dark:
        editor.setStyleSheet(
            "PlainTextEdit {"
            " background-color: #1a1a1a;"
            " color: #d1d5db;"
            " border: 1px solid #333;"
            " border-radius: 6px;"
            " padding: 8px;"
            " selection-background-color: #3b82f6;"
            "}"
        )
    else:
        editor.setStyleSheet(
            "PlainTextEdit {"
            " background-color: #f8f9fa;"
            " color: #1f2937;"
            " border: 1px solid #e0e0e0;"
            " border-radius: 6px;"
            " padding: 8px;"
            " selection-background-color: #3b82f6;"
            "}"
        )


def apply_media_frame_style(
    widget: QWidget,
    *,
    padding: int = 4,
    radius: int = 8,
    alpha: float = 0.24,
) -> None:
    widget.setStyleSheet(
        f"border: 1px solid rgba(128, 128, 128, {alpha});"
        f" border-radius: {radius}px;"
        f" padding: {padding}px;"
    )


def apply_icon_badge_style(widget: QWidget) -> None:
    widget.setStyleSheet(
        "QWidget { background-color: rgba(0, 120, 212, 0.12); border-radius: 10px; }"
    )


def apply_brand_accent_bar_style(widget: QWidget, color: str) -> None:
    widget.setStyleSheet(f"background-color: {color};")


def apply_splitter_handle_style(splitter: QWidget) -> None:
    splitter.setStyleSheet(
        "QSplitter::handle { background: rgba(128, 128, 128, 0.16); }"
        "QSplitter::handle:hover { background: rgba(0, 120, 212, 0.35); }"
    )


def apply_search_popup_style(
    popup: QWidget,
    viewport: QWidget | None,
    *,
    background: str,
    border: str,
) -> None:
    popup.setStyleSheet(
        f"QFrame#wizardSearchPopup {{ background: {background};"
        f" border: 1px solid {border}; border-radius: 10px; }}"
    )
    if viewport is not None:
        viewport.setStyleSheet(f"background: {background}; border: none;")


def apply_config_drawer_style(
    drawer: QWidget,
    card: QWidget,
    *,
    dark: bool,
) -> None:
    if dark:
        panel_bg = "rgba(31, 31, 31, 0.7)"
        card_bg = "rgba(42, 42, 42, 0.7)"
        border = "#333333"
    else:
        panel_bg = "rgba(244, 244, 245, 0.7)"
        card_bg = "rgba(255, 255, 255, 0.7)"
        border = "#e5e7eb"
    drawer.setStyleSheet(
        f"#configDrawer {{ background-color: {panel_bg}; }}"
        " #configDrawer QLabel { background: transparent; }"
        " #configDrawerOverlay { background-color: rgba(0, 0, 0, 0.3); }"
    )
    card.setStyleSheet(
        f"#configDrawerCard {{ background-color: {card_bg};"
        f" border: 1px solid {border}; border-radius: 8px; }}"
    )


def apply_dimension_section_style(widget: QWidget) -> None:
    if isDarkTheme():
        badge_bg = "rgba(255, 255, 255, 0.06)"
        badge_border = "rgba(255, 255, 255, 0.08)"
    else:
        badge_bg = "rgba(0, 0, 0, 0.05)"
        badge_border = "rgba(0, 0, 0, 0.08)"
    widget.setStyleSheet(
        "QWidget#dimensionSectionHeader { background: transparent; }"
        f" QWidget#dimensionSectionHeader QLabel#countLabel {{"
        f" background-color: {badge_bg};"
        f" border: 1px solid {badge_border};"
        " border-radius: 10px; padding: 2px 10px; }"
    )


def apply_segmented_item_style(widget: QWidget) -> None:
    widget.setStyleSheet("SegmentedItem{min-width:96px; min-height:34px; padding:10px 24px;}")


def apply_splash_label_styles(
    title_label: QWidget,
    version_label: QWidget,
    *,
    title_color: str,
    title_font_size: int,
    version_color: str,
    version_font_size: int,
    badge_bg: str,
    badge_radius: int,
    pad_vertical: int,
    pad_horizontal: int,
) -> None:
    title_label.setStyleSheet(
        f"color: {title_color}; font-size: {title_font_size}px;"
        " font-weight: bold; font-family: 'Microsoft YaHei UI';"
    )
    version_label.setStyleSheet(
        f"color: {version_color}; font-size: {version_font_size}px;"
        " font-family: 'Microsoft YaHei UI';"
        f" background-color: {badge_bg}; border-radius: {badge_radius}px;"
        f" padding: {pad_vertical}px {pad_horizontal}px;"
    )


def apply_media_placeholder_style(widget: QWidget) -> None:
    apply_font(widget, px=12)
    apply_media_frame_style(widget, padding=0, radius=6, alpha=0.24)
    apply_muted_text_color(widget, subtle=True)


def apply_disabled_aware_text_color(
    label: QWidget,
    *,
    active_light: str,
    active_dark: str,
) -> None:
    active_color = active_dark if isDarkTheme() else active_light
    disabled_color = "#7f7f7f" if isDarkTheme() else "#9a9a9a"
    label.setStyleSheet(
        f"QLabel {{ color: {active_color}; }} QLabel:disabled {{ color: {disabled_color}; }}"
    )
