from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QSignalBlocker, QThread, QTimer, Signal
from PySide6.QtWidgets import QLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    FluentIcon,
    IconInfoBadge,
    IndeterminateProgressRing,
    IndicatorPosition,
    InfoBarPosition,
    InfoLevel,
    SegmentedWidget,
    SimpleExpandGroupSettingCard,
    SwitchButton,
    setCustomStyleSheet,
)
from qfluentwidgets.components.settings.expand_setting_card import GroupSeparator

from software.core.config.proxy_address import looks_like_ai_key, safe_proxy_address
from software.ui.dialogs.proxy_key_warning import ProxyKeyWarning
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
from software.ui.pages.workbench.runtime_panel.paid_proxy_options import (
    CONTROL_HEIGHT,
    CONTROL_WIDTH,
    ROW_MARGINS,
    PaidProxyOptions,
    make_group_row,
)
from software.ui.pages.workbench.runtime_panel.random_ip_workers import (
    _BenefitAreaPrefetchWorker,
    _ProxyApiTestWorker,
)
from software.ui.pages.workbench.shared.layout_helpers import (
    hbox,
    make_button,
    make_line_edit,
    set_combo_by_data,
    vbox,
)
from software.ui.widgets.searchable_combo_box import SearchableComboBox
from software.ui.widgets.setting_cards import set_widget_enabled_with_opacity

_MUNICIPALITY_PROVINCE_CODES = {"110000", "120000", "310000", "500000"}
_PROXY_SOURCE_DEFAULT = "default"
_PROXY_SOURCE_BENEFIT = "benefit"
_PROXY_SOURCE_CUSTOM = "custom"
_VALID_PROXY_SOURCES = {_PROXY_SOURCE_DEFAULT, _PROXY_SOURCE_BENEFIT, _PROXY_SOURCE_CUSTOM}


class RandomIPSettingCard(SimpleExpandGroupSettingCard):
    areaOptionsUpdated = Signal()
    sourceChanged = Signal()
    addressChanged = Signal(str)

    def __init__(self, parent=None):
        super().__init__(
            FluentIcon.GLOBE,
            "随机 IP",
            "使用代理 IP 进行访问，可指定地区",
            parent,
        )
        self._source = _PROXY_SOURCE_DEFAULT
        self._key_warning: ProxyKeyWarning | None = None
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
        self._last_paid_area: str | None = None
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

        self.sourceRow = make_group_row(c)
        self.modeSelector = SegmentedWidget(self.sourceRow)
        self.modeSelector.hBoxLayout.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.modeSelector.setFixedSize(CONTROL_WIDTH, CONTROL_HEIGHT)
        self._add_modes()
        hbox(
            self.sourceRow,
            margins=ROW_MARGINS,
            spacing=16,
            items=(BodyLabel("代理来源", self.sourceRow), None, self.modeSelector),
        )

        self.paid = PaidProxyOptions(c)
        self.proxyCombo = self.paid.lineCombo

        self.areaRow = QWidget(c)
        area_content = make_group_row(self.areaRow)
        self.provinceCombo = SearchableComboBox(area_content)
        self.cityCombo = SearchableComboBox(area_content)
        self.provinceCombo.setFixedSize(CONTROL_WIDTH, CONTROL_HEIGHT)
        self.cityCombo.setFixedSize(148, CONTROL_HEIGHT)
        for combo in (self.provinceCombo, self.cityCombo):
            setCustomStyleSheet(
                combo,
                "SearchableComboBox:enabled:!focus { border: 1px solid rgba(0,0,0,0.073);"
                " border-bottom: 1px solid rgba(0,0,0,0.183); }",
                "SearchableComboBox:enabled:!focus { border: 1px solid rgba(255,255,255,0.053);"
                " border-top: 1px solid rgba(255,255,255,0.08); }",
            )
        self.provinceCombo.setAccessibleName("省份或直辖市")
        self.cityCombo.setAccessibleName("城市")
        self.cityCombo.hide()
        hbox(
            area_content,
            margins=ROW_MARGINS,
            spacing=8,
            items=(
                BodyLabel("指定地区", area_content),
                None,
                self.provinceCombo,
                self.cityCombo,
            ),
        )
        vbox(
            self.areaRow,
            margins=0,
            spacing=0,
            items=(GroupSeparator(self.areaRow), area_content),
        )

        self.customApiRow = QWidget(c)
        api_content = make_group_row(self.customApiRow)
        self.customApiEdit = make_line_edit(
            api_content,
            placeholder="请输入返回 JSON 的代理提取 API（http:// 或 https://）",
            min_width=200,
        )
        self.customApiEdit.setFixedHeight(CONTROL_HEIGHT)
        self.customApiEdit.setAccessibleName("代理提取 API 地址")
        self.testBtnContainer = QWidget(api_content)
        self.testApiBtn = make_button("检测", self.testBtnContainer, fixed_width=64)
        self.testApiBtn.setFixedHeight(CONTROL_HEIGHT)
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
        hbox(
            api_content,
            margins=ROW_MARGINS,
            spacing=12,
            items=(
                BodyLabel("API 地址", api_content),
                (self.customApiEdit, 1),
                self.testBtnContainer,
            ),
        )
        vbox(
            self.customApiRow,
            margins=0,
            spacing=0,
            items=(GroupSeparator(self.customApiRow), api_content),
        )
        self.customApiRow.hide()

        vbox(
            c,
            margins=0,
            spacing=0,
            items=(
                self.sourceRow,
                self.paid,
                self.areaRow,
                self.customApiRow,
            ),
        )
        self.addGroupWidget(c)

    def _add_modes(self) -> None:
        for key, label in (("paid", "付费"), ("custom", "自备")):
            item = self.modeSelector.addItem(key, label)
            item.setFixedHeight(CONTROL_HEIGHT)

    def begin_selection(self) -> None:
        if self.modeSelector.currentRouteKey():
            self.modeSelector.clear()
            self._add_modes()
        self._sync_ip_enabled(True)

    def set_source(self, source: str, address: str | None) -> None:
        if address is not None:
            self._last_edit_length = 0
            with QSignalBlocker(self.customApiEdit):
                self.customApiEdit.setText(safe_proxy_address(address))
        with QSignalBlocker(self.modeSelector), QSignalBlocker(self.proxyCombo):
            if source != _PROXY_SOURCE_CUSTOM:
                set_combo_by_data(self.proxyCombo, source)
            self.modeSelector.setCurrentItem("custom" if source == _PROXY_SOURCE_CUSTOM else "paid")
        self._apply_source(source)

    def _on_source_changed(self) -> None:
        source = (
            _PROXY_SOURCE_CUSTOM
            if self.modeSelector.currentRouteKey() == "custom"
            else self.proxyCombo.currentData()
        )
        self._apply_source(source, user_selected=True)
        self.sourceChanged.emit()

    def _bind_events(self) -> None:
        self.provinceCombo.currentIndexChanged.connect(self._on_province_changed)
        self.cityCombo.currentIndexChanged.connect(self._on_city_changed)
        self.modeSelector.currentItemChanged.connect(self._on_source_changed)
        self.proxyCombo.currentIndexChanged.connect(self._on_source_changed)
        self._last_edit_length = 0
        self.customApiEdit.selectionChanged.connect(self._on_api_selection_changed)
        self.customApiEdit.textEdited.connect(self._on_api_edited)
        self.customApiEdit.editingFinished.connect(self._on_api_edit_finished)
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
        return self._source

    def proxy_address(self) -> str:
        return safe_proxy_address(self.customApiEdit.text())

    def _on_api_selection_changed(self) -> None:
        if self.customApiEdit.hasSelectedText():
            self._last_edit_length = len(self.customApiEdit.text()) - len(
                self.customApiEdit.selectedText()
            )

    def _on_api_edited(self, text: str) -> None:
        pasted = len(text) > self._last_edit_length + 1
        self._last_edit_length = len(text)
        if pasted or not text.strip().lower().startswith(("http://", "https://")):
            self._guard_key()

    def _guard_key(self) -> bool:
        if not looks_like_ai_key(self.customApiEdit.text()):
            return False
        self._last_edit_length = 0
        self.customApiEdit.setText("")
        self._apply_source_settings(self._source)
        self.addressChanged.emit("")
        if self._key_warning is None:
            self._key_warning = ProxyKeyWarning(self.window())
            self._key_warning.finished.connect(self._dismiss_warning)
            self._key_warning.open()
        return True

    def _dismiss_warning(self) -> None:
        self._key_warning = None
        self.customApiEdit.setFocus()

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
        api_url = self.proxy_address() if source == _PROXY_SOURCE_CUSTOM else None
        try:
            apply_proxy_source_settings(source, custom_api_url=api_url or None)
        except ValueError:
            apply_proxy_source_settings(source, custom_api_url=None)

    def _start_worker_thread(
        self,
        worker: _BenefitAreaPrefetchWorker | _ProxyApiTestWorker,
        on_finished: Callable[[bool, str], None] | Callable[[bool, str, list[str]], None],
        on_thread_done: Callable[[], None],
    ) -> QThread:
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

    def _apply_source(self, source: str, *, user_selected: bool = False) -> None:
        current_area = self.get_area_code()
        if not user_selected:
            self._last_paid_area = None
        elif source == _PROXY_SOURCE_CUSTOM:
            self._last_paid_area = current_area
        elif self._source == _PROXY_SOURCE_CUSTOM:
            current_area = self._last_paid_area
        self._source = source
        self._apply_source_settings(source)
        self._sync_ip_enabled(self.isChecked())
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
            self.cityCombo.hide()
            self._apply_area_override("")
        else:
            self._load_area_options(source)
            self._restore_area(current_area, warn=user_selected)
        QTimer.singleShot(0, self._refreshLayout)
        self.areaOptionsUpdated.emit()

    def _start_benefit_area_prefetch(self, force_refresh: bool = False) -> None:
        if self._benefit_prefetch_running or (self._benefit_prefetch_done and not force_refresh):
            return
        self._benefit_prefetch_running = True
        self._benefit_prefetch_worker = _BenefitAreaPrefetchWorker(
            force_refresh=force_refresh, loader=load_benefit_supported_areas
        )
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
        self._restore_area(target_area_code, warn=True)
        QTimer.singleShot(0, self._refreshLayout)
        self.areaOptionsUpdated.emit()

    def _restore_area(self, code: str | None, *, warn: bool) -> None:
        self.set_area_code(code)
        if warn and code and self.get_area_code() != code:
            self._toast("warning", "当前线路无法使用原地区，请重新选择地区。")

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
        self.cityCombo.hide()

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
        if is_benefit and cities and not (is_municipality and len(cities) == 1):
            self.cityCombo.addItem("请选择城市", userData="")
        for city in cities:
            code = str(city.get("code") or "")
            name = str(city.get("name") or "")
            if code and name:
                self.cityCombo.addItem(name, userData=code)
        has_cities = bool(cities)
        self.cityCombo.setEnabled(has_cities)
        self.cityCombo.setVisible(has_cities)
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
        self.cityCombo.hide()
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
            self.cityCombo.hide()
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
            self.verticalScrollBar().setValue(0)

    def _on_test_api_clicked(self):
        if self._guard_key() or self._key_warning is not None:
            return
        api_url = self.proxy_address()
        if not api_url:
            self._toast("warning", "请先输入API地址")
            return
        self.testApiBtn.hide()
        self.testApiStatus.hide()
        self.testApiSpinner.show()
        self._test_worker = _ProxyApiTestWorker(api_url, tester=test_custom_proxy_api)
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
        if self._guard_key():
            return
        self._apply_source_settings(self._source)
        self.addressChanged.emit(self.proxy_address())

    def isChecked(self):
        return self.switchButton.isChecked()

    def setChecked(self, checked):
        self.switchButton.setChecked(checked)

    def _sync_ip_enabled(self, enabled: bool):
        mode = self.modeSelector.currentRouteKey() if enabled else None
        self.paid.setVisible(mode == "paid")
        self.areaRow.setVisible(mode == "paid")
        self.customApiRow.setVisible(mode == "custom")
        self.card.expandButton.setEnabled(enabled)
        self._groupContainer.setVisible(enabled)
        self.setExpand(enabled)
        QTimer.singleShot(0, self._refreshLayout)

    def setExpand(self, isExpand: bool) -> None:
        super().setExpand(isExpand and self.isChecked())

    def setLoading(self, loading: bool, message: str = "") -> None:
        active = bool(loading)
        QFluentCompat.set_indeterminate_progress_active(self.loadingRing, active)
        self.loadingLabel.setVisible(active)
        self.loadingLabel.setText(str(message or "正在处理...") if active else "")
        self.modeSelector.setEnabled(not active)
        self.proxyCombo.setEnabled(not active)
        self.paid.redeemButton.setEnabled(not active)
        set_widget_enabled_with_opacity(self.switchButton, not active)


__all__ = [
    "RandomIPSettingCard",
    "SearchableComboBox",
    "_BenefitAreaPrefetchWorker",
    "_ProxyApiTestWorker",
    "test_custom_proxy_api",
]
