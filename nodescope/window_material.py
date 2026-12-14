from __future__ import annotations

import ctypes
import os
from ctypes import wintypes


MATERIALS = ("None", "Acrylic", "Mica", "MicaAlt")
_BACKDROP_TYPES = {
    "None": 1,
    "Mica": 2,
    "Acrylic": 3,
    "MicaAlt": 4,
}


def apply_material(root, material: str, dark: bool = False) -> bool:
    """Apply a Windows 11 DWM backdrop when available."""

    if os.name != "nt" or material not in MATERIALS:
        return False
    try:
        root.update_idletasks()
        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi
        hwnd = user32.GetParent(root.winfo_id())
        if not hwnd:
            hwnd = root.winfo_id()
        ancestor = user32.GetAncestor(hwnd, 2)  # GA_ROOT
        if ancestor:
            hwnd = ancestor

        dark_mode = ctypes.c_int(1 if dark else 0)
        backdrop = ctypes.c_int(_BACKDROP_TYPES[material])
        corner = ctypes.c_int(2)  # DWMWCP_ROUND
        border = wintypes.DWORD(0x003B3632 if dark else 0x00E4DED7)
        caption = wintypes.DWORD(0x001E1511 if dark else 0x00FDFAF8)
        caption_text = wintypes.DWORD(0x00F5F0ED if dark else 0x00312620)

        dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_mode), 4)
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(corner), 4)
        dwmapi.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(border), 4)
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(caption), 4)
        dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(caption_text), 4)
        result = dwmapi.DwmSetWindowAttribute(
            hwnd, 38, ctypes.byref(backdrop), 4
        )
        return result == 0
    except (AttributeError, OSError, ctypes.ArgumentError):
        return False
