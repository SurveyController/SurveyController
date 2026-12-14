from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QWidget
from qfluentwidgets import BodyLabel, CheckBox, HyperlinkButton, MessageBoxBase, SubtitleLabel


class ProxyKeyWarning(MessageBoxBase):
    """密钥在打开提示前已被拦截，提示本身不接收输入值。"""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setWindowTitle("请检查代理地址")
        self.widget.setFixedWidth(min(480, max(320, parent.width() - 40)))
        self.viewLayout.addWidget(SubtitleLabel("您填写的可能是 AI 密钥", self.widget))
        for text in (
            "已清空输入。这里需要填写代理服务商提供的 API 地址。",
            "请先在题目配置中启用 AI 填空，再到\n「运行设置 → AI 填空助手」填写 API Key。",
        ):
            label = BodyLabel(text, self.widget)
            label.setWordWrap(True)
            self.viewLayout.addWidget(label)
        self.helpButton = HyperlinkButton(
            "https://surveydoc.hungrym0.com/guide/api-key-configuration.html",
            "查看使用文档",
            self.widget,
        )
        self.viewLayout.addWidget(self.helpButton, 0, Qt.AlignmentFlag.AlignLeft)
        self.readCheck = CheckBox("我已阅读", self.widget)
        self.viewLayout.addWidget(self.readCheck)
        self.hideCancelButton()
        self.remaining = 3
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._tick)
        self.readCheck.toggled.connect(self._update_button)
        self._update_button()
        self.timer.start(1000)

    def _tick(self):
        self.remaining -= 1
        if not self.remaining:
            self.timer.stop()
        self._update_button()

    def _update_button(self):
        suffix = f"（{self.remaining} 秒）" if self.remaining else ""
        self.yesButton.setText("我知道了" + suffix)
        self.yesButton.setEnabled(self.validate())

    def validate(self) -> bool:
        return not self.remaining and self.readCheck.isChecked()

    def reject(self):
        if self.validate():
            super().reject()
