from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from nodescope.preferences import PreferencesStore


class PreferencesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(
            prefix="nodescope-preferences-", dir=Path(__file__).parent
        )
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_last_yaml_path_is_saved_and_loaded(self) -> None:
        data_dir = self.root / "portable"
        fallback = self.root / "fallback"
        yaml_path = self.root / "配置 with space.yaml"
        yaml_path.write_text("proxies: []\n", encoding="utf-8")

        store = PreferencesStore(data_dir, fallback)
        self.assertTrue(store.set_last_yaml(str(yaml_path)))
        self.assertTrue(store.set_window_material("MicaAlt"))
        self.assertTrue(store.set_theme_mode("Dark"))
        self.assertTrue(store.set_background(str(yaml_path)))
        test_settings = {
            "ping_count": 5,
            "timeout_seconds": 4.5,
            "speed_duration_seconds": 8.0,
            "speed_cap_mb": 256,
            "latency_url": "https://example.com/204",
            "speed_url": "https://example.com/speed.bin",
            "name_filter": "香港",
            "parallel_nodes": 2,
        }
        self.assertTrue(store.set_test_settings(test_settings, revision=2))
        self.assertTrue(store.active_path.is_file())

        reloaded = PreferencesStore(data_dir, fallback)
        self.assertEqual(
            reloaded.preferences.last_yaml_path, str(yaml_path.resolve())
        )
        self.assertEqual(reloaded.preferences.window_material, "MicaAlt")
        self.assertEqual(reloaded.preferences.theme_mode, "Dark")
        self.assertEqual(
            reloaded.preferences.background_path, str(yaml_path.resolve())
        )
        self.assertEqual(reloaded.preferences.test_settings, test_settings)
        self.assertEqual(reloaded.preferences.test_settings_revision, 2)

    def test_invalid_settings_fall_back_to_empty_preferences(self) -> None:
        data_dir = self.root / "portable"
        fallback = self.root / "fallback"
        data_dir.mkdir()
        (data_dir / "settings.json").write_text("{broken", encoding="utf-8")
        store = PreferencesStore(data_dir, fallback)
        self.assertEqual(store.preferences.last_yaml_path, "")

    def test_fallback_directory_is_used_when_primary_is_not_writable(self) -> None:
        blocker = self.root / "not-a-directory"
        blocker.write_text("file", encoding="utf-8")
        fallback = self.root / "fallback"
        store = PreferencesStore(blocker, fallback)
        self.assertTrue(store.set_last_yaml(str(blocker)))
        self.assertEqual(store.active_path.parent, fallback)
        self.assertTrue((fallback / "settings.json").is_file())


if __name__ == "__main__":
    unittest.main()
