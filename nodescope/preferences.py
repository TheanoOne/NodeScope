from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class Preferences:
    last_yaml_path: str = ""
    window_material: str = "Mica"
    theme_mode: str = "System"
    background_path: str = ""
    test_settings: dict[str, Any] = field(default_factory=dict)
    test_settings_revision: int = 0


class PreferencesStore:
    """Stores only non-secret UI preferences, never subscriptions or proxy data."""

    def __init__(
        self,
        data_dir: Path | None = None,
        fallback_dir: Path | None = None,
    ) -> None:
        self.data_dir = data_dir or _default_data_dir()
        self.fallback_dir = fallback_dir or _fallback_data_dir()
        self.preferences = Preferences()
        self.active_path = self.data_dir / "settings.json"
        self._load()

    def set_last_yaml(self, path: str) -> bool:
        self.preferences.last_yaml_path = str(Path(path).resolve())
        return self._save()

    def set_window_material(self, material: str) -> bool:
        self.preferences.window_material = material
        return self._save()

    def set_theme_mode(self, mode: str) -> bool:
        self.preferences.theme_mode = mode
        return self._save()

    def set_background(self, path: str) -> bool:
        self.preferences.background_path = str(Path(path).resolve()) if path else ""
        return self._save()

    def set_test_settings(
        self,
        settings: dict[str, Any],
        revision: int | None = None,
    ) -> bool:
        self.preferences.test_settings = dict(settings)
        if revision is not None:
            self.preferences.test_settings_revision = int(revision)
        return self._save()

    def _load(self) -> None:
        for directory in (self.data_dir, self.fallback_dir):
            path = directory / "settings.json"
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(raw, dict):
                continue
            last_path = raw.get("last_yaml_path", "")
            material = raw.get("window_material", "Mica")
            theme_mode = raw.get("theme_mode", "System")
            background_path = raw.get("background_path", "")
            test_settings = raw.get("test_settings", {})
            test_settings_revision = raw.get("test_settings_revision", 0)
            self.preferences = Preferences(
                last_yaml_path=last_path if isinstance(last_path, str) else "",
                window_material=(
                    material if material in {"None", "Acrylic", "Mica", "MicaAlt"} else "Mica"
                ),
                theme_mode=(
                    theme_mode
                    if theme_mode in {"System", "Light", "Dark"}
                    else "System"
                ),
                background_path=(
                    background_path if isinstance(background_path, str) else ""
                ),
                test_settings=(
                    test_settings if isinstance(test_settings, dict) else {}
                ),
                test_settings_revision=(
                    test_settings_revision
                    if isinstance(test_settings_revision, int)
                    else 0
                ),
            )
            self.active_path = path
            return

    def _save(self) -> bool:
        payload = json.dumps(asdict(self.preferences), ensure_ascii=False, indent=2)
        for directory in (self.data_dir, self.fallback_dir):
            try:
                directory.mkdir(parents=True, exist_ok=True)
                target = directory / "settings.json"
                temporary = directory / "settings.json.tmp"
                temporary.write_text(payload + "\n", encoding="utf-8")
                os.replace(temporary, target)
                self.active_path = target
                return True
            except OSError:
                continue
        return False


def _default_data_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "NodeScopeData"
    return Path(__file__).resolve().parent.parent / "NodeScopeData"


def _fallback_data_dir() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "NodeScope"
    return Path.home() / ".nodescope"
