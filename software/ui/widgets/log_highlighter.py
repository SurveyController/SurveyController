from __future__ import annotations

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat


class LogHighlighter(QSyntaxHighlighter):
    TRACEBACK_STATE = 1

    def __init__(self, document, colors: dict[str, str] | None = None):
        super().__init__(document)
        self._colors = colors or {}
        self._formats: dict[str, QTextCharFormat] = {}
        self._fmt_info: QTextCharFormat | None = None
        self._fmt_ok: QTextCharFormat | None = None
        self._fmt_warning: QTextCharFormat | None = None
        self._fmt_warn: QTextCharFormat | None = None
        self._fmt_error: QTextCharFormat | None = None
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
        default_fmt = self._formats.get("DEFAULT")
        self._fmt_default = default_fmt
        self._fmt_info = self._formats.get("INFO") or default_fmt
        self._fmt_ok = self._formats.get("OK") or default_fmt
        self._fmt_warning = self._formats.get("WARNING") or default_fmt
        self._fmt_warn = self._formats.get("WARN") or self._fmt_warning
        self._fmt_error = self._formats.get("ERROR") or default_fmt

    def _apply_format(self, level: str, text: str) -> None:
        if not text:
            return
        if level == "INFO":
            fmt = self._fmt_info
        elif level == "OK":
            fmt = self._fmt_ok
        elif level == "WARNING":
            fmt = self._fmt_warning
        elif level == "ERROR":
            fmt = self._fmt_error
        elif level == "WARN":
            fmt = self._fmt_warn
        else:
            fmt = self._formats.get(level.upper()) or self._fmt_default
        if fmt:
            self.setFormat(0, len(text), fmt)

    @staticmethod
    def _extract_level(text: str) -> str | None:
        if len(text) >= 24 and text[20] == "[":
            end_idx = text.find("]", 21, 32)
            if end_idx > 21:
                tag = text[21:end_idx]
                if tag == "INFO":
                    return "INFO"
                if tag == "OK" or tag == "SUCCESS":
                    return "OK"
                if tag == "WARNING":
                    return "WARNING"
                if tag == "ERROR" or tag == "CRITICAL":
                    return "ERROR"
                if tag == "WARN":
                    return "WARN"
        if "[" in text:
            if "[INFO]" in text:
                return "INFO"
            if "[OK]" in text or "[SUCCESS]" in text:
                return "OK"
            if "[WARNING]" in text:
                return "WARNING"
            if "[ERROR]" in text or "[CRITICAL]" in text:
                return "ERROR"
            if "[WARN]" in text:
                return "WARN"
            upper = text.upper()
            if "[ERROR]" in upper or "[CRITICAL]" in upper:
                return "ERROR"
            if "[WARNING]" in upper:
                return "WARNING"
            if "[WARN]" in upper:
                return "WARN"
            if "[OK]" in upper or "[SUCCESS]" in upper:
                return "OK"
            if "[INFO]" in upper:
                return "INFO"
        if (
            "Traceback (most recent call last)" in text
            or "TRACEBACK (MOST RECENT CALL LAST)" in text.upper()
        ):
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
            if level == "ERROR" and (
                "Traceback (most recent call last)" in text
                or "TRACEBACK (MOST RECENT CALL LAST)" in text.upper()
            ):
                self.setCurrentBlockState(self.TRACEBACK_STATE)
            else:
                self.setCurrentBlockState(
                    self.TRACEBACK_STATE
                    if level == "ERROR" and self.previousBlockState() == self.TRACEBACK_STATE
                    else 0
                )
            return

        if self.previousBlockState() == self.TRACEBACK_STATE and not self._looks_like_log_line(
            text
        ):
            self._apply_format("ERROR", text)
            self.setCurrentBlockState(self.TRACEBACK_STATE)
            return

        self._apply_format("DEFAULT", text)
        self.setCurrentBlockState(0)
