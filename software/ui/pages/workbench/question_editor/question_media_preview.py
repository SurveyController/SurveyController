from __future__ import annotations

from collections.abc import Callable, Mapping
from concurrent.futures import Future
from itertools import count
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QWidget
from qfluentwidgets import BodyLabel, CardWidget, ImageLabel

from software.ui.helpers.theme_style import (
    apply_font,
    apply_media_frame_style,
    apply_media_placeholder_style,
)
from software.ui.pages.workbench.shared.layout_helpers import hbox, vbox

from .utils import _apply_label_color

if TYPE_CHECKING:
    from ..shared.layout_helpers import LayoutItem

_MEDIA_REQUEST_COUNTER = count(1)
MediaFetcher = Callable[[str], Future[bytes]]


class _MediaResultRelay(QObject):
    finished = Signal(int, object)


class QuestionMediaThumbnail(QWidget):
    def __init__(
        self,
        media_item: Mapping[str, object],
        *,
        fixed_size: int = 72,
        show_label: bool = True,
        media_fetcher: MediaFetcher | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._media_item = dict(media_item or {})
        self._media_fetcher = media_fetcher
        self._future: Future[bytes] | None = None
        self._fixed_size = max(40, int(fixed_size))
        self._destroyed = False
        self._request_id = 0

        self.image_label = ImageLabel(self)
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setFixedSize(self._fixed_size, self._fixed_size)
        apply_media_frame_style(self.image_label, padding=0, radius=6, alpha=0.24)

        items: list[LayoutItem] = [(self.image_label, 0, Qt.AlignmentFlag.AlignLeft)]
        self.text_label: BodyLabel | None = None
        if show_label and (label_text := str(self._media_item.get("label") or "").strip()):
            self.text_label = BodyLabel(label_text, self)
            self.text_label.setWordWrap(True)
            self.text_label.setMaximumWidth(self._fixed_size + 28)
            apply_font(self.text_label, px=12)
            _apply_label_color(self.text_label, "#666666", "#bfbfbf")
            items.append((self.text_label, 0, Qt.AlignmentFlag.AlignLeft))
        vbox(self, margins=0, spacing=6, items=items)

        self.image_label.setText("图片")
        apply_media_placeholder_style(self.image_label)
        self._media_result_relay = _MediaResultRelay(self)
        self._media_result_relay.finished.connect(self._on_loaded)
        self._load_async()
        self.destroyed.connect(self._mark_destroyed)

    def _mark_destroyed(self) -> None:
        self._destroyed = True
        if self._future is not None and not self._future.done():
            self._future.cancel()

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.DeferredDelete:
            self._mark_destroyed()
        return super().event(event)

    def _load_async(self) -> None:
        source_url = str(self._media_item.get("source_url") or "").strip()
        if not source_url or self._media_fetcher is None:
            return
        self._request_id = next(_MEDIA_REQUEST_COUNTER)
        try:
            future = self._media_fetcher(source_url)
        except Exception:
            return
        self._future = future
        relay, req_id = self._media_result_relay, self._request_id

        def publish_result(done: Future[bytes]) -> None:
            try:
                payload = done.result()
            except Exception:
                payload = b""
            try:
                relay.finished.emit(req_id, payload)
            except RuntimeError:
                return

        future.add_done_callback(publish_result)

    def _on_loaded(self, request_id: int, payload: bytes) -> None:
        if self._destroyed or int(request_id) != self._request_id:
            return
        self._future = None
        if not payload:
            return
        image = QImage()
        if not image.loadFromData(payload) or (pixmap := QPixmap.fromImage(image)).isNull():
            return
        self.image_label.setPixmap(
            pixmap.scaled(
                self.image_label.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )
        self.image_label.setText("")


class QuestionMediaStrip(CardWidget):
    def __init__(
        self,
        title: str,
        media_items: list[dict[str, object]],
        *,
        fixed_size: int = 72,
        show_item_labels: bool = True,
        media_fetcher: MediaFetcher | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        title_label = BodyLabel(title, self)
        apply_font(title_label, px=12)
        _apply_label_color(title_label, "#666666", "#bfbfbf")
        thumbs: list[LayoutItem] = [
            QuestionMediaThumbnail(
                item,
                fixed_size=fixed_size,
                show_label=show_item_labels,
                media_fetcher=media_fetcher,
                parent=self,
            )
            for item in media_items
        ]
        thumbs.append(None)
        vbox(
            self,
            margins=(12, 10, 12, 10),
            spacing=10,
            items=(title_label, hbox(margins=0, spacing=12, items=thumbs)),
        )
