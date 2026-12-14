from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from nodescope.preferences import PreferencesStore
from nodescope.webui import WebApi, _result_dict
from nodescope.models import NodeResult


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


if __name__ == "__main__":
    unittest.main()
