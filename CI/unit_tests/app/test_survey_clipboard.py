from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QBuffer, QByteArray, QEvent, QIODevice, QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QImage, QKeyEvent
from PySide6.QtWidgets import QApplication, QWidget

from software.ui.pages.workbench.shared.clipboard import SurveyClipboardMixin


class _ClipboardHost(SurveyClipboardMixin, QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.link_card = QWidget(self)
        self.url_edit = SimpleNamespace(
            text="", setText=lambda value: setattr(self.url_edit, "text", value)
        )
        self._link_entry_widgets = (self.link_card,)
        self._clipboard_parse_ticket = self.parse_calls = 0
        self.toasts: list[tuple[str, str]] = []
        self.processed: list[object] = []

    def _toast(self, text: str, level: str = "info") -> None:
        self.toasts.append((text, level))

    def _on_parse_clicked(self) -> None:
        self.parse_calls += 1


def _image() -> QImage:
    image = QImage(12, 12, QImage.Format.Format_RGB32)
    image.fill(QColor("blue"))
    return image


def _bmp_dib_bytes(image: QImage) -> QByteArray:
    data = QByteArray()
    buf = QBuffer(data)
    assert buf.open(QIODevice.OpenModeFlag.WriteOnly) and image.save(buf, "BMP")
    return QByteArray(bytes(data)[14:])


def _dnd_event(cls, mime: QMimeData):
    return cls(
        QPointF(1, 1),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )


def test_clipboard_extracts_qimage_encoded_bytes_and_clipboard_fallback(qtbot, tmp_path) -> None:
    host = _ClipboardHost()
    qtbot.addWidget(host)
    image = _image()

    mime = QMimeData()
    mime.setImageData(image)
    assert isinstance(host._extract_image_from_clipboard(mime), QImage)

    encoded_path = tmp_path / "encoded.png"
    assert image.save(str(encoded_path))
    encoded_mime = QMimeData()
    encoded_mime.setData("image/png", QByteArray(encoded_path.read_bytes()))
    assert isinstance(host._extract_image_from_clipboard(encoded_mime), QImage)

    dib_mime = QMimeData()
    dib_mime.setData(
        'application/x-qt-windows-mime;value="DeviceIndependentBitmap"', _bmp_dib_bytes(image)
    )
    assert isinstance(host._extract_image_from_clipboard(dib_mime), QImage)

    QApplication.clipboard().setImage(image)
    assert isinstance(
        host._extract_image_from_clipboard(QMimeData(), QApplication.clipboard()), QImage
    )
    assert host._extract_qimage(QImage()) is None
    assert host._extract_image_from_clipboard(QMimeData()) is None


def test_clipboard_drag_drop_and_keypress_paths(monkeypatch, qtbot, tmp_path) -> None:
    host = _ClipboardHost()
    qtbot.addWidget(host)
    image_path = tmp_path / "qr.png"
    image_path.write_text("not-real", encoding="utf-8")
    processed: list[object] = []
    monkeypatch.setattr(host, "_process_qrcode_image", processed.append)

    url_mime = QMimeData()
    url_mime.setUrls([QUrl.fromLocalFile(str(image_path))])
    drag_event = _dnd_event(QDragEnterEvent, url_mime)
    assert host.eventFilter(host.link_card, drag_event) is True and drag_event.isAccepted()

    drop_event = _dnd_event(QDropEvent, url_mime)
    assert host.eventFilter(host.link_card, drop_event) is True and drop_event.isAccepted()
    assert Path(processed[-1]) == image_path

    image_mime = QMimeData()
    image_mime.setImageData(_image())
    assert host.eventFilter(host.link_card, _dnd_event(QDropEvent, image_mime)) is True
    assert isinstance(processed[-1], QImage)

    QApplication.clipboard().setMimeData(url_mime)
    key_event = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    assert host.eventFilter(host.link_card, key_event) is True
    assert Path(processed[-1]) == image_path
    assert host.eventFilter(QWidget(), key_event) is False
