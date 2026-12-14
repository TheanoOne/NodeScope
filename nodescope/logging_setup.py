from __future__ import annotations

import logging
import os
import re
import sys
import tempfile
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import urlsplit


MAX_LOG_BYTES = 2 * 1024 * 1024
BACKUP_COUNT = 3
_HANDLER_MARKER = "_nodescope_diagnostic_handler"
_LOG_PATH: Path | None = None

_URL_RE = re.compile(r"https?://[^\s'\"<>]+", re.I)
_BEARER_RE = re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]+", re.I)
_SECRET_RE = re.compile(
    r"""(?ix)
    (
      ["']?
      (?:password|passwd|token|secret|authorization|api[_-]?key)
      ["']?
      \s*[:=]\s*
    )
    (["']?)
    ([^"'\s,;}\]]+)
    (\2)
    """
)


def redact_text(value: object) -> str:
    text = str(value)

    def redact_url(match: re.Match[str]) -> str:
        raw = match.group(0)
        try:
            parsed = urlsplit(raw)
            host = parsed.hostname or "redacted"
            port = f":{parsed.port}" if parsed.port else ""
            return f"{parsed.scheme}://{host}{port}/…[已脱敏]"
        except (TypeError, ValueError):
            return "[已脱敏链接]"

    text = _URL_RE.sub(redact_url, text)
    text = _BEARER_RE.sub("Bearer ***", text)
    text = _SECRET_RE.sub(lambda match: f"{match.group(1)}{match.group(2)}***{match.group(2)}", text)
    return text


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact_text(super().format(record))


class PywebviewIntrospectionNoiseFilter(logging.Filter):
    """忽略 pywebview 遍历原生窗口对象时产生的已知线程告警。

    pywebview 会在后台线程枚举 ``window.native``；其中部分 WinForms 属性
    只能从 UI 线程读取，因此每次启动都会出现一批与 NodeScope 无关的
    ERROR 堆栈。这里只过滤这一类固定的内部噪声，其他 pywebview 错误
    仍会完整写入诊断日志。
    """

    _NOISY_PREFIX = "Error while processing window.native."

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == "pywebview" and record.levelno == logging.ERROR:
            try:
                message = record.getMessage()
            except Exception:
                return True
            if message.startswith(self._NOISY_PREFIX):
                return False
        return True


def _candidate_log_dirs() -> list[Path]:
    if getattr(sys, "frozen", False):
        portable = Path(sys.executable).resolve().parent / "NodeScopeData" / "logs"
    else:
        portable = Path(__file__).resolve().parent.parent / "NodeScopeData" / "logs"
    candidates = [portable]
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        candidates.append(Path(local_app_data) / "NodeScope" / "logs")
    candidates.append(Path(tempfile.gettempdir()) / "NodeScope" / "logs")
    return candidates


def configure_logging(
    log_dir: Path | None = None,
    *,
    force: bool = False,
) -> Path | None:
    global _LOG_PATH
    root = logging.getLogger()
    for existing in list(root.handlers):
        if getattr(existing, _HANDLER_MARKER, False):
            if not force:
                return _LOG_PATH
            root.removeHandler(existing)
            existing.close()

    candidates = [log_dir] if log_dir is not None else _candidate_log_dirs()
    for candidate in candidates:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            target = candidate / "nodescope.log"
            handler = RotatingFileHandler(
                target,
                maxBytes=MAX_LOG_BYTES,
                backupCount=BACKUP_COUNT,
                encoding="utf-8",
            )
            handler.setLevel(logging.INFO)
            handler.setFormatter(
                RedactingFormatter(
                    "%(asctime)s %(levelname)s [%(threadName)s] "
                    "%(name)s: %(message)s",
                    datefmt="%Y-%m-%d %H:%M:%S",
                )
            )
            handler.addFilter(PywebviewIntrospectionNoiseFilter())
            setattr(handler, _HANDLER_MARKER, True)
            root.setLevel(logging.WARNING)
            root.addHandler(handler)
            logging.getLogger("nodescope").setLevel(logging.INFO)
            _LOG_PATH = target
            return target
        except OSError:
            continue
    _LOG_PATH = None
    return None


def shutdown_logging() -> None:
    global _LOG_PATH
    root = logging.getLogger()
    for existing in list(root.handlers):
        if getattr(existing, _HANDLER_MARKER, False):
            root.removeHandler(existing)
            existing.close()
    _LOG_PATH = None


def get_log_path() -> Path | None:
    return _LOG_PATH


def install_exception_hooks() -> None:
    logger = logging.getLogger(__name__)

    def handle_exception(exc_type, exc_value, traceback) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, traceback)
            return
        logger.critical(
            "Python 主线程未捕获异常",
            exc_info=(exc_type, exc_value, traceback),
        )

    def handle_thread_exception(args: threading.ExceptHookArgs) -> None:
        logger.critical(
            "后台线程未捕获异常 thread=%s",
            getattr(args.thread, "name", "unknown"),
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = handle_exception
    threading.excepthook = handle_thread_exception
