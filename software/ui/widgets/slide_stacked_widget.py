from __future__ import annotations

from PySide6.QtCore import (
    QAbstractAnimation,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
)
from PySide6.QtWidgets import QStackedWidget, QWidget
from qfluentwidgets.common.animation import FluentAnimation


class HorizontalSlideStackedWidget(QStackedWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._is_animation_enabled = True
        self._next_index: int | None = None
        self._ani_group = QParallelAnimationGroup(self)
        self._cur_ani = QPropertyAnimation(self)
        self._next_ani = QPropertyAnimation(self)
        for ani in (self._cur_ani, self._next_ani):
            ani.setPropertyName(b"pos")
            self._ani_group.addAnimation(ani)
        self._ani_group.finished.connect(self._on_ani_finished)

    def setCurrentWidget(self, widget: QWidget, duration: int = 240, isBack: bool = False) -> None:
        self.setCurrentIndex(self.indexOf(widget), duration=duration, isBack=isBack)

    def setCurrentIndex(self, index: int, duration: int = 240, isBack: bool = False) -> None:
        if index < 0 or index >= self.count() or index == self.currentIndex():
            return
        if not self._is_animation_enabled or not self.isVisible() or self.width() <= 0:
            super().setCurrentIndex(index)
            return

        if self._ani_group.state() == QAbstractAnimation.State.Running:
            self._ani_group.stop()
            self._on_ani_finished()

        current_widget, next_widget = self.currentWidget(), self.widget(index)
        if current_widget is None or next_widget is None:
            super().setCurrentIndex(index)
            return

        self._next_index = index
        width, height = self.width(), self.height()
        curve = FluentAnimation.createBezierCurve(0.1, 0.9, 0.2, 1.0)
        anim_duration = duration or 240
        next_start_x = -width if isBack else width

        current_widget.setGeometry(0, 0, width, height)
        next_widget.setGeometry(0, 0, width, height)
        next_widget.move(next_start_x, 0)
        next_widget.show()
        next_widget.raise_()

        for ani, target, start_x, end_x in (
            (self._cur_ani, current_widget, 0, -next_start_x),
            (self._next_ani, next_widget, next_start_x, 0),
        ):
            ani.setTargetObject(target)
            ani.setDuration(anim_duration)
            ani.setStartValue(QPoint(start_x, 0))
            ani.setEndValue(QPoint(end_x, 0))
            ani.setEasingCurve(curve)
        self._ani_group.start()

    def _on_ani_finished(self) -> None:
        target_index, self._next_index = self._next_index, None
        if target_index is not None and 0 <= target_index < self.count():
            super().setCurrentIndex(target_index)
        for i in range(self.count()):
            if (widget := self.widget(i)) is not None:
                widget.move(0, 0)
