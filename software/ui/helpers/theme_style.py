from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QWidget
from qfluentwidgets import ScrollArea, isDarkTheme

from software.ui.helpers.qfluent_compat import install_qfluent_stylesheet_cache

install_qfluent_stylesheet_cache()


def apply_transparent_surface(widget: QWidget, *, borderless: bool = False) -> None:
    widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
    widget.setAutoFillBackground(False)
    if borderless:
        widget.setStyleSheet("background: transparent; border: none;")


def apply_transparent_scroll_area(scroll: ScrollArea) -> None:
    scroll.enableTransparentBackground()
    if (viewport := scroll.viewport()) is not None:
        viewport.setAutoFillBackground(False)
        viewport.setStyleSheet("background: transparent;")


def apply_transparent_stacked_widget(stack: QWidget) -> None:
    apply_transparent_surface(stack)
    stack.setStyleSheet(f"{type(stack).__name__} {{ background: transparent; border: none; }}")


def apply_font(
    widget: QWidget,
    *,
    px: int | None = None,
    weight: QFont.Weight | None = None,
    bold: bool = False,
    letter_spacing: float | None = None,
) -> None:
    font_getter, font_setter = getattr(widget, "font", None), getattr(widget, "setFont", None)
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
    if callable(setter := getattr(widget, "setTextColor", None)):
        setter(QColor(light), QColor(dark))
        return
    getter, setter = getattr(widget, "palette", None), getattr(widget, "setPalette", None)
    if callable(getter) and callable(setter):
        palette = getter()
        palette.setColor(QPalette.ColorRole.WindowText, QColor(dark if isDarkTheme() else light))
        setter(palette)


def apply_muted_text_color(widget: QWidget, *, subtle: bool = False) -> None:
    apply_text_color(widget, *("#7a7a7a", "#9e9e9e") if subtle else ("#606060", "#a6a6a6"))


def apply_accent_text_color(widget: QWidget, color: str | None = None) -> None:
    apply_text_color(widget, *(color, color) if color else ("#0078d4", "#60cdff"))


def apply_warning_text_color(widget: QWidget) -> None:
    apply_text_color(widget, "#d46b08", "#ffb74d")


def apply_error_text_color(widget: QWidget) -> None:
    apply_text_color(widget, "#c42b1c", "#ff6b6b")


def apply_log_terminal_style(editor: QWidget, *, dark: bool) -> None:
    bg, fg, border = ("#1a1a1a", "#d1d5db", "#333") if dark else ("#f8f9fa", "#1f2937", "#e0e0e0")
    editor.setStyleSheet(
        f"PlainTextEdit {{ background-color: {bg}; color: {fg}; border: 1px solid {border};"
        " border-radius: 6px; padding: 8px; selection-background-color: #3b82f6; }"
    )


def apply_media_frame_style(
    widget: QWidget, *, padding: int = 4, radius: int = 8, alpha: float = 0.24
) -> None:
    widget.setStyleSheet(
        f"border: 1px solid rgba(128, 128, 128, {alpha});"
        f" border-radius: {radius}px; padding: {padding}px;"
    )


def apply_brand_accent_bar_style(widget: QWidget, color: str) -> None:
    widget.setStyleSheet(f"background-color: {color};")


def apply_splitter_handle_style(splitter: QWidget) -> None:
    splitter.setStyleSheet(
        "QSplitter::handle { background: rgba(128, 128, 128, 0.16); }"
        "QSplitter::handle:hover { background: rgba(0, 120, 212, 0.35); }"
    )


def apply_search_popup_style(
    popup: QWidget, viewport: QWidget | None, *, background: str, border: str
) -> None:
    popup.setStyleSheet(
        f"QFrame#wizardSearchPopup {{ background: {background};"
        f" border: 1px solid {border}; border-radius: 10px; }}"
    )
    if viewport is not None:
        viewport.setStyleSheet(f"background: {background}; border: none;")


def apply_config_drawer_style(drawer: QWidget, card: QWidget, *, dark: bool) -> None:
    panel_bg, card_bg, border = (
        ("rgba(31, 31, 31, 0.7)", "rgba(42, 42, 42, 0.7)", "#333333")
        if dark
        else ("rgba(244, 244, 245, 0.7)", "rgba(255, 255, 255, 0.7)", "#e5e7eb")
    )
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
    bg, border = (
        ("rgba(255, 255, 255, 0.06)", "rgba(255, 255, 255, 0.08)")
        if isDarkTheme()
        else ("rgba(0, 0, 0, 0.05)", "rgba(0, 0, 0, 0.08)")
    )
    widget.setStyleSheet(
        "QWidget#dimensionSectionHeader { background: transparent; }"
        f" QWidget#dimensionSectionHeader QLabel#countLabel {{"
        f" background-color: {bg}; border: 1px solid {border};"
        " border-radius: 10px; padding: 2px 10px; }"
    )


def apply_segmented_item_style(widget: QWidget) -> None:
    widget.setStyleSheet("SegmentedItem{min-width:80px; min-height:26px; padding:4px 16px;}")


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
        f" font-family: 'Microsoft YaHei UI'; background-color: {badge_bg};"
        f" border-radius: {badge_radius}px; padding: {pad_vertical}px {pad_horizontal}px;"
    )


def apply_media_placeholder_style(widget: QWidget) -> None:
    apply_font(widget, px=12)
    apply_media_frame_style(widget, padding=0, radius=6, alpha=0.24)
    apply_muted_text_color(widget, subtle=True)
