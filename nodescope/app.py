from __future__ import annotations

import ctypes
import os
import sys


def main() -> int:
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
            if os.environ.get("NODESCOPE_FORCE_WEBUI") == "1":
                raise
            from .ui import run_app

            run_app()
    except Exception as exc:
        if os.environ.get("NODESCOPE_DEBUG") == "1":
            raise
        if os.name == "nt":
            ctypes.windll.user32.MessageBoxW(
                0, f"NodeScope 启动失败：\n{exc}", "NodeScope", 0x10
            )
        else:
            print(f"NodeScope 启动失败：{exc}", file=sys.stderr)
        return 1
    return 0
