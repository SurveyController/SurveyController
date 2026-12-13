from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QGuiApplication
from qfluentwidgets import MessageBoxBase, TextBrowser, TitleLabel

from software.app.runtime_paths import get_resource_path

LEGAL_TEXT_FILES = (
    "software/assets/legal/service_terms.txt",
    "software/assets/legal/privacy_statement.txt",
)


def _read_legal_text(relative_path: str) -> str:
    try:
        with open(get_resource_path(relative_path), encoding="utf-8") as file:
            return file.read().strip()
    except OSError:
        return f"【文件缺失】\n\n未找到条款文件：{relative_path}\n请检查安装包是否完整。"


def _load_terms_content() -> str:
    sections = [
        "\n".join(
            line
            for line in _read_legal_text(path).splitlines()
            if not (line.strip() and set(line.strip()) == {"─"})
        )
        for path in LEGAL_TEXT_FILES
    ]
    return "\n\n".join(s for s in sections if s).strip()


def _resolve_dialog_size(parent) -> QSize:
    if parent is not None and parent.width() > 0 and parent.height() > 0:
        base_w, base_h = parent.width(), parent.height()
    elif (screen := QGuiApplication.primaryScreen()) is not None:
        geom = screen.availableGeometry()
        base_w, base_h = geom.width(), geom.height()
    else:
        base_w, base_h = 1280, 800
    return QSize(
        min(920, max(680, int(base_w * 0.78))),
        min(680, max(520, int(base_h * 0.78))),
    )


class TermsOfServiceDialog(MessageBoxBase):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.setWindowTitle("服务条款")

        self.titleLabel = TitleLabel("服务条款与隐私声明", self.widget)
        self.titleLabel.setAlignment(Qt.AlignmentFlag.AlignLeft)

        self.contentBrowser = TextBrowser(self.widget)
        self.contentBrowser.setReadOnly(True)
        self.contentBrowser.setOpenExternalLinks(False)
        self.contentBrowser.setOpenLinks(False)
        self.contentBrowser.setLineWrapMode(self.contentBrowser.LineWrapMode.WidgetWidth)
        self.contentBrowser.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.contentBrowser.setDocumentTitle("服务条款与隐私声明")
        self.contentBrowser.document().setDocumentMargin(8)
        self.contentBrowser.setPlainText(_load_terms_content())
        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addWidget(self.contentBrowser, 1)

        self.yesButton.setText("关闭")
        self.hideCancelButton()
        self.widget.setFixedSize(_resolve_dialog_size(parent))
