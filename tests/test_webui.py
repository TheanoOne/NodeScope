from __future__ import annotations

import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from nodescope.preferences import PreferencesStore
from nodescope.webui import WebApi, _result_dict, _run_on_window_ui_thread
from nodescope.models import NodeResult, RunSummary


class WebUiBackendTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(
            prefix="nodescope-webui-", dir=Path(__file__).parent
        )
        self.root = Path(self.temp.name)
        self.api = WebApi()
        self.api.preferences = PreferencesStore(
            self.root / "data", self.root / "fallback"
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_dragged_yaml_content_is_saved_and_loaded(self) -> None:
        content = """
proxies:
  - name: 拖入节点
    type: trojan
    server: 127.0.0.1
    port: 443
    password: test
"""
        result = self.api.load_yaml_content("my config.yaml", content)
        self.assertTrue(result["ok"])
        self.assertEqual([node.name for node in self.api.nodes], ["拖入节点"])
        self.assertTrue(
            (self.root / "data" / "imports" / "my_config.yaml").is_file()
        )

    def test_client_result_contains_no_proxy_credentials(self) -> None:
        payload = _result_dict(
            NodeResult(
                index=1,
                name="测试",
                type="vmess",
                status="success",
                average_mb_s=10,
            )
        )
        self.assertNotIn("password", payload)
        self.assertNotIn("server", payload)
        self.assertEqual(payload["udp"], "未测试")

    def test_maximize_action_reports_restore_state(self) -> None:
        class DummyWindow:
            state = "normal"

            def maximize(self) -> None:
                self.state = "maximized"

            def restore(self) -> None:
                self.state = "normal"

            def minimize(self) -> None:
                pass

        self.api.window = DummyWindow()  # type: ignore[assignment]

        maximized = self.api.window_action("maximize")
        self.assertTrue(maximized["maximized"])
        self.assertEqual(self.api.poll()["window_maximized"], True)

        restored = self.api.window_action("maximize")
        self.assertFalse(restored["maximized"])
        self.assertEqual(self.api.poll()["window_maximized"], False)

    def test_state_exposes_current_background_path(self) -> None:
        background = self.root / "custom-background.jpg"
        self.api.preferences.set_background(str(background))

        self.assertEqual(
            self.api._state()["background_path"],
            str(background.resolve()),
        )

    def test_test_settings_are_saved_and_loaded_from_preferences(self) -> None:
        options = {
            "ping_count": 6,
            "timeout_seconds": 5,
            "speed_duration_seconds": 9,
            "speed_cap_mb": 512,
            "latency_url": "https://example.com/204",
            "speed_url": "https://example.com/speed.bin",
            "name_filter": "日本",
            "parallel_nodes": 4,
        }
        saved = self.api.save_settings(options)
        reloaded = PreferencesStore(
            self.root / "data",
            self.root / "fallback",
        )

        self.assertTrue(saved["ok"])
        self.assertEqual(saved["settings"], options)
        self.assertEqual(reloaded.preferences.test_settings, options)

    def test_invalid_test_settings_do_not_overwrite_saved_values(self) -> None:
        self.api.preferences.set_test_settings({"ping_count": 3})

        result = self.api.save_settings(
            {
                "ping_count": 0,
                "timeout_seconds": 3,
                "speed_duration_seconds": 4,
                "speed_cap_mb": 128,
                "latency_url": "https://example.com/204",
                "speed_url": "https://example.com/speed.bin",
                "name_filter": "",
                "parallel_nodes": 3,
            }
        )

        self.assertFalse(result["ok"])
        self.assertEqual(
            self.api.preferences.preferences.test_settings,
            {"ping_count": 3},
        )

    def test_saved_settings_are_restored_when_api_starts(self) -> None:
        options = {
            "ping_count": 7,
            "timeout_seconds": 6,
            "speed_duration_seconds": 10,
            "speed_cap_mb": 256,
            "latency_url": "https://example.com/204",
            "speed_url": "https://example.com/speed.bin",
            "name_filter": "美国",
            "parallel_nodes": 2,
        }
        store = PreferencesStore(self.root / "data", self.root / "fallback")
        store.set_test_settings(options)

        with patch("nodescope.webui.PreferencesStore", return_value=store):
            restored = WebApi()

        self.assertEqual(restored.settings.ping_count, 7)
        self.assertEqual(restored.settings.latency_url, options["latency_url"])
        self.assertEqual(restored.settings.parallel_nodes, 2)

    def test_legacy_default_speed_cap_is_migrated_to_32_mb(self) -> None:
        options = {
            "ping_count": 3,
            "timeout_seconds": 3,
            "speed_duration_seconds": 4,
            "speed_cap_mb": 128,
            "latency_url": "https://example.com/204",
            "speed_url": "https://example.com/speed.bin",
            "name_filter": "",
            "parallel_nodes": 3,
        }
        store = PreferencesStore(self.root / "data", self.root / "fallback")
        store.set_test_settings(options, revision=0)

        with patch("nodescope.webui.PreferencesStore", return_value=store):
            api = WebApi()
            api.bootstrap()

        reloaded = PreferencesStore(self.root / "data", self.root / "fallback")
        self.assertEqual(api.settings.speed_cap_mb, 32)
        self.assertEqual(
            reloaded.preferences.test_settings["speed_cap_mb"], 32
        )
        self.assertEqual(reloaded.preferences.test_settings_revision, 2)

    def test_custom_speed_cap_is_not_overwritten_by_migration(self) -> None:
        options = {
            "ping_count": 3,
            "timeout_seconds": 3,
            "speed_duration_seconds": 4,
            "speed_cap_mb": 64,
            "latency_url": "https://example.com/204",
            "speed_url": "https://example.com/speed.bin",
            "name_filter": "",
            "parallel_nodes": 3,
        }
        store = PreferencesStore(self.root / "data", self.root / "fallback")
        store.set_test_settings(options, revision=0)

        with patch("nodescope.webui.PreferencesStore", return_value=store):
            api = WebApi()
            api.bootstrap()

        reloaded = PreferencesStore(self.root / "data", self.root / "fallback")
        self.assertEqual(api.settings.speed_cap_mb, 64)
        self.assertEqual(
            reloaded.preferences.test_settings["speed_cap_mb"], 64
        )
        self.assertEqual(reloaded.preferences.test_settings_revision, 2)

    def test_poll_updates_progress_summary_and_running_elapsed(self) -> None:
        self.api.summary = RunSummary(total_nodes=10)
        self.api.busy = True
        self.api._run_started_at = time.monotonic() - 6
        self.api.events.put(
            {
                "type": "node_finished",
                "summary": {
                    "completed_nodes": 3,
                    "total_nodes": 10,
                    "total_bytes": 1_000_000,
                    "elapsed_seconds": 4.0,
                },
            }
        )

        summary = self.api.poll()["summary"]

        self.assertEqual(summary["completed_nodes"], 3)
        self.assertEqual(summary["total_bytes"], 1_000_000)
        self.assertGreaterEqual(summary["elapsed_seconds"], 6.0)

    def test_file_dialog_helper_runs_callback_on_native_ui_thread(self) -> None:
        class FakeNative:
            def __init__(self) -> None:
                self.invoked = 0

            def Invoke(self, action: object) -> None:
                self.invoked += 1
                action()

        native = FakeNative()
        window = SimpleNamespace(native=native)
        fake_system = types.ModuleType("System")
        fake_system.Action = lambda callback: callback

        with patch.dict(sys.modules, {"System": fake_system}):
            result = _run_on_window_ui_thread(window, lambda: ("选择结果",))

        self.assertEqual(result, ("选择结果",))
        self.assertEqual(native.invoked, 1)

    def test_choose_background_selection_uses_ui_thread_dialog(self) -> None:
        image_path = self.root / "background.png"
        Image.new("RGB", (20, 20), (30, 40, 50)).save(image_path)

        class FakeNative:
            def Invoke(self, action: object) -> None:
                action()

        window = SimpleNamespace(
            native=FakeNative(),
            create_file_dialog=lambda *_args, **_kwargs: (str(image_path),),
        )
        self.api.window = window  # type: ignore[assignment]
        fake_system = types.ModuleType("System")
        fake_system.Action = lambda callback: callback

        with patch.dict(sys.modules, {"System": fake_system}):
            result = self.api.choose_background()

        self.assertTrue(result["ok"])
        self.assertEqual(result["background_path"], str(image_path.resolve()))


if __name__ == "__main__":
    unittest.main()
