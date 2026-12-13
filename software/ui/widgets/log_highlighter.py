from __future__ import annotations

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat

_TAG_TO_LEVEL = {
    "INFO": "INFO",
    "OK": "OK",
    "SUCCESS": "OK",
    "WARNING": "WARNING",
    "ERROR": "ERROR",
    "CRITICAL": "ERROR",
    "WARN": "WARN",
}
_ORDERED_TAGS = (
    ("[ERROR]", "ERROR"),
    ("[CRITICAL]", "ERROR"),
    ("[WARNING]", "WARNING"),
    ("[WARN]", "WARN"),
    ("[OK]", "OK"),
    ("[SUCCESS]", "OK"),
    ("[INFO]", "INFO"),
)
_EXACT_TAGS = (
    ("[INFO]", "INFO"),
    ("[OK]", "OK"),
    ("[SUCCESS]", "OK"),
    ("[WARNING]", "WARNING"),
    ("[ERROR]", "ERROR"),
    ("[CRITICAL]", "ERROR"),
    ("[WARN]", "WARN"),
)


class LogHighlighter(QSyntaxHighlighter):
    TRACEBACK_STATE = 1

    def __init__(self, document, colors: dict[str, str] | None = None):
        super().__init__(document)
        self._colors = colors or {}
        self._formats: dict[str, QTextCharFormat] = {}
        self._fmt_default: QTextCharFormat | None = None
        self._log_prefix = QRegularExpression(r"^\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\s+\[")
        self._update_formats()

    def set_colors(self, colors: dict[str, str]) -> None:
        self._colors = colors or {}
        self._update_formats()
        self.rehighlight()

    def _update_formats(self) -> None:
        self._formats.clear()
        for key, value in (self._colors or {}).items():
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(value))
            self._formats[key.upper()] = fmt
        self._fmt_default = self._formats.get("DEFAULT")
        if "WARN" not in self._formats and "WARNING" in self._formats:
            self._formats["WARN"] = self._formats["WARNING"]

    def _apply_format(self, level: str, text: str) -> None:
        if not text:
            return
        fmt = self._formats.get(level.upper()) or self._fmt_default
        if fmt:
            self.setFormat(0, len(text), fmt)

    @staticmethod
    def _extract_level(text: str) -> str | None:
        if len(text) >= 24 and text[20] == "[":
            end_idx = text.find("]", 21, 32)
            if end_idx > 21 and (mapped := _TAG_TO_LEVEL.get(text[21:end_idx])):
                return mapped
        if "[" in text:
            for token, level in _EXACT_TAGS:
                if token in text:
                    return level
            upper = text.upper()
            for token, level in _ORDERED_TAGS:
                if token in upper:
                    return level
        if "TRACEBACK (MOST RECENT CALL LAST)" in text.upper():
            return "ERROR"
        return None

    def _looks_like_log_line(self, text: str) -> bool:
        if (
            len(text) >= 21
            and text[4] == "-"
            and text[7] == "-"
            and text[10] == " "
            and text[13] == ":"
            and text[16] == ":"
            and text[20] == "["
        ):
            return True
        return self._log_prefix.match(text).hasMatch()

    def highlightBlock(self, text: str) -> None:
        if not text:
            self.setCurrentBlockState(0)
            return
        level = self._extract_level(text)
        if level:
            self._apply_format(level, text)
            is_tb = level == "ERROR" and (
                "TRACEBACK (MOST RECENT CALL LAST)" in text.upper()
                or self.previousBlockState() == self.TRACEBACK_STATE
            )
            self.setCurrentBlockState(self.TRACEBACK_STATE if is_tb else 0)
            return
        if self.previousBlockState() == self.TRACEBACK_STATE and not self._looks_like_log_line(
            text
        ):
            self._apply_format("ERROR", text)
            self.setCurrentBlockState(self.TRACEBACK_STATE)
            return
        self._apply_format("DEFAULT", text)
        self.setCurrentBlockState(0)
