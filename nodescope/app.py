from __future__ import annotations

import ctypes
import logging
import os
import platform
import sys

from . import APP_NAME, __version__
from .logging_setup import configure_logging, install_exception_hooks


logger = logging.getLogger(__name__)


def main() -> int:
    log_path = configure_logging()
    if log_path is not None:
        install_exception_hooks()
    logger.info(
        "启动 %s v%s | platform=%s | python=%s | frozen=%s",
        APP_NAME,
        __version__,
        platform.platform(),
        platform.python_version(),
        bool(getattr(sys, "frozen", False)),
    )
    if log_path is not None:
        logger.info("诊断日志文件：%s", log_path)
    if "--diagnose" in sys.argv:
        from .diagnose import run_diagnose

        return run_diagnose(sys.argv[sys.argv.index("--diagnose") + 1 :])
    if os.name == "nt":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass
    try:
        try:
            from .webui import run_web_app

            run_web_app()
        except Exception:
            logger.exception("WebView 界面启动失败")
            if os.environ.get("NODESCOPE_FORCE_WEBUI") == "1":
                raise
            from .ui import run_app

            run_app()
    except Exception as exc:
        logger.exception("NodeScope 启动失败")
        if os.environ.get("NODESCOPE_DEBUG") == "1":
            raise
        if os.name == "nt":
            ctypes.windll.user32.MessageBoxW(
                0, f"NodeScope 启动失败：\n{exc}", "NodeScope", 0x10
            )
        else:
            print(f"NodeScope 启动失败：{exc}", file=sys.stderr)
        return 1
    logger.info("NodeScope 正常退出")
    return 0
