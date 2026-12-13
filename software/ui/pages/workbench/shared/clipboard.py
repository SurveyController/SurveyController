from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, cast

from PySide6.QtCore import QByteArray, QEvent, QMimeData, QObject, Qt, QTimer
from PySide6.QtGui import QClipboard, QDragEnterEvent, QDropEvent, QImage, QKeyEvent
from PySide6.QtWidgets import QApplication, QFileDialog, QWidget

from software.app.user_paths import get_user_local_data_root
from software.io.qr.utils import decode_qrcode
from software.logging.log_utils import log_suppressed_exception
from software.ui.adapters.qr_image import qr_pixel_buffer

_ENCODED_IMAGE_FORMATS = (
    'application/x-qt-windows-mime;value="PNG"',
    "image/png",
    "image/bmp",
    "image/jpeg",
)


def _decode_windows_dib(raw_data: bytes) -> QImage | None:
    if len(raw_data) < 4:
        return None
    header_size = int.from_bytes(raw_data[:4], "little", signed=False)
    bit_offset = 10 if header_size == 12 else 14
    if header_size < 12 or len(raw_data) < max(header_size, bit_offset + 2):
        return None
    bit_count = int.from_bytes(raw_data[bit_offset : bit_offset + 2], "little", signed=False)
    compression = (
        int.from_bytes(raw_data[16:20], "little", signed=False)
        if header_size >= 40 and len(raw_data) >= 20
        else 0
    )
    colors_used = (
        int.from_bytes(raw_data[32:36], "little", signed=False)
        if header_size >= 40 and len(raw_data) >= 36
        else 0
    )
    if bit_count <= 8:
        palette_size = (colors_used or (1 << bit_count)) * (3 if header_size == 12 else 4)
    elif header_size == 40 and compression in (3, 6):
        palette_size = 12 if compression == 3 else 16
    else:
        palette_size = 0
    bmp_header = (
        b"BM"
        + (14 + len(raw_data)).to_bytes(4, "little")
        + b"\x00\x00\x00\x00"
        + (14 + header_size + palette_size).to_bytes(4, "little")
    )
    image = QImage.fromData(QByteArray(bmp_header + raw_data))
    return image if not image.isNull() else None


def _first_image_path(mime_data: QMimeData) -> str | None:
    urls = mime_data.urls() if mime_data.hasUrls() else []
    if not urls:
        return None
    path = urls[0].toLocalFile()
    if (
        path
        and path.lower().endswith((".png", ".jpg", ".jpeg", ".bmp", ".gif"))
        and os.path.exists(path)
    ):
        return path
    return None


class SurveyClipboardMixin:
    if TYPE_CHECKING:
        from typing import Any

        _toast: Any
        url_edit: Any
        _on_parse_clicked: Any
        link_card: Any
        _clipboard_parse_ticket: int
        _link_entry_widgets: Any

    def eventFilter(self, watched, event):
        if watched in getattr(self, "_link_entry_widgets", ()):
            etype = event.type()
            if etype == QEvent.Type.DragEnter:
                if isinstance(event, QDragEnterEvent) and (
                    event.mimeData().hasUrls() or event.mimeData().hasImage()
                ):
                    event.acceptProposedAction()
                    return True
                return False
            if etype == QEvent.Type.Drop:
                if isinstance(event, QDropEvent):
                    mime = event.mimeData()
                    source = _first_image_path(mime) or self._extract_image_from_clipboard(mime)
                    if source is not None:
                        self._process_qrcode_image(source)
                        event.acceptProposedAction()
                        return True
                return False
            if (
                etype == QEvent.Type.KeyPress
                and isinstance(event, QKeyEvent)
                and event.key() == Qt.Key.Key_V
                and (event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            ):
                clipboard = QApplication.clipboard()
                mime = clipboard.mimeData(QClipboard.Mode.Clipboard)
                if (img := self._extract_image_from_clipboard(mime, clipboard)) is not None:
                    self._clipboard_parse_ticket += 1
                    self._process_qrcode_image(img)
                    return True
                if path := _first_image_path(mime):
                    self._process_qrcode_image(path)
                    return True
        return QObject.eventFilter(cast(QObject, self), cast(QObject, watched), event)

    def _on_clipboard_changed(self):
        if self._is_focus_in_link_entry():
            self._schedule_clipboard_parse(delay_ms=30, retries=3)

    def _schedule_clipboard_parse(self, delay_ms: int = 30, retries: int = 3):
        self._clipboard_parse_ticket += 1
        ticket = self._clipboard_parse_ticket
        QTimer.singleShot(delay_ms, lambda: self._try_process_clipboard_image(ticket, retries))

    def _try_process_clipboard_image(self, ticket: int, retries: int):
        if ticket != self._clipboard_parse_ticket or not self._is_focus_in_link_entry():
            return
        clipboard = QApplication.clipboard()
        mime = clipboard.mimeData(QClipboard.Mode.Clipboard)
        if mime is None:
            if retries > 0:
                self._schedule_clipboard_parse(delay_ms=50, retries=retries - 1)
            return
        if (img := self._extract_image_from_clipboard(mime, clipboard)) is not None:
            self._process_qrcode_image(img)

    def _is_focus_in_link_entry(self) -> bool:
        current = QApplication.focusWidget()
        while current is not None:
            if current is self.link_card:
                return True
            current = current.parentWidget()
        return False

    @staticmethod
    def _extract_qimage(image) -> QImage | None:
        return image if isinstance(image, QImage) and not image.isNull() else None

    def _extract_image_from_clipboard(
        self, mime_data: QMimeData, clipboard: QClipboard | None = None
    ):
        if (
            mime_data.hasImage()
            and (qimg := self._extract_qimage(mime_data.imageData())) is not None
        ):
            return qimg
        for fmt in _ENCODED_IMAGE_FORMATS:
            try:
                raw = mime_data.data(fmt)
                if not raw.isEmpty() and not (qimg := QImage.fromData(raw.data())).isNull():
                    return qimg
            except Exception:
                continue
        try:
            raw = mime_data.data('application/x-qt-windows-mime;value="DeviceIndependentBitmap"')
            if not raw.isEmpty() and (dib := _decode_windows_dib(bytes(raw.data()))) is not None:
                return dib
        except Exception as exc:
            log_suppressed_exception(
                "_extract_image_from_clipboard: DeviceIndependentBitmap", exc, level=logging.INFO
            )
        if clipboard is not None:
            try:
                if (qimg := self._extract_qimage(clipboard.image())) is not None:
                    return qimg
            except Exception as exc:
                log_suppressed_exception(
                    "_extract_image_from_clipboard: clipboard.image()", exc, level=logging.INFO
                )
        return None

    def _process_qrcode_image(self, image_source):
        try:
            pixels = qr_pixel_buffer(image_source)
            url = decode_qrcode(pixels) if pixels is not None else None
            if not url:
                self._toast("未能识别二维码中的链接", "error")
                return
            self.url_edit.setText(url)
            self._on_parse_clicked()
        except Exception as exc:
            self._toast(f"处理二维码图片失败：{exc}", "error")
            log_suppressed_exception("_process_qrcode_image", exc, level=logging.WARNING)

    def _on_qr_clicked(self):
        parent = self.link_card if isinstance(getattr(self, "link_card", None), QWidget) else None
        path, _ = QFileDialog.getOpenFileName(
            parent,
            "选择二维码图片",
            get_user_local_data_root(),
            "含有二维码的图片 (*.png *.jpg *.jpeg *.bmp)",
        )
        if path:
            self._process_qrcode_image(path)
