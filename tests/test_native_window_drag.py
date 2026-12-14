from __future__ import annotations

import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from nodescope.webui import (
    WebApi,
    _begin_native_window_drag,
    _begin_native_window_drag_from_native,
)


class FakeFunction:
    def __init__(self, result: int) -> None:
        self.result = result
        self.calls: list[tuple[object, ...]] = []
        self.restype = None
        self.argtypes = None

    def __call__(self, *args: object) -> int:
        self.calls.append(args)
        return self.result


class FakeCursorPos(FakeFunction):
    def __init__(self, result: int, x: int, y: int) -> None:
        super().__init__(result)
        self.x = x
        self.y = y

    def __call__(self, pointer: object) -> int:
        self.calls.append((pointer,))
        if self.result:
            point = pointer._obj  # type: ignore[attr-defined]
            point.x = self.x
            point.y = self.y
        return self.result


class FakeUser32:
    def __init__(
        self,
        hwnd: int = 12345,
        *,
        cursor_result: int = 1,
        cursor_x: int = 320,
        cursor_y: int = 240,
    ) -> None:
        self.GetForegroundWindow = FakeFunction(hwnd)
        self.GetCursorPos = FakeCursorPos(
            cursor_result,
            cursor_x,
            cursor_y,
        )
        self.ReleaseCapture = FakeFunction(1)
        self.PostMessageW = FakeFunction(1)


class FakeNativeWindow:
    class Handle:
        @staticmethod
        def ToInt64() -> int:
            return 12345

    def Invoke(self, action: object) -> None:
        action()


@unittest.skipUnless(sys.platform == "win32", "仅测试 Windows 原生拖动")
class NativeWindowDragTests(unittest.TestCase):
    def test_native_drag_sends_single_caption_move_message(self) -> None:
        user32 = FakeUser32()

        self.assertTrue(_begin_native_window_drag(user32))
        self.assertEqual(user32.ReleaseCapture.calls, [()])
        expected_lparam = ((240 & 0xFFFF) << 16) | (320 & 0xFFFF)
        self.assertEqual(
            user32.PostMessageW.calls,
            [(12345, 0x00A1, 2, expected_lparam)],
        )

    def test_missing_foreground_window_does_not_post_message(self) -> None:
        user32 = FakeUser32(hwnd=0)

        self.assertFalse(_begin_native_window_drag(user32))
        self.assertEqual(user32.ReleaseCapture.calls, [])
        self.assertEqual(user32.PostMessageW.calls, [])

    def test_missing_cursor_position_falls_back_to_zero_lparam(self) -> None:
        user32 = FakeUser32(cursor_result=0)

        self.assertTrue(_begin_native_window_drag(user32))
        self.assertEqual(
            user32.PostMessageW.calls,
            [(12345, 0x00A1, 2, 0)],
        )

    def test_negative_monitor_coordinates_are_packed_as_signed_words(self) -> None:
        user32 = FakeUser32(cursor_x=-120, cursor_y=35)

        self.assertTrue(_begin_native_window_drag(user32))
        expected_lparam = ((35 & 0xFFFF) << 16) | ((-120) & 0xFFFF)
        self.assertEqual(
            user32.PostMessageW.calls,
            [(12345, 0x00A1, 2, expected_lparam)],
        )

    def test_explicit_window_handle_skips_foreground_lookup(self) -> None:
        user32 = FakeUser32(hwnd=999)

        self.assertTrue(_begin_native_window_drag(user32, hwnd=12345))
        self.assertEqual(user32.GetForegroundWindow.calls, [])
        self.assertEqual(user32.PostMessageW.calls[0][0], 12345)

    def test_ui_thread_invoke_uses_native_handle(self) -> None:
        with patch(
            "nodescope.webui._begin_native_window_drag",
            return_value=True,
        ) as begin_drag:
            self.assertTrue(
                _begin_native_window_drag_from_native(FakeNativeWindow())
            )

        begin_drag.assert_called_once_with(hwnd=12345)

    def test_api_starts_drag_through_native_window(self) -> None:
        native = FakeNativeWindow()
        api = WebApi.__new__(WebApi)
        api.window = SimpleNamespace(native=native)
        with patch(
            "nodescope.webui._begin_native_window_drag_from_native",
            return_value=True,
        ) as begin_drag:
            result = api.start_window_drag()

        self.assertTrue(result["ok"])
        begin_drag.assert_called_once_with(native)


if __name__ == "__main__":
    unittest.main()
