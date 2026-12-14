from __future__ import annotations

import os
from dataclasses import dataclass


THEME_MODES = ("System", "Light", "Dark")


@dataclass(frozen=True)
class Palette:
    name: str
    window_bg: str
    panel: str
    text: str
    muted: str
    border: str
    header_bg: str
    row_alt: str
    accent: str
    accent_dark: str
    secondary: str
    secondary_hover: str
    green: str
    blue: str
    amber: str
    red: str
    shadow: str
    image_overlay: tuple[int, int, int, int]
    menu_bg: str
    menu_active: str


LIGHT = Palette(
    name="Light",
    window_bg="#edf0f4",
    panel="#fbfcfd",
    text="#202631",
    muted="#727c8b",
    border="#d6dce5",
    header_bg="#f5f7fa",
    row_alt="#f8fafc",
    accent="#d97945",
    accent_dark="#bf6132",
    secondary="#f2f4f7",
    secondary_hover="#e8ebf0",
    green="#1f9a78",
    blue="#2389ce",
    amber="#c98216",
    red="#d95656",
    shadow="#8994a3",
    image_overlay=(248, 245, 241, 145),
    menu_bg="#fbfcfd",
    menu_active="#f1e7df",
)

DARK = Palette(
    name="Dark",
    window_bg="#0f1117",
    panel="#1a1d25",
    text="#f4f0ed",
    muted="#b4aaa4",
    border="#343741",
    header_bg="#20232b",
    row_alt="#1e2129",
    accent="#ff8a50",
    accent_dark="#e97238",
    secondary="#292c35",
    secondary_hover="#343842",
    green="#58d5a8",
    blue="#6bb8ff",
    amber="#ffc267",
    red="#ff7777",
    shadow="#050608",
    image_overlay=(8, 8, 12, 178),
    menu_bg="#24262e",
    menu_active="#3a302c",
)


def resolve_theme(mode: str) -> str:
    if mode == "Light":
        return "Light"
    if mode == "Dark":
        return "Dark"
    return "Dark" if system_is_dark() else "Light"


def palette_for(theme: str) -> Palette:
    return DARK if theme == "Dark" else LIGHT


def system_is_dark() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _kind = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return int(value) == 0
    except (OSError, ValueError, TypeError):
        return False
