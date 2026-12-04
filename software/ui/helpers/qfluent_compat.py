from __future__ import annotations

from typing import Any, cast

from PySide6.QtCore import QDynamicPropertyChangeEvent, QEvent, QObject
from PySide6.QtWidgets import QApplication, QWidget
from qfluentwidgets import Theme, qconfig
from qfluentwidgets.common import style_sheet as _qfw_style_sheet

_QSS_CACHE_INSTALLED = False
_RAW_QSS_CACHE: dict[str, str] = {}
_RENDERED_QSS_CACHE: dict[tuple[str, str, str, tuple[str, ...]], str] = {}
_SHEET_RENDER_CACHE: dict[tuple[str, str, str, tuple[str, ...]], str] = {}
_SHARED_STYLE_WATCHER: QObject | None = None


class _CombinedStyleSheetWatcher(QObject):
    def eventFilter(self, obj: QObject, e: QEvent) -> bool:
        ev_type = e.type()
        if ev_type == QEvent.Type.Paint:
            if isinstance(obj, QWidget) and obj.property("dirty-qss"):
                obj.setProperty("dirty-qss", False)
                manager = _qfw_style_sheet.styleSheetManager
                if obj in manager.widgets:
                    obj.setStyleSheet(_qfw_style_sheet.getStyleSheet(manager.source(obj)))
        elif ev_type == QEvent.Type.DynamicPropertyChange and isinstance(obj, QWidget):
            prop_event = cast(QDynamicPropertyChangeEvent, e)
            name = bytes(prop_event.propertyName().data()).decode()
            custom_cls = _qfw_style_sheet.CustomStyleSheet
            if name in (custom_cls.LIGHT_QSS_KEY, custom_cls.DARK_QSS_KEY):
                _qfw_style_sheet.addStyleSheet(obj, custom_cls(obj))
        return False


def _current_qss_theme_key(theme: Theme) -> tuple[str, str, tuple[str, ...]]:
    resolved = qconfig.theme if theme == Theme.AUTO else theme
    color_val = qconfig.themeColor.value
    color_name = color_val.name() if hasattr(color_val, "name") else str(color_val)
    fonts = tuple(qconfig.get(qconfig.fontFamilies) or ())
    return str(resolved), color_name, fonts


def install_qfluent_stylesheet_cache() -> None:
    global _QSS_CACHE_INSTALLED, _SHARED_STYLE_WATCHER
    if _QSS_CACHE_INSTALLED:
        return
    _QSS_CACHE_INSTALLED = True

    style_mod: Any = _qfw_style_sheet
    orig_from_file = style_mod.getStyleSheetFromFile
    orig_render_qss = style_mod.renderQss
    orig_get_sheet = style_mod.getStyleSheet
    fluent_sheet_cls = style_mod.FluentStyleSheet
    sheet_file_cls = style_mod.StyleSheetFile
    compose_cls = style_mod.StyleSheetCompose
    custom_cls = style_mod.CustomStyleSheet
    manager_cls = style_mod.StyleSheetManager

    def _cached_from_file(file: Any) -> str:
        if isinstance(file, str) and file.startswith(":/"):
            cached = _RAW_QSS_CACHE.get(file)
            if cached is not None:
                return cached
            content = orig_from_file(file)
            _RAW_QSS_CACHE[file] = content
            return content
        return orig_from_file(file)

    def _cached_render_qss(qss: str) -> str:
        resolved, color_name, fonts = _current_qss_theme_key(Theme.AUTO)
        cache_key = (qss, resolved, color_name, fonts)
        cached = _RENDERED_QSS_CACHE.get(cache_key)
        if cached is not None:
            return cached
        rendered = orig_render_qss(qss)
        if len(_RENDERED_QSS_CACHE) >= 512:
            _RENDERED_QSS_CACHE.clear()
        _RENDERED_QSS_CACHE[cache_key] = rendered
        return rendered

    def _cached_get_style_sheet(source: Any, theme: Theme = Theme.AUTO) -> str:
        if isinstance(source, str):
            source = sheet_file_cls(source)
        if isinstance(source, (fluent_sheet_cls, sheet_file_cls)):
            resolved, color_name, fonts = _current_qss_theme_key(theme)
            path = source.path(theme)
            if isinstance(path, str) and path.startswith(":/"):
                cache_key = (path, resolved, color_name, fonts)
                cached = _SHEET_RENDER_CACHE.get(cache_key)
                if cached is not None:
                    return cached
                rendered = _cached_render_qss(_cached_from_file(path))
                if len(_SHEET_RENDER_CACHE) >= 512:
                    _SHEET_RENDER_CACHE.clear()
                _SHEET_RENDER_CACHE[cache_key] = rendered
                return rendered
        return orig_get_sheet(source, theme)

    def _fast_register(self: Any, source: Any, widget: QWidget, reset: bool = True) -> None:
        global _SHARED_STYLE_WATCHER
        if isinstance(source, str):
            source = sheet_file_cls(source)
        if widget not in self.widgets:
            if _SHARED_STYLE_WATCHER is None:
                _SHARED_STYLE_WATCHER = _CombinedStyleSheetWatcher()
            widget.installEventFilter(_SHARED_STYLE_WATCHER)
            self.widgets[widget] = compose_cls([source, custom_cls(widget)])
            return
        if not reset:
            self.source(widget).add(source)
        else:
            self.widgets[widget] = compose_cls([source, custom_cls(widget)])

    style_mod.getStyleSheetFromFile = _cached_from_file
    style_mod.renderQss = _cached_render_qss
    style_mod.getStyleSheet = _cached_get_style_sheet
    manager_cls.register = _fast_register


class QFluentCompat:
    @staticmethod
    def set_indeterminate_progress_active(ring, active: bool) -> None:
        set_indeterminate_progress_ring_active(ring, active)

    @staticmethod
    def mask_parent(parent: QWidget | None) -> QWidget:
        return resolve_mask_dialog_parent(parent)


def set_indeterminate_progress_ring_active(ring, active: bool) -> None:
    if active and not ring.property("surveycontroller_active"):
        ring.start()
        ring.setProperty("surveycontroller_active", True)
    elif not active and ring.property("surveycontroller_active"):
        ring.stop()
        ring.setProperty("surveycontroller_active", False)
    ring.setVisible(bool(active))


def resolve_mask_dialog_parent(parent: QWidget | None) -> QWidget:
    if parent is not None:
        return parent.window()
    active = QApplication.activeWindow()
    if active is None:
        raise ValueError("弹窗必须指定所属窗口")
    return active
