from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from nodescope.preferences import Preferences
from nodescope.webui import run_web_app


class StartupResponsivenessTests(unittest.TestCase):
    def test_window_is_created_before_saved_config_is_loaded(self) -> None:
        fake_api = SimpleNamespace(
            preferences=SimpleNamespace(
                preferences=Preferences(
                    window_material="MicaAlt",
                    theme_mode="Dark",
                )
            )
        )
        fake_window = object()
        with (
            patch("nodescope.webui.WebApi", return_value=fake_api),
            patch(
                "nodescope.webui.webview.create_window",
                return_value=fake_window,
            ) as create_window,
            patch("nodescope.webui.webview.start") as start,
        ):
            run_web_app()

        create_window.assert_called_once()
        start.assert_called_once()
        html = create_window.call_args.kwargs["html"]
        self.assertFalse(create_window.call_args.kwargs.get("hidden", False))
        self.assertFalse(create_window.call_args.kwargs["easy_drag"])
        self.assertIsNotNone(start.call_args.args[0])
        self.assertIn(
            '<script id="bootstrap-data" type="application/json">null</script>',
            html,
        )
        self.assertIn('data-theme="dark"', html)
        self.assertIn('data-material="MicaAlt"', html)

    def test_frontend_uses_non_overlapping_adaptive_polling(self) -> None:
        root = Path(__file__).resolve().parent.parent / "web"
        script = (root / "app.js").read_text(encoding="utf-8")
        html = (root / "index.html").read_text(encoding="utf-8")

        self.assertNotIn("setInterval(pollBackend", script)
        self.assertIn("pollInFlight", script)
        self.assertIn("schedulePoll(state.busy ? 300 : 800)", script)
        self.assertIn("scheduleBridgeInit(120)", script)
        self.assertIn(
            'id="btn-import" class="btn secondary" disabled',
            html,
        )
        self.assertIn(
            'id="btn-settings" class="btn secondary" disabled',
            html,
        )


if __name__ == "__main__":
    unittest.main()
