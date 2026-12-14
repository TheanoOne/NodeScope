from __future__ import annotations

import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace

from tkinterdnd2 import TkinterDnD

from nodescope.ui import MainWindow
from nodescope.preferences import PreferencesStore


class DropTargetTests(unittest.TestCase):
    def test_yaml_path_with_spaces_is_loaded(self) -> None:
        try:
            root = TkinterDnD.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk unavailable: {exc}")
        root.withdraw()
        window = MainWindow(root)
        captured: list[str] = []
        window._begin_load = captured.append  # type: ignore[method-assign]
        try:
            with tempfile.TemporaryDirectory(
                prefix="nodescope drop ", dir=Path(__file__).parent
            ) as temp_dir:
                path = Path(temp_dir) / "配置 with space.yaml"
                path.write_text("proxies: []\n", encoding="utf-8")
                event = SimpleNamespace(data=f"{{{path}}}")
                result = window._drop_files(event)
                self.assertEqual(result, "break")
                self.assertEqual(captured, [str(path)])
        finally:
            window._destroyed = True
            root.destroy()

    def test_startup_auto_loads_saved_yaml(self) -> None:
        try:
            root = TkinterDnD.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk unavailable: {exc}")
        root.withdraw()
        try:
            with tempfile.TemporaryDirectory(
                prefix="nodescope auto ", dir=Path(__file__).parent
            ) as temp_dir:
                base = Path(temp_dir)
                yaml_path = base / "last.yaml"
                yaml_path.write_text(
                    """
proxies:
  - name: 自动加载节点
    type: trojan
    server: 127.0.0.1
    port: 443
    password: test
""",
                    encoding="utf-8",
                )
                store = PreferencesStore(base / "data", base / "fallback")
                store.set_last_yaml(str(yaml_path))
                window = MainWindow(root, preference_store=store)
                window._auto_load_last_yaml()
                deadline = time.monotonic() + 3
                while not window.nodes and time.monotonic() < deadline:
                    root.update()
                    time.sleep(0.03)
                self.assertEqual([node.name for node in window.nodes], ["自动加载节点"])
                window._destroyed = True
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
