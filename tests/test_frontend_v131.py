from __future__ import annotations

import unittest
from pathlib import Path


class FrontendV131Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        root = Path(__file__).resolve().parent.parent / "web"
        cls.html = (root / "index.html").read_text(encoding="utf-8")
        cls.css = (root / "style.css").read_text(encoding="utf-8")
        cls.script = (root / "app.js").read_text(encoding="utf-8")

    def test_background_picker_is_inside_settings(self) -> None:
        import_button = self.html.index('id="btn-import"')
        subscribe_button = self.html.index('id="btn-subscribe"')
        settings_button = self.html.index('id="btn-settings"')

        self.assertLess(import_button, subscribe_button)
        self.assertLess(subscribe_button, settings_button)
        self.assertNotIn('id="btn-background"', self.html)
        self.assertIn('id="btn-background-path"', self.html)
        self.assertIn('id="background-path-value"', self.html)
        self.assertGreater(
            self.html.index('id="btn-background-path"'),
            self.html.index('id="set-parallel"'),
        )

    def test_titlebar_and_custom_dropdown_contract(self) -> None:
        self.assertIn("grid-template-rows: 42px minmax(0, 1fr);", self.css)
        self.assertIn(".appearance-field .select-pill", self.css)
        self.assertNotIn('id="theme-select"', self.html)
        self.assertNotIn('id="material-select"', self.html)
        self.assertEqual(self.html.count('role="listbox"'), 2)
        self.assertIn('id="theme-trigger"', self.html)
        self.assertIn('id="material-trigger"', self.html)
        settings_start = self.html.index('id="settings-modal"')
        self.assertGreater(self.html.index('id="theme-trigger"'), settings_start)
        self.assertGreater(self.html.index('id="material-trigger"'), settings_start)
        self.assertLess(
            self.html.index('id="material-trigger"'),
            self.html.index('id="btn-background-path"'),
        )
        self.assertNotIn("localStorage", self.script)
        self.assertIn("api.save_settings", self.script)

    def test_table_updates_are_incremental_and_bars_do_not_flicker(self) -> None:
        self.assertIn("const resultRows = new Map();", self.script)
        self.assertNotIn("body.replaceChildren();", self.script)
        self.assertIn("if (tableChanged) renderTable();", self.script)
        self.assertIn('dataset.clickBound !== "true"', self.script)
        self.assertNotIn(".sparkline .speed-bar:hover", self.css)
        self.assertNotIn("transition: opacity", self.css)

    def test_titlebar_uses_one_native_drag_request(self) -> None:
        self.assertNotIn("pywebview-drag-region", self.html)
        self.assertIn('class="title-drag"', self.html)
        self.assertIn(
            'addEventListener("mousedown", startWindowDrag)',
            self.script,
        )
        self.assertIn("start_window_drag", self.script)
        self.assertNotIn('addEventListener("mousemove"', self.script)

    def test_repeated_drags_are_not_blocked_by_a_delayed_lock(self) -> None:
        start = self.script.index("async function startWindowDrag")
        end = self.script.index("function bindEvents", start)
        body = self.script[start:end]

        self.assertNotIn("dragResetTimer", self.script)
        self.assertNotIn("setTimeout", body)
        self.assertIn("finally", body)
        self.assertIn("releaseWindowDrag();", body)


if __name__ == "__main__":
    unittest.main()
