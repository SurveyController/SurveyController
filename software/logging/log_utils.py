import contextlib
import logging
import os
import queue
import re
import shutil
import sys
import threading
import traceback
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from software.app.config import (
    AUTO_SAVE_LOG_RETENTION_COUNT_SETTING_KEY,
    AUTO_SAVE_LOG_RETENTION_OPTIONS,
    AUTO_SAVE_LOGS_SETTING_KEY,
    DEFAULT_AUTO_SAVE_LOG_RETENTION_COUNT,
    DEFAULT_AUTO_SAVE_LOGS,
    LOG_BUFFER_CAPACITY,
    LOG_FORMAT,
    app_settings,
    get_bool_from_qsettings,
    get_int_from_qsettings,
)
from software.app.user_paths import get_user_logs_directory

ORIGINAL_STDOUT = sys.stdout
ORIGINAL_STDERR = sys.stderr
ORIGINAL_EXCEPTHOOK = sys.excepthook
_popup_handler: Callable[[str, str, str], bool | None] | None = None
_NOISY_LOG_PATTERNS = (
    "QFluentWidgets Pro is now released",
    "https://qfluentwidgets.com/pages/pro",
)
_DEDUPED_LOG_STATE: dict[str, str] = {}
_DEDUPED_LOG_LOCK = threading.Lock()
_SESSION_LOG_HANDLER: logging.Handler | None = None
_SESSION_LOG_PATH = ""
_SESSION_LOG_LOCK = threading.Lock()
_SESSION_LOG_BACKFILLED = False
_DELETE_SESSION_LOG_ON_SHUTDOWN = False
_LOG_LISTENER_ID = 0
_SENSITIVE_LOG_PATTERNS = ("Authorization: Bearer ", "refresh_token", "access_token")
_OK_KEYWORDS = tuple(
    [
        "成功",
        "已完成",
        "解析完成",
        "填写完成",
        "填写成功",
        "提交成功",
        "保存成功",
        "恢复成功",
        "加载上次配置",
        "已加载上次配置",
        "加载完成",
    ]
)
_NEGATIVE_KEYWORDS = ("未成功", "未完成", "失败", "错误", "异常")


def _should_filter_noise(message: str) -> bool:
    if message is None:
        return True
    text = str(message)
    return not text.strip() or any(pattern in text for pattern in _NOISY_LOG_PATTERNS)


def _safe_internal_log(message: str, exc: BaseException | None = None) -> None:
    try:
        ORIGINAL_STDERR.write(f"[LogInternal] {message}\n")
        if exc is not None:
            ORIGINAL_STDERR.write(
                "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            )
        ORIGINAL_STDERR.flush()
    except Exception:
        with contextlib.suppress(Exception):
            ORIGINAL_STDERR.write("[LogInternal] safe log failed\n")
            ORIGINAL_STDERR.flush()


def log_suppressed_exception(
    context: str, exc: BaseException | None = None, *, level: int = logging.INFO
) -> None:
    try:
        if exc is None:
            logging.log(level, "[Suppressed] %s", context)
        else:
            logging.log(level, "[Suppressed] %s: %s", context, exc, exc_info=True)
    except Exception as inner_exc:
        _safe_internal_log("log_suppressed_exception failed", inner_exc)


def log_deduped_message(key: str, message: str, *, level: int = logging.INFO) -> bool:
    k, msg = str(key or "").strip(), str(message or "").strip()
    if not k or not msg:
        return False
    try:
        with _DEDUPED_LOG_LOCK:
            if _DEDUPED_LOG_STATE.get(k) == msg:
                return False
            _DEDUPED_LOG_STATE[k] = msg
        logging.log(level, msg)
        return True
    except Exception as inner_exc:
        _safe_internal_log("log_deduped_message failed", inner_exc)
        return False


def reset_deduped_log_message(key: str) -> None:
    if not (k := str(key or "").strip()):
        return
    try:
        with _DEDUPED_LOG_LOCK:
            _DEDUPED_LOG_STATE.pop(k, None)
    except Exception as inner_exc:
        _safe_internal_log("reset_deduped_log_message failed", inner_exc)


class StreamToLogger:
    def __init__(self, logger: logging.Logger, level: int, stream=None):
        self.logger, self.level, self.stream, self._buffer = logger, level, stream, ""

    def _forward_stream(self, op_name: str, *args: str) -> None:
        if not self.stream:
            return
        try:
            getattr(self.stream, op_name)(*args)
        except Exception as exc:
            _safe_internal_log(f"StreamToLogger.{op_name} failed", exc)

    def write(self, message: str):
        if message is None:
            return
        text = str(message)
        if not _should_filter_noise(text):
            self._buffer += text.replace("\r", "")
            if "\n" in self._buffer:
                parts = self._buffer.split("\n")
                self._buffer = parts.pop()
                for line in parts:
                    if not _should_filter_noise(line):
                        self.logger.log(self.level, line)
        self._forward_stream("write", message)

    def flush(self):
        if self._buffer and not _should_filter_noise(self._buffer):
            self.logger.log(self.level, self._buffer)
        self._buffer = ""
        self._forward_stream("flush")


@dataclass(slots=True)
class LogBufferEntry:
    text: str
    category: str
    seq: int = 0


def _enqueue_record(
    q: queue.Queue, record: logging.LogRecord, handler: logging.Handler, label: str
) -> None:
    try:
        q.put_nowait(record)
    except queue.Full:
        _safe_internal_log(f"{label} queue full, dropping log")
    except Exception:
        handler.handleError(record)


def _drain_batch[T](
    q: queue.Queue[T], first: T, max_size: int, stop_sentinel: object = None
) -> list[T]:
    batch = [first]
    while len(batch) < max_size:
        try:
            item = q.get_nowait()
        except queue.Empty:
            break
        if stop_sentinel is not None and item is stop_sentinel:
            q.put_nowait(item)
            break
        batch.append(item)
    return batch


class LogBufferHandler(logging.Handler):
    _ANSI_ESCAPE_PATTERN = re.compile(r"\x1b\[[0-9;]*m")

    def __init__(self, capacity: int = LOG_BUFFER_CAPACITY):
        super().__init__()
        self.capacity = capacity
        self._queue: queue.Queue = queue.Queue(maxsize=max(1000, int(capacity or 0) * 4))
        self._records: deque[LogBufferEntry] = deque(maxlen=capacity if capacity else None)
        self._records_lock = threading.RLock()
        self._next_seq = 0
        self._version = 0
        self._version_lock = threading.Lock()
        self._listeners: dict[int, Callable[[int], None]] = {}
        self._listeners_lock = threading.Lock()
        self._worker_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self.setFormatter(logging.Formatter(LOG_FORMAT, datefmt="%Y-%m-%d %H:%M:%S"))
        self._start_worker()

    def _start_worker(self):
        if self._worker_thread and self._worker_thread.is_alive():
            return
        self._stop_event.clear()
        self._worker_thread = threading.Thread(
            target=self._worker_loop, daemon=True, name="LogBufferWorker"
        )
        self._worker_thread.start()

    def _bump_version_and_notify(self) -> None:
        with self._version_lock:
            self._version += 1
            current_version = self._version
        with self._listeners_lock:
            listeners = list(self._listeners.values())
        for listener in listeners:
            try:
                listener(current_version)
            except Exception as exc:
                _safe_internal_log("LogBufferHandler listener failed", exc)

    def _append_entries(self, entries: list[LogBufferEntry]) -> None:
        if not entries:
            return
        with self._records_lock:
            for entry in entries:
                self._next_seq += 1
                entry.seq = self._next_seq
            self._records.extend(entries)

    def _worker_loop(self):
        while not self._stop_event.is_set():
            try:
                try:
                    first = self._queue.get(timeout=0.1)
                except queue.Empty:
                    continue
                entries = [
                    e
                    for r in _drain_batch(self._queue, first, 100)
                    if (e := self._build_entry(r)) is not None
                ]
                self._append_entries(entries)
                self._bump_version_and_notify()
            except Exception as exc:
                _safe_internal_log("LogBufferHandler worker loop failed", exc)

    def _build_entry(self, record: logging.LogRecord) -> LogBufferEntry | None:
        try:
            message = self.format(record)
            if self._should_filter_sensitive(message) or _should_filter_noise(message):
                return None
            message = self._strip_ansi_codes(message)
            category = self._determine_category(record, message)
            return LogBufferEntry(
                text=self._apply_category_label(message, record.levelname, category),
                category=category,
            )
        except Exception as exc:
            _safe_internal_log("LogBufferHandler process_record failed", exc)
            return None

    def _process_record(self, record: logging.LogRecord):
        if (entry := self._build_entry(record)) is not None:
            self._append_entries([entry])

    def emit(self, record: logging.LogRecord):
        _enqueue_record(self._queue, record, self, "LogBufferHandler")

    def get_records(self, _try_lock: bool = False) -> list[LogBufferEntry]:
        with self._records_lock:
            return list(self._records)

    def get_records_since(self, last_seq: int) -> tuple[list[LogBufferEntry], bool]:
        with self._records_lock:
            total = len(self._records)
            if total == 0:
                return [], last_seq > 0
            if last_seq <= 0:
                return list(self._records), True
            newest_seq = self._records[-1].seq
            if newest_seq <= last_seq:
                return [], False
            new_count = newest_seq - last_seq
            if last_seq < self._records[0].seq - 1 or new_count >= total:
                return list(self._records), True
            return [self._records[total - new_count + i] for i in range(new_count)], False

    def get_version(self) -> int:
        with self._version_lock:
            return self._version

    def add_listener(self, listener: Callable[[int], None]) -> int:
        global _LOG_LISTENER_ID
        if not callable(listener):
            return 0
        with self._listeners_lock:
            _LOG_LISTENER_ID += 1
            self._listeners[_LOG_LISTENER_ID] = listener
            return _LOG_LISTENER_ID

    def remove_listener(self, listener_id: int) -> None:
        if listener_id:
            with self._listeners_lock:
                self._listeners.pop(int(listener_id), None)

    def stop(self):
        self._stop_event.set()
        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=1.0)

    def flush_remaining(self):
        try:
            processed = False
            while not self._queue.empty():
                try:
                    self._process_record(self._queue.get_nowait())
                    processed = True
                except queue.Empty:
                    break
            if processed:
                self._bump_version_and_notify()
        except Exception as exc:
            _safe_internal_log("LogBufferHandler flush_remaining failed", exc)

    @staticmethod
    def _strip_ansi_codes(text: str) -> str:
        return (
            LogBufferHandler._ANSI_ESCAPE_PATTERN.sub("", text) if text and "\x1b" in text else text
        )

    @staticmethod
    def _should_filter_sensitive(message: str) -> bool:
        return bool(message) and any(pattern in message for pattern in _SENSITIVE_LOG_PATTERNS)

    @staticmethod
    def _determine_category(record: logging.LogRecord, message: str) -> str:
        custom = getattr(record, "log_category", None)
        if isinstance(custom, str) and (norm := custom.strip().upper()) in {
            "INFO",
            "OK",
            "WARNING",
            "ERROR",
        }:
            return norm
        if record.levelno >= logging.ERROR:
            return "ERROR"
        if record.levelno >= logging.WARNING:
            return "WARNING"
        if (
            record.levelname.upper() in {"OK", "SUCCESS"}
            or "[OK]" in message
            or "[SUCCESS]" in message
            or message[:2].upper() == "OK"
            or (
                any(kw in message for kw in _OK_KEYWORDS)
                and not any(neg in message for neg in _NEGATIVE_KEYWORDS)
            )
        ):
            return "OK"
        return "INFO"

    @staticmethod
    def _apply_category_label(message: str, original_level: str, category: str) -> str:
        if not message or not original_level:
            return message
        orig, target = f"[{original_level.upper()}]", f"[{category.upper()}]"
        if (idx := message.find(orig)) != -1:
            rem = message[idx + len(orig) :]
            trimmed = rem.lstrip()
            if trimmed.startswith(target):
                ws = rem[: len(rem) - len(trimmed)]
                return f"{message[:idx]}{target}{ws}{trimmed[len(target) :]}"
            if orig != target:
                return message.replace(orig, target, 1)
        return message


class AsyncFileHandler(logging.Handler):
    _STOP = object()

    def __init__(self, filename: str, *, encoding: str = "utf-8", batch_size: int = 200):
        super().__init__()
        self.baseFilename = os.path.abspath(filename)
        self.encoding = encoding
        self._batch_size = max(1, int(batch_size or 1))
        self._queue: queue.Queue = queue.Queue(maxsize=10000)
        self._closed = False
        self._write_lock = threading.Lock()
        self._worker_thread = threading.Thread(
            target=self._worker_loop, daemon=True, name="SessionLogFileWriter"
        )
        self._worker_thread.start()

    def emit(self, record: logging.LogRecord) -> None:
        if not self._closed:
            _enqueue_record(self._queue, record, self, "AsyncFileHandler")

    def _worker_loop(self) -> None:
        try:
            with open(self.baseFilename, "a", encoding=self.encoding) as stream:
                while (item := self._queue.get()) is not self._STOP:
                    lines: list[str] = []
                    for record in _drain_batch(self._queue, item, self._batch_size, self._STOP):
                        try:
                            lines.append(self.format(record))
                        except Exception as exc:
                            _safe_internal_log("AsyncFileHandler write failed", exc)
                    if lines:
                        with self._write_lock:
                            try:
                                stream.write("\n".join(lines) + "\n")
                                stream.flush()
                            except Exception as exc:
                                _safe_internal_log("AsyncFileHandler write failed", exc)
        except Exception as exc:
            _safe_internal_log("AsyncFileHandler worker failed", exc)

    def flush(self) -> None:
        deadline = datetime.now().timestamp() + 2.0
        while not self._queue.empty() and datetime.now().timestamp() < deadline:
            threading.Event().wait(0.01)
        with self._write_lock:
            pass

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        with contextlib.suppress(queue.Full):
            self._queue.put_nowait(self._STOP)
        if self._worker_thread.is_alive():
            self._worker_thread.join(timeout=2.0)
        super().close()


LOG_BUFFER_HANDLER = LogBufferHandler()

_root_logger = logging.getLogger()
if not any(isinstance(h, LogBufferHandler) for h in _root_logger.handlers):
    _root_logger.addHandler(LOG_BUFFER_HANDLER)
_root_logger.setLevel(logging.INFO)


def _create_session_log_file_path() -> str:
    logs_dir = get_user_logs_directory()
    os.makedirs(logs_dir, exist_ok=True)
    return os.path.join(logs_dir, datetime.now().strftime("session_%Y%m%d_%H%M%S.log"))


def _backfill_session_log_from_buffer() -> None:
    global _SESSION_LOG_BACKFILLED
    if _SESSION_LOG_BACKFILLED or not _SESSION_LOG_PATH:
        return
    if not (records := LOG_BUFFER_HANDLER.get_records()):
        _SESSION_LOG_BACKFILLED = True
        return
    try:
        with open(_SESSION_LOG_PATH, "a", encoding="utf-8") as file:
            for entry in records:
                if text := str(getattr(entry, "text", "") or ""):
                    file.write(f"{text}\n")
        _SESSION_LOG_BACKFILLED = True
    except Exception as exc:
        _safe_internal_log("backfill session log from buffer failed", exc)


def _ensure_session_log_handler(root_logger: logging.Logger | None = None) -> str:
    global _SESSION_LOG_HANDLER, _SESSION_LOG_PATH
    logger = root_logger or logging.getLogger()
    with _SESSION_LOG_LOCK:
        if _SESSION_LOG_HANDLER is not None and _SESSION_LOG_PATH:
            return _SESSION_LOG_PATH
        session_log_path = _create_session_log_file_path()
        handler = AsyncFileHandler(session_log_path, encoding="utf-8")
        handler.setFormatter(logging.Formatter(LOG_FORMAT, datefmt="%Y-%m-%d %H:%M:%S"))
        logger.addHandler(handler)
        _SESSION_LOG_HANDLER = handler
        _SESSION_LOG_PATH = session_log_path
        _backfill_session_log_from_buffer()
        return session_log_path


def flush_session_log_file() -> None:
    if (handler := _SESSION_LOG_HANDLER) is None:
        return
    with _SESSION_LOG_LOCK:
        try:
            handler.flush()
        except Exception as exc:
            _safe_internal_log("flush_session_log_file failed", exc)


def get_current_session_log_path() -> str:
    return str(_SESSION_LOG_PATH or "")


def setup_logging():
    root_logger = logging.getLogger()
    if not root_logger.handlers:
        logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, datefmt="%Y-%m-%d %H:%M:%S")
    root_logger.setLevel(logging.INFO)
    if not any(isinstance(h, LogBufferHandler) for h in root_logger.handlers):
        root_logger.addHandler(LOG_BUFFER_HANDLER)
    _ensure_session_log_handler(root_logger)
    for noisy_logger in ("urllib3", "httpx", "httpcore"):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)
    if not isinstance(sys.stdout, StreamToLogger):
        sys.stdout = StreamToLogger(root_logger, logging.INFO, stream=ORIGINAL_STDOUT)
        sys.stderr = StreamToLogger(root_logger, logging.ERROR, stream=ORIGINAL_STDERR)

        def _handle_unhandled_exception(exc_type, exc_value, exc_traceback):
            if not issubclass(exc_type, KeyboardInterrupt):
                root_logger.error("未处理的异常", exc_info=(exc_type, exc_value, exc_traceback))
            if ORIGINAL_EXCEPTHOOK is not None:
                ORIGINAL_EXCEPTHOOK(exc_type, exc_value, exc_traceback)

        sys.excepthook = _handle_unhandled_exception


def register_popup_handler(handler: Callable[[str, str, str], bool | None] | None) -> None:
    global _popup_handler
    _popup_handler = handler


def _dispatch_popup(
    kind: str, title: str, message: str, default: bool | None = None
) -> bool | None:
    level = (
        logging.INFO
        if kind in {"info", "confirm"}
        else logging.ERROR
        if kind == "error"
        else logging.WARNING
    )
    logging.log(level, f"[Popup {kind.upper()}] {title} | {message}")
    if _popup_handler:
        try:
            return _popup_handler(kind, title, message)
        except Exception:
            logging.info("popup handler failed", exc_info=True)
    return default


def _ensure_logs_dir(runtime_directory: str) -> str:
    if not (normalized := os.path.abspath(str(runtime_directory or "").strip())):
        raise ValueError("runtime_directory 不能为空")
    logs_dir = (
        normalized
        if os.path.basename(normalized).lower() == "logs"
        else os.path.join(normalized, "logs")
    )
    os.makedirs(logs_dir, exist_ok=True)
    return logs_dir


def _resolve_export_log_path(runtime_directory: str, file_path: str | None) -> str:
    if not runtime_directory:
        raise ValueError("runtime_directory 不能为空")
    if file_path:
        if parent_dir := os.path.dirname(file_path):
            os.makedirs(parent_dir, exist_ok=True)
        return file_path
    return os.path.join(
        _ensure_logs_dir(runtime_directory), datetime.now().strftime("log_%Y%m%d_%H%M%S.txt")
    )


def get_auto_save_log_settings() -> tuple[bool, int]:
    settings = app_settings()
    enabled = get_bool_from_qsettings(
        settings.value(AUTO_SAVE_LOGS_SETTING_KEY), DEFAULT_AUTO_SAVE_LOGS
    )
    keep_count = get_int_from_qsettings(
        settings.value(AUTO_SAVE_LOG_RETENTION_COUNT_SETTING_KEY),
        DEFAULT_AUTO_SAVE_LOG_RETENTION_COUNT,
        minimum=1,
        maximum=max(AUTO_SAVE_LOG_RETENTION_OPTIONS),
    )
    return bool(enabled), int(keep_count)


def prune_session_log_files(runtime_directory: str, keep_count: int) -> int:
    logs_dir = _ensure_logs_dir(runtime_directory)
    candidates: list[tuple[float, str]] = []
    for name in os.listdir(logs_dir):
        if name.startswith("session_") and name.endswith(".log"):
            path = os.path.join(logs_dir, name)
            if os.path.isfile(path):
                with contextlib.suppress(OSError):
                    candidates.append((os.path.getmtime(path), path))
    candidates.sort(reverse=True)
    removed = 0
    for _mtime, path in candidates[max(1, int(keep_count)) :]:
        try:
            os.remove(path)
            removed += 1
        except OSError as exc:
            _safe_internal_log(f"prune_session_log_files failed: {path}", exc)
    return removed


def finalize_session_log_persistence(runtime_directory: str) -> None:
    global _DELETE_SESSION_LOG_ON_SHUTDOWN
    enabled, keep_count = get_auto_save_log_settings()
    last_session_path = os.path.join(_ensure_logs_dir(runtime_directory), "last_session.log")
    if enabled:
        export_full_log_to_file(
            runtime_directory, last_session_path, fallback_records=LOG_BUFFER_HANDLER.get_records()
        )
        prune_session_log_files(runtime_directory, keep_count)
        _DELETE_SESSION_LOG_ON_SHUTDOWN = False
        return
    _DELETE_SESSION_LOG_ON_SHUTDOWN = True
    try:
        if os.path.isfile(last_session_path):
            os.remove(last_session_path)
    except OSError as exc:
        _safe_internal_log(
            "finalize_session_log_persistence failed to remove last_session.log", exc
        )


def save_log_records_to_file(
    records: list[LogBufferEntry], runtime_directory: str, file_path: str | None = None
) -> str:
    resolved_path = _resolve_export_log_path(runtime_directory, file_path)
    with open(resolved_path, "w", encoding="utf-8") as f:
        f.write("\n".join(entry.text for entry in (records or [])))
    return resolved_path


def export_full_log_to_file(
    runtime_directory: str,
    file_path: str | None = None,
    *,
    fallback_records: list[LogBufferEntry] | None = None,
) -> str:
    resolved_path = _resolve_export_log_path(runtime_directory, file_path)
    session_log_path = get_current_session_log_path()
    if session_log_path and os.path.isfile(session_log_path):
        flush_session_log_file()
        src, dst = os.path.abspath(session_log_path), os.path.abspath(resolved_path)
        if os.path.normcase(src) == os.path.normcase(dst):
            return resolved_path
        try:
            with open(src, encoding="utf-8") as source, open(dst, "w", encoding="utf-8") as target:
                shutil.copyfileobj(source, target)
            return resolved_path
        except Exception as exc:
            _safe_internal_log(
                "export_full_log_to_file fallback to buffer failed to read session log", exc
            )
    records = fallback_records if fallback_records is not None else LOG_BUFFER_HANDLER.get_records()
    return save_log_records_to_file(records, runtime_directory, resolved_path)


def log_popup_error(title: str, message: str, **kwargs: object) -> bool | None:
    del kwargs
    return _dispatch_popup("error", title, message, default=False)


def shutdown_logging():
    try:
        session_log_path = str(_SESSION_LOG_PATH or "")
        LOG_BUFFER_HANDLER.flush_remaining()
        flush_session_log_file()
        LOG_BUFFER_HANDLER.stop()
        sys.stdout, sys.stderr = ORIGINAL_STDOUT, ORIGINAL_STDERR
        root_logger = logging.getLogger()
        for handler in root_logger.handlers[:]:
            with contextlib.suppress(Exception):
                handler.close()
                root_logger.removeHandler(handler)
        if (
            _DELETE_SESSION_LOG_ON_SHUTDOWN
            and session_log_path
            and os.path.isfile(session_log_path)
        ):
            try:
                os.remove(session_log_path)
            except OSError as exc:
                _safe_internal_log("shutdown_logging failed to remove session log", exc)
    except Exception as exc:
        _safe_internal_log("shutdown_logging failed", exc)
