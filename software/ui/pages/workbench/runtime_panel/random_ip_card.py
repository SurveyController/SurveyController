from __future__ import annotations

import logging
from typing import Any, cast

from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import QGraphicsEffect, QWidget
from qfluentwidgets import (
    BodyLabel,
    ComboBox,
    ExpandGroupSettingCard,
    FluentIcon,
    IconInfoBadge,
    IndeterminateProgressRing,
    IndicatorPosition,
    InfoBarPosition,
    InfoLevel,
    SwitchButton,
)

from software.ui.helpers.message_bar import show_message_bar
from software.ui.helpers.proxy_access import (
    apply_proxy_area_code,
    apply_proxy_source_settings,
    get_proxy_settings,
    load_area_codes,
    load_benefit_supported_areas,
    load_supported_area_codes,
    test_custom_proxy_api,
)
from software.ui.helpers.qfluent_compat import QFluentCompat
from software.ui.helpers.theme_style import (
    apply_error_text_color,
    apply_font,
    apply_warning_text_color,
)
from software.ui.pages.workbench.runtime_panel.random_ip_workers import (
    _BenefitAreaPrefetchWorker,
    _ProxyApiTestWorker,
)
from software.ui.pages.workbench.shared.layout_helpers import (
    hbox,
    make_button,
    make_label,
    make_line_edit,
    populate_combo,
    vbox,
)
from software.ui.widgets.searchable_combo_box import SearchableComboBox
from software.ui.widgets.setting_cards import set_widget_enabled_with_opacity

_MUNICIPALITY_PROVINCE_CODES = {"110000", "120000", "310000", "500000"}
_PROXY_SOURCE_DEFAULT = "default"
_PROXY_SOURCE_BENEFIT = "benefit"
_PROXY_SOURCE_CUSTOM = "custom"
_VALID_PROXY_SOURCES = {_PROXY_SOURCE_DEFAULT, _PROXY_SOURCE_BENEFIT, _PROXY_SOURCE_CUSTOM}


class RandomIPSettingCard(ExpandGroupSettingCard):
    areaOptionsUpdated = Signal()

    def __init__(self, parent=None):
        super().__init__(
            FluentIcon.GLOBE,
            "随机 IP",
            "使用代理 IP 来模拟不同地区的访问，并绕过智能验证",
            parent,
        )
        self._area_updating = False
        self._area_data = []
        self._supported_area_codes = set()
        self._supported_has_all = False
        self._cities_by_province = {}
        self._province_index_by_code = {}
        self._area_source = _PROXY_SOURCE_DEFAULT
        self._benefit_prefetch_done = False
        self._benefit_prefetch_running = False
        self._benefit_prefetch_thread: QThread | None = None
        self._benefit_prefetch_worker: _BenefitAreaPrefetchWorker | None = None
        self._pending_benefit_area_code: str | None = None
        self._test_thread: QThread | None = None
        self._test_worker: _ProxyApiTestWorker | None = None

        self._build_header_widgets()
        self._build_group_container()
        self._load_area_options(_PROXY_SOURCE_DEFAULT)
        self._bind_events()
        self._sync_ip_enabled(False)

    def _build_header_widgets(self) -> None:
        self.loadingRing = IndeterminateProgressRing(self, start=False)
        self.loadingRing.setFixedSize(18, 18)
        self.loadingRing.setStrokeWidth(2)
        self.loadingRing.hide()
        self.loadingLabel = BodyLabel("", self)
        self.loadingLabel.hide()
        self.switchButton = SwitchButton(self, IndicatorPosition.RIGHT)
        self.switchButton.setOnText("开")
        self.switchButton.setOffText("关")
        for widget in (self.loadingRing, self.loadingLabel, self.switchButton):
            self.addWidget(widget)

    def _build_group_container(self) -> None:
        self._groupContainer = QWidget(self)
        c = self._groupContainer

        self.proxyCombo = populate_combo(
            ComboBox(c),
            (
                ("默认", _PROXY_SOURCE_DEFAULT),
                ("限时福利", _PROXY_SOURCE_BENEFIT),
                ("自定义", _PROXY_SOURCE_CUSTOM),
            ),
            min_width=160,
        )
        self.areaRow = QWidget(c)
        self.provinceCombo = SearchableComboBox(self.areaRow)
        self.cityCombo = SearchableComboBox(self.areaRow)
        self.provinceCombo.setMinimumWidth(130)
        self.cityCombo.setMinimumWidth(150)
        hbox(
            self.areaRow,
            margins=0,
            items=(BodyLabel("指定地区", self.areaRow), None, self.provinceCombo, self.cityCombo),
        )

        self.benefitHintLabel = make_label(
            "限时福利源只支持少部分特定城市，如有更高需求请切换至默认或自备代理源",
            c,
            word_wrap=True,
        )
        apply_font(self.benefitHintLabel, px=12)
        apply_warning_text_color(self.benefitHintLabel)
        self.benefitHintLabel.hide()

        self.customApiRow = QWidget(c)
        api_hint = make_label("*不计费。仅支持json返回格式", self.customApiRow, word_wrap=True)
        apply_font(api_hint, px=11)
        apply_error_text_color(api_hint)
        self.customApiEdit = make_line_edit(
            self.customApiRow, placeholder="请输入代理api地址", min_width=180
        )
        self.testBtnContainer = QWidget(self.customApiRow)
        self.testApiBtn = make_button("检测", self.testBtnContainer, fixed_width=60)
        self.testApiSpinner = IndeterminateProgressRing(self.testBtnContainer)
        self.testApiSpinner.setFixedSize(20, 20)
        self.testApiSpinner.setStrokeWidth(2)
        self.testApiSpinner.hide()
        self.testApiStatus = IconInfoBadge(
            FluentIcon.INFO, self.testBtnContainer, InfoLevel.INFOAMTION
        )
        self.testApiStatus.hide()
        hbox(
            self.testBtnContainer,
            margins=0,
            spacing=4,
            items=(self.testApiBtn, self.testApiSpinner, self.testApiStatus),
        )
        vbox(
            self.customApiRow,
            margins=0,
            spacing=6,
            items=(
                hbox(
                    margins=0,
                    spacing=8,
                    items=(BodyLabel("API 地址", self.customApiRow), (api_hint, 1)),
                ),
                hbox(
                    margins=0,
                    spacing=8,
                    items=((self.customApiEdit, 1), self.testBtnContainer),
                ),
            ),
        )
        self.customApiRow.hide()

        vbox(
            c,
            margins=(48, 12, 48, 12),
            spacing=12,
            items=(
                hbox(items=(BodyLabel("代理源", c), None, self.proxyCombo)),
                self.areaRow,
                self.benefitHintLabel,
                self.customApiRow,
            ),
        )
        self.addGroupWidget(c)
        self.setExpand(True)

    def _bind_events(self) -> None:
        self.provinceCombo.currentIndexChanged.connect(self._on_province_changed)
        self.cityCombo.currentIndexChanged.connect(self._on_city_changed)
        self.proxyCombo.currentIndexChanged.connect(self._on_source_changed)
        self.customApiEdit.editingFinished.connect(self._on_api_edit_finished)
        self.switchButton.checkedChanged.connect(self._sync_ip_enabled)
        self.testApiBtn.clicked.connect(self._on_test_api_clicked)

    def _toast(self, level: str, message: str, duration: int = 3000) -> None:
        show_message_bar(
            parent=self.window() or self,
            title="",
            message=message,
            level=level,
            position=InfoBarPosition.TOP,
            duration=duration,
        )

    def _get_selected_source(self) -> str:
        source = str(self.proxyCombo.currentData() or _PROXY_SOURCE_DEFAULT)
        return source if source in _VALID_PROXY_SOURCES else _PROXY_SOURCE_DEFAULT

    @staticmethod
    def _collect_area_codes(area_data: list) -> set[str]:
        codes: set[str] = set()
        for province in area_data:
            if not isinstance(province, dict):
                continue
            if province.get("code"):
                codes.add(str(province["code"]))
            for city in list(province.get("cities") or []):
                if isinstance(city, dict) and city.get("code"):
                    codes.add(str(city["code"]))
        return codes

    def _apply_source_settings(self, source: str) -> None:
        api_url = self.customApiEdit.text().strip() if source == _PROXY_SOURCE_CUSTOM else None
        try:
            apply_proxy_source_settings(source, custom_api_url=api_url or None)
        except ValueError:
            apply_proxy_source_settings(source, custom_api_url=None)

    def _start_worker_thread(self, worker: Any, on_finished: Any, on_thread_done: Any) -> QThread:
        thread = QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.finished.connect(on_finished)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        thread.finished.connect(on_thread_done)
        thread.start()
        return thread

    def _on_source_changed(self):
        source = self._get_selected_source()
        current_area = self.get_area_code()
        self._apply_source_settings(source)
        self.customApiRow.setVisible(source == _PROXY_SOURCE_CUSTOM)
        self.benefitHintLabel.setVisible(source == _PROXY_SOURCE_BENEFIT)
        self.areaRow.setVisible(source in {_PROXY_SOURCE_DEFAULT, _PROXY_SOURCE_BENEFIT})
        if source == _PROXY_SOURCE_CUSTOM:
            self._apply_area_override(None)
        elif source == _PROXY_SOURCE_BENEFIT and not self._benefit_prefetch_done:
            self._pending_benefit_area_code = current_area
            if not self._benefit_prefetch_running:
                self._start_benefit_area_prefetch()
            self._area_source = _PROXY_SOURCE_BENEFIT
            self.provinceCombo.clear()
            self.provinceCombo.addItem("正在加载可用城市...", userData="")
            self.cityCombo.clear()
            self.cityCombo.setEnabled(False)
            self._apply_area_override("")
        else:
            self._load_area_options(source)
            self.set_area_code(current_area)
        QTimer.singleShot(0, self._refreshLayout)
        self.areaOptionsUpdated.emit()

    def _start_benefit_area_prefetch(self, force_refresh: bool = False) -> None:
        if self._benefit_prefetch_running or (self._benefit_prefetch_done and not force_refresh):
            return
        self._benefit_prefetch_running = True
        self._benefit_prefetch_worker = _BenefitAreaPrefetchWorker(force_refresh=force_refresh)
        self._benefit_prefetch_thread = self._start_worker_thread(
            self._benefit_prefetch_worker,
            self._on_benefit_prefetch_finished,
            self._on_benefit_prefetch_thread_finished,
        )

    def _on_benefit_prefetch_finished(self, success: bool, error: str) -> None:
        self._benefit_prefetch_running = False
        self._benefit_prefetch_done = bool(success)
        if not success:
            logging.warning("限时福利地区预加载失败: %s", error)
        if self._get_selected_source() != _PROXY_SOURCE_BENEFIT:
            return
        target_area_code = self._pending_benefit_area_code
        self._pending_benefit_area_code = None
        self._load_area_options(_PROXY_SOURCE_BENEFIT)
        self.set_area_code(target_area_code)
        QTimer.singleShot(0, self._refreshLayout)
        self.areaOptionsUpdated.emit()

    def _on_benefit_prefetch_thread_finished(self) -> None:
        self._benefit_prefetch_thread = None
        self._benefit_prefetch_worker = None

    def _load_area_options(self, source: str | None = None):
        selected_source = (
            str(source or self._get_selected_source() or _PROXY_SOURCE_DEFAULT).strip().lower()
        )
        if selected_source not in _VALID_PROXY_SOURCES:
            selected_source = _PROXY_SOURCE_DEFAULT
        self._area_source = selected_source
        try:
            if selected_source == _PROXY_SOURCE_BENEFIT:
                self._area_data = load_benefit_supported_areas()
                self._supported_area_codes = self._collect_area_codes(self._area_data)
                self._supported_has_all = True
            else:
                self._supported_area_codes, self._supported_has_all = load_supported_area_codes()
                self._area_data = load_area_codes(supported_only=True)
        except Exception as exc:
            logging.error("加载地区数据失败: %s", exc, exc_info=True)
            self._area_data = []
            self._supported_area_codes = set()
            self._supported_has_all = False

        self._cities_by_province = {}
        self._province_index_by_code = {}
        self.provinceCombo.clear()
        if (
            selected_source == _PROXY_SOURCE_BENEFIT
            or self._supported_has_all
            or not self._supported_area_codes
        ):
            self.provinceCombo.addItem("不限制", userData="")
        for province in self._area_data:
            code = str(province.get("code") or "")
            name = str(province.get("name") or "")
            if not code or not name:
                continue
            self._cities_by_province[code] = list(province.get("cities") or [])
            self.provinceCombo.addItem(name, userData=code)
            self._province_index_by_code[code] = self.provinceCombo.count() - 1
        self.cityCombo.clear()
        self.cityCombo.setEnabled(False)

    def _populate_cities(self, province_code: str, preferred_city_code: str | None = None) -> None:
        self.cityCombo.clear()
        is_municipality = province_code in _MUNICIPALITY_PROVINCE_CODES
        is_benefit = self._area_source == _PROXY_SOURCE_BENEFIT
        if (
            not is_benefit
            and not is_municipality
            and province_code
            and province_code in self._supported_area_codes
        ):
            self.cityCombo.addItem("全省/全市", userData=province_code)
        cities = self._cities_by_province.get(province_code, [])
        if is_benefit and cities:
            self.cityCombo.addItem("请选择城市", userData="")
        for city in cities:
            code = str(city.get("code") or "")
            name = str(city.get("name") or "")
            if code and name:
                self.cityCombo.addItem(name, userData=code)
        self.cityCombo.setEnabled(bool(cities))
        if preferred_city_code:
            index = self.cityCombo.findData(preferred_city_code)
            if index >= 0:
                self.cityCombo.setCurrentIndex(index)
            elif is_municipality and self.cityCombo.count() > 0:
                self.cityCombo.setCurrentIndex(0)

    def _reset_area_selection(self) -> None:
        self.provinceCombo.setCurrentIndex(0)
        self.cityCombo.clear()
        self.cityCombo.setEnabled(False)
        self._area_updating = False
        self._apply_area_override("")

    def _on_province_changed(self):
        if self._area_updating:
            return
        province_code = self.provinceCombo.currentData()
        self._area_updating = True
        if not province_code:
            self.cityCombo.clear()
            self.cityCombo.setEnabled(False)
            self._area_updating = False
            self._apply_area_override("")
            return
        self._populate_cities(province_code)
        self._area_updating = False
        self._apply_area_override(self.cityCombo.currentData())
        self.areaOptionsUpdated.emit()

    def _on_city_changed(self):
        if self._area_updating:
            return
        self._apply_area_override(
            self.cityCombo.currentData() if self.cityCombo.isEnabled() else ""
        )

    def _apply_area_override(self, area_code: str | None) -> None:
        if self._get_selected_source() == _PROXY_SOURCE_CUSTOM or area_code is None:
            apply_proxy_area_code(None)
            return
        apply_proxy_area_code(str(area_code))

    def get_area_code(self) -> str | None:
        if self._get_selected_source() == _PROXY_SOURCE_CUSTOM:
            return None
        if self._area_source == _PROXY_SOURCE_BENEFIT and self._benefit_prefetch_running:
            return self._pending_benefit_area_code
        if not self.provinceCombo.currentData():
            return ""
        return str(self.cityCombo.currentData() or "")

    def set_area_code(self, area_code: str | None) -> None:
        if area_code is None:
            area_code = get_proxy_settings().default_area_code
        normalized = str(area_code or "").strip()
        is_benefit = self._area_source == _PROXY_SOURCE_BENEFIT
        if is_benefit and self._benefit_prefetch_running:
            self._pending_benefit_area_code = normalized
            self._apply_area_override(normalized)
            return
        self._area_updating = True
        province_code = f"{normalized[:2]}0000" if len(normalized) >= 2 else ""
        province_index = self._province_index_by_code.get(province_code)
        if not normalized or (is_benefit and province_code == normalized) or province_index is None:
            self._reset_area_selection()
            return
        self.provinceCombo.setCurrentIndex(province_index)
        self._populate_cities(province_code, preferred_city_code=normalized)
        if is_benefit and self.cityCombo.findData(normalized) < 0:
            self._reset_area_selection()
            return
        self._area_updating = False
        self._apply_area_override(self.cityCombo.currentData())

    def _refreshLayout(self):
        if self.isExpand:
            self._adjustViewSize()

    def _on_test_api_clicked(self):
        api_url = self.customApiEdit.text().strip()
        if not api_url:
            self._toast("warning", "请先输入API地址")
            return
        self.testApiBtn.hide()
        self.testApiStatus.hide()
        self.testApiSpinner.show()
        self._test_worker = _ProxyApiTestWorker(api_url)
        self._test_thread = self._start_worker_thread(
            self._test_worker, self._on_test_finished, self._on_test_thread_finished
        )

    def _on_test_finished(self, success: bool, error: str, proxies: list):
        self.testApiSpinner.hide()
        self.testApiStatus.show()
        if success and not error:
            self.testApiStatus.setIcon(FluentIcon.ACCEPT_MEDIUM)
            self.testApiStatus.setLevel(InfoLevel.SUCCESS)
            logging.info("API检测成功，获取到 %s 个代理", len(proxies))
        elif success:
            self.testApiStatus.setIcon(FluentIcon.INFO)
            self.testApiStatus.setLevel(InfoLevel.WARNING)
            logging.warning("API检测成功但有警告: %s", error)
            self._toast("warning", error, duration=5000)
        else:
            self.testApiStatus.setIcon(FluentIcon.CANCEL_MEDIUM)
            self.testApiStatus.setLevel(InfoLevel.ERROR)
            logging.error("API检测失败: %s", error)
            self._toast("error", error, duration=5000)
        QTimer.singleShot(3000, self._reset_test_button)

    def _on_test_thread_finished(self) -> None:
        self._test_thread = None
        self._test_worker = None

    def _reset_test_button(self):
        self.testApiStatus.hide()
        self.testApiBtn.show()

    def _on_api_edit_finished(self):
        self._apply_source_settings(self._get_selected_source())

    def isChecked(self):
        return self.switchButton.isChecked()

    def setChecked(self, checked):
        self.switchButton.setChecked(checked)

    def _sync_ip_enabled(self, enabled: bool):
        self.areaRow.setEnabled(bool(enabled))
        self._groupContainer.setGraphicsEffect(cast(QGraphicsEffect, None))
        set_widget_enabled_with_opacity(self.areaRow, bool(enabled))

    def setLoading(self, loading: bool, message: str = "") -> None:
        active = bool(loading)
        QFluentCompat.set_indeterminate_progress_active(self.loadingRing, active)
        self.loadingLabel.setVisible(active)
        self.loadingLabel.setText(str(message or "正在处理...") if active else "")
        self.proxyCombo.setEnabled(not active)
        set_widget_enabled_with_opacity(self.switchButton, not active)


__all__ = [
    "RandomIPSettingCard",
    "SearchableComboBox",
    "_BenefitAreaPrefetchWorker",
    "_ProxyApiTestWorker",
    "test_custom_proxy_api",
]
