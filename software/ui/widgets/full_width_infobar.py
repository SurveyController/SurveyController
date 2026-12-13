from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLayout, QSizePolicy
from qfluentwidgets import InfoBar, InfoBarPosition


class FullWidthInfoBar(InfoBar):
    def __init__(
        self,
        icon,
        title,
        content,
        orient=Qt.Orientation.Horizontal,
        isClosable=True,
        duration=-1,
        position=InfoBarPosition.NONE,
        parent=None,
    ):
        super().__init__(
            icon,
            str(title or ""),
            str(content or ""),
            orient,
            isClosable,
            duration,
            position,
            parent,
        )
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self.setMaximumWidth(16777215)
        self.hBoxLayout.setSizeConstraint(QLayout.SizeConstraint.SetDefaultConstraint)
        self.textLayout.setSizeConstraint(QLayout.SizeConstraint.SetDefaultConstraint)
        self.hBoxLayout.setStretchFactor(self.textLayout, 1)
        for label in (self.titleLabel, self.contentLabel):
            label.setWordWrap(True)
            label.setMinimumWidth(0)
            label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._adjustText()

    def _adjustText(self):
        for label, value in ((self.titleLabel, self.title), (self.contentLabel, self.content)):
            label.setText(str(value or ""))
            label.setVisible(bool(value))
        self.updateGeometry()

    def setContent(self, content):
        self.content = str(content or "")
        self._adjustText()
