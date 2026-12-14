from __future__ import annotations

import copy
import ctypes
import math
import os
import queue
import sys
import threading
import time
import tkinter as tk
from dataclasses import dataclass
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter import font as tkfont
from typing import Any, Callable

from tkinterdnd2 import DND_FILES, TkinterDnD
from PIL import Image, ImageDraw, ImageFilter, ImageOps, ImageTk

from . import APP_NAME, __version__
from .benchmark import BenchmarkCancelled, BenchmarkEngine
from .config_loader import ConfigLoadError, load_config
from .exporters import export_csv, export_json, format_bytes, format_duration
from .mihomo import MihomoError, MihomoRunner
from .models import LoadedConfig, NodeResult, ProxyNode, RunSummary, TestSettings
from .preferences import PreferencesStore
from .theme import (
    DARK,
    LIGHT,
    THEME_MODES,
    Palette,
    palette_for,
    resolve_theme,
)
from .window_material import MATERIALS, apply_material


BG = "#eef1f5"
PANEL = "#ffffff"
TEXT = "#1f2937"
MUTED = "#7b8492"
BORDER = "#d9dee7"
ACCENT = "#0a84ff"
ACCENT_DARK = "#006fd6"
HEADER_BG = "#f7f9fc"
ROW_ALT = "#fafbfd"
GREEN = "#1c9b78"
BLUE = "#1686d9"
AMBER = "#c98216"
RED = "#d95656"
SECONDARY = "#f3f4f7"
SECONDARY_HOVER = "#e9ecf1"
CURRENT_PALETTE = LIGHT
THEME_LABELS = {
    "System": "跟随系统",
    "Light": "浅色",
    "Dark": "深色",
}
TITLEBAR_HEIGHT = 42
RESIZE_MARGIN = 6


def _activate_palette(palette: Palette) -> None:
    global CURRENT_PALETTE, BG, PANEL, TEXT, MUTED, BORDER, ACCENT, ACCENT_DARK
    global HEADER_BG, ROW_ALT, GREEN, BLUE, AMBER, RED, SECONDARY, SECONDARY_HOVER
    CURRENT_PALETTE = palette
    BG = palette.window_bg
    PANEL = palette.panel
    TEXT = palette.text
    MUTED = palette.muted
    BORDER = palette.border
    HEADER_BG = palette.header_bg
    ROW_ALT = palette.row_alt
    ACCENT = palette.accent
    ACCENT_DARK = palette.accent_dark
    GREEN = palette.green
    BLUE = palette.blue
    AMBER = palette.amber
    RED = palette.red
    SECONDARY = palette.secondary
    SECONDARY_HOVER = palette.secondary_hover


@dataclass(frozen=True)
class Column:
    key: str
    title: str
    width: int
    kind: str = "text"


COLUMNS = (
    Column("index", "序号", 48),
    Column("name", "节点名称", 235),
    Column("type", "类型", 95),
    Column("rtt", "延迟 RTT", 82, "latency"),
    Column("rtt_std", "RTT 标准差", 98, "latency"),
    Column("http_latency", "HTTP 延迟", 92, "latency"),
    Column("average", "平均速度", 102, "speed"),
    Column("maximum", "最大速度", 102, "speed"),
    Column("samples", "每秒速度", 220, "chart"),
    Column("udp", "UDP 类型", 95),
)
MAX_CHART_BARS = 48


def _compact_speed_samples(samples: list[float]) -> list[float]:
    if len(samples) <= MAX_CHART_BARS:
        return list(samples)
    compacted: list[float] = []
    for index in range(MAX_CHART_BARS):
        start = index * len(samples) // MAX_CHART_BARS
        end = max(start + 1, (index + 1) * len(samples) // MAX_CHART_BARS)
        compacted.append(max(samples[start:end]))
    return compacted


class RoundedButton(tk.Canvas):
    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command: Callable[[], None],
        *,
        variant: str = "secondary",
        height: int = 34,
        padx: int = 15,
    ) -> None:
        self._parent_bg = str(parent.cget("bg"))
        self._command = command
        self._variant = variant
        self._height = height
        self._padx = padx
        self._font = tkfont.Font(family="Microsoft YaHei UI", size=9, weight="normal")
        self._text = text
        self._state = "normal"
        self._hover = False
        self._pressed = False
        width = max(76, self._font.measure(text) + padx * 2 + 4)
        super().__init__(
            parent,
            width=width,
            height=height,
            bg=self._parent_bg,
            highlightthickness=0,
            cursor="hand2",
        )
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._draw()

    def configure(self, cnf=None, **kwargs):  # type: ignore[override]
        if isinstance(cnf, dict):
            kwargs = {**cnf, **kwargs}
            cnf = None
        state = kwargs.pop("state", None)
        text = kwargs.pop("text", None)
        if text is not None:
            self._text = str(text)
            self._resize()
        if state is not None:
            self._state = "normal" if state == "normal" else "disabled"
            self.configure(cursor="hand2" if self._state == "normal" else "arrow")
        result = super().configure(cnf, **kwargs) if kwargs or cnf else None
        self._draw()
        return result

    config = configure

    def set_state(self, state: str) -> None:
        self.configure(state=state)

    def _resize(self) -> None:
        self.configure(
            width=max(
                76,
                self._font.measure(self._text) + self._padx * 2 + 4,
            )
        )

    def _on_enter(self, _event: tk.Event[Any]) -> None:
        self._hover = True
        self._draw()

    def _on_leave(self, _event: tk.Event[Any]) -> None:
        self._hover = False
        self._pressed = False
        self._draw()

    def _on_press(self, _event: tk.Event[Any]) -> None:
        if self._state == "normal":
            self._pressed = True
            self._draw()

    def _on_release(self, _event: tk.Event[Any]) -> None:
        should_run = self._state == "normal" and self._pressed
        self._pressed = False
        self._draw()
        if should_run:
            self._command()

    def _draw(self) -> None:
        self.delete("all")
        width = int(self.cget("width"))
        height = self._height
        enabled = self._state == "normal"
        if not enabled:
            if CURRENT_PALETTE.name == "Dark":
                fill, outline, text_color = "#23262f", "#30333c", "#687281"
            else:
                fill, outline, text_color = "#eef0f3", "#e2e5ea", "#a8afb9"
        elif self._variant == "accent":
            fill = ACCENT_DARK if self._hover or self._pressed else ACCENT
            outline, text_color = fill, "#ffffff"
        elif self._variant == "danger":
            if CURRENT_PALETTE.name == "Dark":
                fill = "#48282b" if self._hover else "#382225"
                outline, text_color = "#5c3337", "#ff8b8b"
            else:
                fill = "#ffe9e9" if self._hover else "#fff4f4"
                outline, text_color = "#f2cccc", RED
        elif self._variant == "subtle":
            fill = CURRENT_PALETTE.menu_active if self._hover else self._parent_bg
            outline, text_color = fill, ACCENT
        else:
            fill = SECONDARY_HOVER if self._hover else SECONDARY
            outline, text_color = BORDER, TEXT
        y = 1 if self._pressed else 0
        _rounded_rect(
            self,
            1,
            1 + y,
            width - 1,
            height - 1 + y,
            radius=10,
            fill=fill,
            outline=outline,
            width=1,
        )
        self.create_text(
            width / 2,
            (height - 1) / 2 + y,
            text=self._text,
            fill=text_color,
            font=self._font,
        )


def _rounded_rect(
    canvas: tk.Canvas,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    radius: float,
    **kwargs: Any,
) -> int:
    points = [
        x1 + radius,
        y1,
        x2 - radius,
        y1,
        x2,
        y1,
        x2,
        y1 + radius,
        x2,
        y2 - radius,
        x2,
        y2,
        x2 - radius,
        y2,
        x1 + radius,
        y2,
        x1,
        y2,
        x1,
        y2 - radius,
        x1,
        y1 + radius,
        x1,
        y1,
    ]
    return canvas.create_polygon(points, smooth=True, splinesteps=24, **kwargs)


class RoundedProgressBar(tk.Canvas):
    def __init__(self, parent: tk.Misc, height: int = 14) -> None:
        self._parent_bg = str(parent.cget("bg"))
        super().__init__(
            parent,
            height=height,
            bg=self._parent_bg,
            highlightthickness=0,
            cursor="arrow",
        )
        self._value = 0.0
        self._maximum = 1.0
        self.bind("<Configure>", lambda _event: self._draw())
        self._draw()

    def configure(self, cnf=None, **kwargs):  # type: ignore[override]
        if isinstance(cnf, dict):
            kwargs = {**cnf, **kwargs}
            cnf = None
        if "maximum" in kwargs:
            try:
                self._maximum = max(1.0, float(kwargs.pop("maximum")))
            except (TypeError, ValueError):
                self._maximum = 1.0
        if "value" in kwargs:
            try:
                self._value = float(kwargs.pop("value"))
            except (TypeError, ValueError):
                self._value = 0.0
        result = super().configure(cnf, **kwargs) if kwargs or cnf else None
        self._draw()
        return result

    config = configure

    def set_progress(self, value: float, maximum: float | None = None) -> None:
        self.configure(value=value, **({"maximum": maximum} if maximum else {}))

    def _draw(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        height = int(self.cget("height"))
        if width <= 2:
            return
        stroke = max(8, height - 2)
        start = stroke / 2 + 1
        end = width - stroke / 2 - 1
        y = height / 2
        self.create_line(
            start,
            y,
            end,
            y,
            width=stroke,
            fill=CURRENT_PALETTE.border,
            capstyle=tk.ROUND,
        )
        ratio = min(1.0, max(0.0, self._value / self._maximum))
        if ratio <= 0:
            return
        usable = max(4, width - 2)
        right = start + max(stroke, usable * ratio)
        self.create_line(
            start,
            y,
            min(end, right),
            y,
            width=stroke,
            fill=ACCENT,
            capstyle=tk.ROUND,
        )


class RoundedCard(tk.Canvas):
    def __init__(
        self,
        parent: tk.Misc,
        *,
        fill: str = PANEL,
        border: str = BORDER,
        radius: int = 10,
        padding: int = 8,
        fit_height: bool = False,
    ) -> None:
        self._parent_bg = str(parent.cget("bg"))
        self._fill = fill
        self._border = border
        self._radius = radius
        self._padding = padding
        self._fit_height = fit_height
        super().__init__(
            parent,
            height=padding * 2 + 2,
            bg=self._parent_bg,
            highlightthickness=0,
        )
        self.content = tk.Frame(self, bg=fill, highlightthickness=0)
        self._content_window = self.create_window(
            padding,
            padding,
            anchor="nw",
            window=self.content,
        )
        self.bind("<Configure>", lambda _event: self._draw())
        if fit_height:
            self.content.bind("<Configure>", self._fit_to_content)
        self.after_idle(self._draw)

    def _fit_to_content(self, _event: tk.Event[Any]) -> None:
        requested = self.content.winfo_reqheight() + self._padding * 2 + 2
        if abs(int(self.cget("height")) - requested) > 1:
            self.configure(height=requested)

    def _draw(self) -> None:
        self.delete("card")
        width = max(1, self.winfo_width())
        height = max(1, self.winfo_height())
        _rounded_rect(
            self,
            1,
            1,
            width - 1,
            height - 1,
            radius=self._radius,
            fill=self._fill,
            outline=self._border,
            width=1,
            tags="card",
        )
        self.itemconfigure(
            self._content_window,
            width=max(1, width - self._padding * 2),
            height=max(1, height - self._padding * 2),
        )
        self.tag_lower("card")


class ResultTable(tk.Frame):
    def __init__(
        self,
        parent: tk.Misc,
        on_sort: Callable[[str], None],
        on_select: Callable[[NodeResult | None], None],
    ) -> None:
        super().__init__(parent, bg=PANEL, highlightthickness=0)
        self.on_sort = on_sort
        self.on_select = on_select
        self.results: list[NodeResult] = []
        self.sort_key = "http_latency"
        self.sort_desc = False
        self.row_height = 30
        self.header_height = 38
        self.total_width = sum(column.width for column in COLUMNS)
        self.selected_name: str | None = None
        self._dirty = False

        self.header = tk.Canvas(
            self,
            height=self.header_height,
            bg=HEADER_BG,
            highlightthickness=0,
            scrollregion=(0, 0, self.total_width, self.header_height),
        )
        self.body = tk.Canvas(
            self,
            bg=PANEL,
            highlightthickness=0,
            scrollregion=(0, 0, self.total_width, 0),
        )
        self.vbar = ttk.Scrollbar(self, orient="vertical", command=self.body.yview)
        self.hbar = ttk.Scrollbar(self, orient="horizontal", command=self._xview)
        self.body.configure(
            yscrollcommand=self.vbar.set,
            xscrollcommand=self.hbar.set,
        )

        self.header.grid(row=0, column=0, sticky="ew")
        self.vbar.grid(row=1, column=1, sticky="ns")
        self.body.grid(row=1, column=0, sticky="nsew")
        self.hbar.grid(row=2, column=0, sticky="ew")
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self.header.bind("<Button-1>", self._header_clicked)
        self.body.bind("<Button-1>", self._body_clicked)
        self.body.bind("<MouseWheel>", self._mousewheel)
        self.header.bind("<MouseWheel>", self._mousewheel)
        self.body.bind("<Configure>", lambda _event: self._draw())
        self.header.bind("<Configure>", lambda _event: self._draw_header())
        self._draw_header()
        self._draw()

    def set_results(self, results: list[NodeResult]) -> None:
        self.results = results
        self.selected_name = None
        self._dirty = False
        self._draw()

    def update_result(self, result: NodeResult) -> None:
        for index, current in enumerate(self.results):
            if current.name == result.name:
                self.results[index] = result
                self._dirty = True
                return

    def refresh(self) -> None:
        if self._dirty:
            self._dirty = False
            self._draw()

    def sorted_results(self) -> list[NodeResult]:
        def key(result: NodeResult) -> tuple[float, float]:
            if self.sort_key in {"average", "maximum"}:
                value = getattr(result, f"{self.sort_key}_mb_s") or -1.0
            elif self.sort_key == "rtt":
                value = result.rtt_avg_ms if result.rtt_avg_ms is not None else 1e12
            elif self.sort_key == "rtt_std":
                value = (
                    result.rtt_stddev_ms
                    if result.rtt_stddev_ms is not None
                    else 1e12
                )
            elif self.sort_key == "http_latency":
                value = (
                    result.http_latency_ms
                    if result.http_latency_ms is not None
                    else 1e12
                )
            elif self.sort_key == "name":
                value = 0.0
            elif self.sort_key == "type":
                value = 0.0
            else:
                value = float(result.index)
            return float(value), float(result.index)

        successful = [result for result in self.results if result.status == "success"]
        if self.sort_key in {"name", "type"}:
            successful = sorted(
                successful,
                key=lambda result: getattr(result, self.sort_key),
                reverse=self.sort_desc,
            )
        else:
            successful = sorted(successful, key=key, reverse=self.sort_desc)
        remaining = sorted(
            (result for result in self.results if result.status != "success"),
            key=lambda result: result.index,
        )
        return successful + remaining

    def _xview(self, *args: Any) -> None:
        self.body.xview(*args)
        self.header.xview(*args)

    def _header_clicked(self, event: tk.Event[Any]) -> None:
        x = self.header.canvasx(event.x)
        start = 0
        for column in COLUMNS:
            if start <= x < start + column.width:
                if self.sort_key == column.key:
                    self.sort_desc = not self.sort_desc
                else:
                    self.sort_key = column.key
                    ascending_first = {
                        "index",
                        "name",
                        "type",
                        "rtt",
                        "rtt_std",
                        "http_latency",
                    }
                    self.sort_desc = column.key not in ascending_first
                self.on_sort(column.key)
                self._draw_header()
                self._draw()
                return
            start += column.width

    def _body_clicked(self, event: tk.Event[Any]) -> None:
        y = self.body.canvasy(event.y)
        index = int(y // self.row_height)
        ordered = self.sorted_results()
        if 0 <= index < len(ordered):
            self.selected_name = ordered[index].name
            self.on_select(ordered[index])
            self._draw()

    def _mousewheel(self, event: tk.Event[Any]) -> str:
        if event.state & 0x0001:
            self.body.xview_scroll(int(-event.delta / 120), "units")
            self.header.xview_scroll(int(-event.delta / 120), "units")
        else:
            self.body.yview_scroll(int(-event.delta / 120), "units")
        return "break"

    def _draw_header(self) -> None:
        self.header.delete("all")
        x = 0
        for column in COLUMNS:
            self.header.create_rectangle(
                x, 0, x + column.width, self.header_height, fill=HEADER_BG, outline=BORDER
            )
            marker = ""
            if self.sort_key == column.key:
                marker = " ▼" if self.sort_desc else " ▲"
            centered = column.kind == "chart"
            self.header.create_text(
                x + column.width / 2 if centered else x + 8,
                self.header_height / 2,
                text=column.title + marker,
                anchor="center" if centered else "w",
                fill=TEXT,
                font=("Microsoft YaHei UI", 9, "bold"),
            )
            x += column.width
        self.header.configure(scrollregion=(0, 0, self.total_width, self.header_height))

    def _draw(self) -> None:
        self.body.delete("all")
        ordered = self.sorted_results()
        height = max(
            self.body.winfo_height(),
            max(1, len(ordered)) * self.row_height,
        )
        self.body.configure(scrollregion=(0, 0, self.total_width, height))

        if not ordered:
            self.body.create_text(
                self.body.winfo_width() / 2,
                90,
                text="请先导入 Clash / Mihomo 配置",
                fill=MUTED,
                font=("Microsoft YaHei UI", 12),
            )
            self.after_idle(self._sync_scrollbars)
            return

        max_visible_speed = max(
            (
                max(result.second_samples)
                for result in ordered
                if result.second_samples
            ),
            default=1.0,
        )
        y = 0
        x0 = 0
        x1 = self.total_width
        for row_index, result in enumerate(ordered):
            fill = ROW_ALT if row_index % 2 else PANEL
            if self.selected_name == result.name:
                fill = "#e5f2fd"
            self.body.create_rectangle(x0, y, x1, y + self.row_height, fill=fill, outline=BORDER)
            x = 0
            for column in COLUMNS:
                self._draw_cell(result, column, x, y, max_visible_speed)
                x += column.width
            y += self.row_height
        self.after_idle(self._sync_scrollbars)

    def _sync_scrollbars(self) -> None:
        if not self.winfo_exists():
            return
        view_width = max(1, self.body.winfo_width())
        view_height = max(1, self.body.winfo_height())
        content_width = self.total_width
        content_height = len(self.results) * self.row_height

        need_horizontal = content_width > view_width + 1
        need_vertical = content_height > view_height + 1

        if need_horizontal:
            self.hbar.grid()
        else:
            self.body.xview_moveto(0)
            self.header.xview_moveto(0)
            self.hbar.grid_remove()

        if need_vertical:
            self.vbar.grid()
        else:
            self.body.yview_moveto(0)
            self.vbar.grid_remove()

    def _draw_cell(
        self,
        result: NodeResult,
        column: Column,
        x: int,
        y: int,
        max_speed: float,
    ) -> None:
        value, color = self._cell_value(result, column)
        if column.kind == "chart":
            self._draw_chart(x + 8, y + 5, column.width - 16, 20, result.second_samples, max_speed)
            return
        anchor = "w" if column.key in {"name"} else "center"
        text_x = x + 8 if anchor == "w" else x + column.width / 2
        if column.key == "name" and result.status in {"failed", "cancelled"}:
            color = RED
        self.body.create_text(
            text_x,
            y + self.row_height / 2,
            text=value,
            anchor=anchor,
            fill=color,
            font=("Microsoft YaHei UI", 9),
        )
        if column.key == "name" and result.status == "testing":
            self.body.create_oval(
                x + column.width - 15,
                y + 11,
                x + column.width - 8,
                y + 18,
                fill=ACCENT,
                outline="",
            )

    def _cell_value(self, result: NodeResult, column: Column) -> tuple[str, str]:
        if column.key == "index":
            return str(result.index), TEXT
        if column.key == "name":
            return _truncate(result.name, 34), TEXT
        if column.key == "type":
            return _truncate(result.type, 14), TEXT
        if column.key == "rtt":
            return _latency_text(result.rtt_avg_ms, result.status), _latency_color(
                result.rtt_avg_ms
            )
        if column.key == "rtt_std":
            return _number_text(result.rtt_stddev_ms, "ms"), _latency_color(
                result.rtt_stddev_ms
            )
        if column.key == "http_latency":
            if (
                result.http_latency_ms is None
                and result.status == "success"
                and result.average_mb_s is not None
            ):
                return "失败", RED
            return _number_text(result.http_latency_ms, "ms"), _latency_color(
                result.http_latency_ms
            )
        if column.key == "average":
            return _number_text(result.average_mb_s, "MB/s"), _speed_color(
                result.average_mb_s
            )
        if column.key == "maximum":
            return _number_text(result.maximum_mb_s, "MB/s"), _speed_color(
                result.maximum_mb_s
            )
        if column.key == "udp":
            return "未测试", MUTED
        return "", TEXT

    def _draw_chart(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        samples: list[float],
        maximum: float,
    ) -> None:
        if not samples:
            self.body.create_text(
                x + 8,
                y + height / 2,
                text="—",
                anchor="w",
                fill=MUTED,
                font=("Microsoft YaHei UI", 9),
            )
            return
        visible = _compact_speed_samples(samples)
        gap = 0.65 if len(visible) > 36 else 1.2 if len(visible) > 24 else 2.2
        bar_width = max(1.5, (width - gap * (len(visible) - 1)) / len(visible))
        baseline = y + height
        for index, sample in enumerate(visible):
            ratio = min(1.0, sample / max(maximum, 0.001))
            bar_height = 0 if sample <= 0 else max(1.5, ratio * height)
            left = x + index * (bar_width + gap)
            if bar_height == 0:
                continue
            top = baseline - bar_height
            right = left + bar_width
            radius = min(bar_width / 2, 3.0, bar_height / 2)
            points: list[float] = [left, baseline]
            steps = 5
            for step in range(steps + 1):
                angle = math.pi + (math.pi / 2) * step / steps
                points.extend(
                    [
                        left + radius + radius * math.cos(angle),
                        top + radius + radius * math.sin(angle),
                    ]
                )
            for step in range(steps + 1):
                angle = (3 * math.pi / 2) + (math.pi / 2) * step / steps
                points.extend(
                    [
                        right - radius + radius * math.cos(angle),
                        top + radius + radius * math.sin(angle),
                    ]
                )
            points.extend([right, baseline])
            self.body.create_polygon(
                points,
                fill="#67b7ef",
                outline="",
            )


class SettingsDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, current: TestSettings) -> None:
        super().__init__(parent)
        self.title("测速设置")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.transient(parent)
        self.result: TestSettings | None = None
        self._vars = {
            "ping_count": tk.StringVar(value=str(current.ping_count)),
            "timeout_seconds": tk.StringVar(value=str(current.timeout_seconds)),
            "speed_duration_seconds": tk.StringVar(
                value=str(current.speed_duration_seconds)
            ),
            "speed_cap_mb": tk.StringVar(value=str(current.speed_cap_mb)),
            "latency_url": tk.StringVar(value=current.latency_url),
            "speed_url": tk.StringVar(value=current.speed_url),
            "name_filter": tk.StringVar(value=current.name_filter),
            "parallel_nodes": tk.StringVar(value=str(current.parallel_nodes)),
        }

        panel = tk.Frame(self, bg=PANEL, padx=18, pady=16)
        panel.pack(fill="both", expand=True, padx=12, pady=12)
        fields = (
            ("Ping 次数", "ping_count"),
            ("单次超时（秒）", "timeout_seconds"),
            ("下载测速时长（秒）", "speed_duration_seconds"),
            ("单节点流量上限（MB）", "speed_cap_mb"),
            ("延迟测试地址", "latency_url"),
            ("下载测速地址", "speed_url"),
            ("节点名称过滤（正则）", "name_filter"),
            ("并行节点数（1-8）", "parallel_nodes"),
        )
        for row, (label, key) in enumerate(fields):
            tk.Label(
                panel,
                text=label,
                bg=PANEL,
                fg=TEXT,
                font=("Microsoft YaHei UI", 9),
            ).grid(row=row, column=0, sticky="w", pady=7)
            ttk.Entry(panel, textvariable=self._vars[key], width=58).grid(
                row=row, column=1, sticky="ew", padx=(12, 0), pady=7
            )
        panel.grid_columnconfigure(1, weight=1)
        tk.Label(
            panel,
            text="提示：默认 3 个节点并行、单连接测试。多路下载会共同占用本机总带宽。",
            bg=PANEL,
            fg=MUTED,
            font=("Microsoft YaHei UI", 8),
        ).grid(row=len(fields), column=0, columnspan=2, sticky="w", pady=(10, 4))
        buttons = tk.Frame(panel, bg=PANEL)
        buttons.grid(row=len(fields) + 1, column=0, columnspan=2, sticky="e", pady=(10, 0))
        RoundedButton(buttons, "取消", self.destroy).pack(side="right")
        RoundedButton(buttons, "保存", self._save, variant="accent").pack(
            side="right", padx=(0, 8)
        )

        self.bind("<Escape>", lambda _event: self.destroy())
        self.grab_set()
        self.wait_visibility()
        self.focus_set()

    def _save(self) -> None:
        try:
            settings = TestSettings(
                ping_count=int(self._vars["ping_count"].get().strip()),
                timeout_seconds=float(self._vars["timeout_seconds"].get().strip()),
                speed_duration_seconds=float(
                    self._vars["speed_duration_seconds"].get().strip()
                ),
                speed_cap_mb=int(self._vars["speed_cap_mb"].get().strip()),
                latency_url=self._vars["latency_url"].get().strip(),
                speed_url=self._vars["speed_url"].get().strip(),
                name_filter=self._vars["name_filter"].get().strip(),
                parallel_nodes=int(self._vars["parallel_nodes"].get().strip()),
            )
            settings.validate()
        except (ValueError, TypeError) as exc:
            messagebox.showerror("设置无效", str(exc), parent=self)
            return
        self.result = settings
        self.destroy()


class MainWindow:
    def __init__(
        self,
        root: tk.Tk,
        preference_store: PreferencesStore | None = None,
    ) -> None:
        self.root = root
        self.preferences = preference_store or PreferencesStore()
        self.root.title(f"{APP_NAME} v{__version__}")
        self.root.geometry("1280x800")
        self.root.minsize(1040, 620)
        self.root.overrideredirect(True)
        self._maximized = False
        self._normal_geometry = "1280x800"
        self._drag_origin: tuple[int, int, int, int] | None = None
        self._resize_origin: (
            tuple[str, int, int, int, int, int, int] | None
        ) = None
        self._title_controls: dict[str, tuple[int, int, int, int]] = {}
        self._hover_title_control: str | None = None
        self.theme_mode = self.preferences.preferences.theme_mode
        self.resolved_theme = resolve_theme(self.theme_mode)
        _activate_palette(palette_for(self.resolved_theme))
        self._pending_theme_mode: str | None = None
        self.background_path = self.preferences.preferences.background_path
        self._background_source: Image.Image | None = None
        self._background_photo: ImageTk.PhotoImage | None = None
        self._background_resize_job: str | None = None
        self._load_background_source()
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        icon_path = _app_icon_path()
        if icon_path is not None:
            try:
                self.root.iconbitmap(default=str(icon_path))
            except tk.TclError:
                pass
        self.events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.nodes: list[ProxyNode] = []
        self.results: list[NodeResult] = []
        self.settings = TestSettings()
        self.cancel_event = threading.Event()
        self.worker: threading.Thread | None = None
        self.loading = False
        self.closing = False
        self._destroyed = False
        self.run_started_at = 0.0
        self.current_node = ""
        self.last_summary = RunSummary()
        self.source_text = "未导入配置"
        self.active_nodes: set[str] = set()
        self.window_material = self.preferences.preferences.window_material
        self._setup_style()
        self._build_ui()
        self._register_drop_target()
        self._bind_custom_chrome()
        self.root.after(80, self._ensure_taskbar_window)
        self.root.after(150, self._apply_saved_material)
        self.root.after(250, self._render_background)
        self.root.after(250, self._auto_load_last_yaml)
        self.root.after(1500, self._poll_system_theme)
        self.root.after(100, self._process_events)

    def _setup_style(self) -> None:
        style = ttk.Style()
        preferred_theme = "vista" if os.name == "nt" else "clam"
        try:
            style.theme_use(preferred_theme)
        except tk.TclError:
            try:
                style.theme_use("clam")
            except tk.TclError:
                pass
        style.configure(".", font=("Microsoft YaHei UI", 9))
        style.configure("TButton", padding=(11, 6))
        style.configure(
            "TEntry",
            padding=(9, 7),
            fieldbackground=PANEL,
            foreground=TEXT,
            insertcolor=TEXT,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
        )
        style.configure(
            "Accent.TButton",
            background=ACCENT,
            foreground="#ffffff",
            bordercolor=ACCENT,
        )
        style.map(
            "Accent.TButton",
            background=[("active", ACCENT_DARK), ("disabled", "#a7bfd4")],
            foreground=[("disabled", "#edf4fa")],
        )
        style.configure(
            "Horizontal.TProgressbar",
            background=ACCENT,
            troughcolor="#e3ebf2",
            bordercolor="#e3ebf2",
            thickness=6,
        )
        if style.theme_use() != "vista":
            style.configure(
                "TScrollbar",
                background="#d6dbe4",
                troughcolor=PANEL,
                borderwidth=0,
                arrowsize=12,
            )

    def _build_ui(self) -> None:
        self.ui_root = tk.Canvas(
            self.root,
            bg=BG,
            highlightthickness=0,
            borderwidth=0,
        )
        self.ui_root.pack(fill="both", expand=True)
        self.backdrop_canvas = self.ui_root
        self.ui_root.bind("<Configure>", self._on_backdrop_configure)

        self.header_card = RoundedCard(
            self.ui_root,
            fill=PANEL,
            border=BORDER,
            radius=14,
            padding=10,
            fit_height=True,
        )
        title_row = tk.Frame(self.header_card.content, bg=PANEL)
        title_row.pack(fill="x", padx=10, pady=(2, 10))
        logo = tk.Canvas(
            title_row,
            width=38,
            height=38,
            bg=PANEL,
            highlightthickness=0,
        )
        logo.pack(side="left", padx=(0, 10))
        _rounded_rect(
            logo, 1, 1, 37, 37, radius=11, fill=ACCENT, outline=ACCENT_DARK
        )
        logo.create_text(
            19,
            19,
            text="N",
            fill="#ffffff",
            font=("Segoe UI Variable Display", 16, "bold"),
        )
        title_stack = tk.Frame(title_row, bg=PANEL)
        title_stack.pack(side="left")
        title_line = tk.Frame(title_stack, bg=PANEL)
        title_line.pack(anchor="w")
        tk.Label(
            title_line,
            text="NodeScope",
            bg=PANEL,
            fg=TEXT,
            font=("Segoe UI Variable Display", 20, "bold"),
        ).pack(side="left")
        tk.Label(
            title_line,
            text="  节点测速台",
            bg=PANEL,
            fg=MUTED,
            font=("Microsoft YaHei UI", 13),
        ).pack(side="left", pady=(3, 0))
        tk.Label(
            title_line,
            text=f"  v{__version__}",
            bg=PANEL,
            fg=MUTED,
            font=("Microsoft YaHei UI", 9, "bold"),
        ).pack(side="left", pady=(6, 0))
        tk.Label(
            title_stack,
            text="Clash / Mihomo Node Benchmark",
            bg=PANEL,
            fg=MUTED,
            font=("Segoe UI Variable Display", 8),
        ).pack(anchor="w", pady=(1, 0))

        self.material_var = tk.StringVar(value=self.window_material)
        self.material_menu = tk.Menu(
            self.root,
            tearoff=False,
            background=CURRENT_PALETTE.menu_bg,
            foreground=TEXT,
            activebackground=CURRENT_PALETTE.menu_active,
            activeforeground=TEXT,
            borderwidth=0,
            relief="flat",
            font=("Segoe UI Variable Display", 10),
        )
        for material in MATERIALS:
            self.material_menu.add_radiobutton(
                label=material,
                variable=self.material_var,
                value=material,
                command=lambda selected=material: self._choose_material(selected),
            )
        self.material_button = RoundedButton(
            title_row,
            f"{self.window_material}  ▾",
            self._show_material_menu,
            variant="secondary",
            height=32,
            padx=12,
        )
        self.material_button.pack(side="right", padx=(12, 0), pady=(8, 0))
        tk.Label(
            title_row,
            text="多节点并行 · 单连接 · 多维度测速",
            bg=PANEL,
            fg=MUTED,
            font=("Microsoft YaHei UI", 9),
        ).pack(side="right", pady=(8, 0))

        self.theme_var = tk.StringVar(value=self.theme_mode)
        self.theme_menu = tk.Menu(
            self.root,
            tearoff=False,
            background=CURRENT_PALETTE.menu_bg,
            foreground=TEXT,
            activebackground=CURRENT_PALETTE.menu_active,
            activeforeground=TEXT,
            borderwidth=0,
            relief="flat",
            font=("Segoe UI Variable Display", 10),
        )
        for mode in THEME_MODES:
            self.theme_menu.add_radiobutton(
                label=THEME_LABELS[mode],
                variable=self.theme_var,
                value=mode,
                command=lambda selected=mode: self._change_theme_mode(selected),
            )

        self.background_menu = tk.Menu(
            self.root,
            tearoff=False,
            background=CURRENT_PALETTE.menu_bg,
            foreground=TEXT,
            activebackground=CURRENT_PALETTE.menu_active,
            activeforeground=TEXT,
            borderwidth=0,
            relief="flat",
            font=("Segoe UI Variable Display", 10),
        )
        self.background_menu.add_command(
            label="选择背景图片…", command=self._choose_background
        )
        self.background_menu.add_command(
            label="恢复默认背景", command=self._reset_background
        )

        toolbar = tk.Frame(self.header_card.content, bg=PANEL)
        toolbar.pack(fill="x", padx=10, pady=(0, 2))
        left_tools = tk.Frame(toolbar, bg=PANEL)
        left_tools.pack(side="left")
        right_tools = tk.Frame(toolbar, bg=PANEL)
        right_tools.pack(side="right")

        self.import_file_button = RoundedButton(
            left_tools, "导入 YAML", self._choose_file
        )
        self.import_file_button.pack(side="left")
        self.import_url_button = RoundedButton(
            left_tools, "导入订阅", self._choose_url
        )
        self.import_url_button.pack(side="left", padx=(8, 0))
        self.settings_button = RoundedButton(
            left_tools, "设置", self._open_settings
        )
        self.settings_button.pack(side="left", padx=(8, 0))
        divider = tk.Frame(left_tools, bg=BORDER, width=1, height=22)
        divider.pack(side="left", padx=14, pady=6)
        self.start_button = RoundedButton(
            left_tools,
            "开始测速",
            self._start_test,
            variant="accent",
            padx=20,
        )
        self.start_button.configure(state="disabled")
        self.start_button.pack(side="left")
        self.cancel_button = RoundedButton(
            left_tools, "停止", self._cancel_test, variant="danger"
        )
        self.cancel_button.configure(state="disabled")
        self.cancel_button.pack(side="left", padx=(8, 0))
        self.export_csv_button = RoundedButton(
            right_tools, "导出 CSV", lambda: self._export("csv"), variant="subtle"
        )
        self.export_csv_button.configure(state="disabled")
        self.export_csv_button.pack(side="right")
        self.export_json_button = RoundedButton(
            right_tools, "导出 JSON", lambda: self._export("json"), variant="subtle"
        )
        self.export_json_button.configure(state="disabled")
        self.export_json_button.pack(side="right", padx=(0, 8))
        RoundedButton(
            right_tools, "使用说明", self._show_help, variant="subtle"
        ).pack(side="right", padx=(0, 8))
        self.background_button = RoundedButton(
            right_tools,
            "背景 ▾",
            self._show_background_menu,
            variant="subtle",
        )
        self.background_button.pack(side="right", padx=(0, 4))
        self.theme_button = RoundedButton(
            right_tools,
            f"主题：{THEME_LABELS[self.theme_mode]} ▾",
            self._show_theme_menu,
            variant="subtle",
        )
        self.theme_button.pack(side="right", padx=(0, 4))

        summary_card = RoundedCard(
            self.ui_root,
            fill=PANEL,
            border=BORDER,
            radius=10,
            padding=7,
            fit_height=True,
        )
        summary_card.pack(fill="x", pady=(0, 10))
        summary = summary_card.content
        summary.grid_columnconfigure(1, weight=1)
        self.source_label = tk.Label(
            summary,
            text=self.source_text,
            bg=PANEL,
            fg=TEXT,
            anchor="w",
            font=("Microsoft YaHei UI", 9),
        )
        self.source_label.grid(row=0, column=0, columnspan=4, sticky="ew", padx=14, pady=(10, 4))
        self.progress = RoundedProgressBar(summary, height=14)
        self.progress.grid(row=1, column=0, columnspan=4, sticky="ew", padx=14, pady=(0, 9))
        self.progress_label = tk.Label(
            summary,
            text="0 / 0",
            bg=PANEL,
            fg=MUTED,
            font=("Microsoft YaHei UI", 8),
        )
        self.progress_label.grid(row=2, column=0, sticky="w", padx=14, pady=(0, 10))
        self.current_label = tk.Label(
            summary,
            text="等待导入节点",
            bg=PANEL,
            fg=MUTED,
            anchor="w",
            font=("Microsoft YaHei UI", 8),
        )
        self.current_label.grid(row=2, column=1, sticky="ew", padx=8, pady=(0, 10))
        self.traffic_label = tk.Label(
            summary,
            text="流量 0 B",
            bg=PANEL,
            fg=MUTED,
            font=("Microsoft YaHei UI", 8),
        )
        self.traffic_label.grid(row=2, column=2, sticky="e", padx=8, pady=(0, 10))
        self.elapsed_label = tk.Label(
            summary,
            text="耗时 00:00",
            bg=PANEL,
            fg=MUTED,
            font=("Microsoft YaHei UI", 8),
        )
        self.elapsed_label.grid(row=2, column=3, sticky="e", padx=(8, 14), pady=(0, 10))

        table_card = RoundedCard(
            self.ui_root,
            fill=PANEL,
            border=BORDER,
            radius=10,
            padding=6,
        )
        table_card.pack(fill="both", expand=True)
        self.table = ResultTable(
            table_card.content, self._sort_changed, self._row_selected
        )
        self.table.pack(fill="both", expand=True)

        footer_card = RoundedCard(
            self.ui_root,
            fill=PANEL,
            border=BORDER,
            radius=10,
            padding=4,
            fit_height=True,
        )
        footer = footer_card.content
        self.status_label = tk.Label(
            footer,
            text="就绪。测速前建议暂时关闭 TUN/系统代理。",
            bg=PANEL,
            fg=MUTED,
            anchor="w",
            font=("Microsoft YaHei UI", 8),
        )
        self.status_label.pack(side="left", fill="x", expand=True)
        tk.Label(
            footer,
            text=f"Mihomo v1.19.35  ·  UDP 类型：未测试",
            bg=PANEL,
            fg=MUTED,
            font=("Microsoft YaHei UI", 8),
        ).pack(side="right")

        self._header_window = self.ui_root.create_window(
            0, 0, anchor="nw", window=self.header_card, tags=("card", "header")
        )
        self._summary_card = summary_card
        self._summary_window = self.ui_root.create_window(
            0, 0, anchor="nw", window=summary_card, tags=("card", "summary")
        )
        self._table_card = table_card
        self._table_window = self.ui_root.create_window(
            0, 0, anchor="nw", window=table_card, tags=("card", "table")
        )
        self._footer_card = footer_card
        self._footer_window = self.ui_root.create_window(
            0, 0, anchor="nw", window=footer_card, tags=("card", "footer")
        )
        self.root.after_idle(self._layout_floating_cards)

    def _register_drop_target(self) -> None:
        if not hasattr(self.root, "drop_target_register"):
            return
        self.root.drop_target_register(DND_FILES)
        self.root.dnd_bind("<<DropEnter>>", self._drop_enter)
        self.root.dnd_bind("<<DropLeave>>", self._drop_leave)
        self.root.dnd_bind("<<Drop>>", self._drop_files)

    def _bind_custom_chrome(self) -> None:
        self.root.bind("<Motion>", self._on_chrome_motion, add="+")
        self.root.bind("<ButtonPress-1>", self._on_chrome_press, add="+")
        self.root.bind("<B1-Motion>", self._on_chrome_drag, add="+")
        self.root.bind("<ButtonRelease-1>", self._on_chrome_release, add="+")
        self.root.bind("<Double-Button-1>", self._on_chrome_double, add="+")

    def _relative_pointer(self, event: tk.Event[Any]) -> tuple[int, int]:
        return (
            int(event.x_root - self.root.winfo_rootx()),
            int(event.y_root - self.root.winfo_rooty()),
        )

    def _title_control_at(self, x: int, y: int) -> str | None:
        for name, (left, top, right, bottom) in self._title_controls.items():
            if left <= x <= right and top <= y <= bottom:
                return name
        return None

    def _resize_edges_at(self, x: int, y: int) -> str:
        if self._maximized:
            return ""
        width = self.root.winfo_width()
        height = self.root.winfo_height()
        edges = ""
        if x <= RESIZE_MARGIN:
            edges += "w"
        elif x >= width - RESIZE_MARGIN:
            edges += "e"
        if y <= RESIZE_MARGIN:
            edges += "n"
        elif y >= height - RESIZE_MARGIN:
            edges += "s"
        return edges

    def _on_chrome_motion(self, event: tk.Event[Any]) -> None:
        if self._drag_origin is not None or self._resize_origin is not None:
            return
        x, y = self._relative_pointer(event)
        hover = self._title_control_at(x, y) if y < TITLEBAR_HEIGHT else None
        if hover != self._hover_title_control:
            self._hover_title_control = hover
            self._draw_custom_titlebar()
        edges = self._resize_edges_at(x, y)
        cursor = {
            "n": "size_ns",
            "s": "size_ns",
            "e": "size_we",
            "w": "size_we",
            "ne": "size_ne_sw",
            "sw": "size_ne_sw",
            "nw": "size_nw_se",
            "se": "size_nw_se",
        }.get(edges, "arrow")
        self.root.configure(cursor=cursor)

    def _on_chrome_press(self, event: tk.Event[Any]) -> None:
        if event.num != 1:
            return
        x, y = self._relative_pointer(event)
        edges = self._resize_edges_at(x, y)
        if edges:
            self._resize_origin = (
                edges,
                event.x_root,
                event.y_root,
                self.root.winfo_x(),
                self.root.winfo_y(),
                self.root.winfo_width(),
                self.root.winfo_height(),
            )
            return
        if y >= TITLEBAR_HEIGHT:
            return
        control = self._title_control_at(x, y)
        if control == "minimize":
            self._minimize_window()
            return
        if control == "maximize":
            self._toggle_maximize()
            return
        if control == "close":
            self._on_close()
            return
        self._drag_origin = (
            event.x_root,
            event.y_root,
            self.root.winfo_x(),
            self.root.winfo_y(),
        )

    def _on_chrome_drag(self, event: tk.Event[Any]) -> None:
        if self._drag_origin is not None:
            start_x, start_y, window_x, window_y = self._drag_origin
            x = window_x + event.x_root - start_x
            y = window_y + event.y_root - start_y
            self.root.geometry(f"+{x}+{y}")
            return
        if self._resize_origin is None:
            return
        (
            edges,
            start_x,
            start_y,
            window_x,
            window_y,
            start_width,
            start_height,
        ) = self._resize_origin
        dx = event.x_root - start_x
        dy = event.y_root - start_y
        x, y, width, height = window_x, window_y, start_width, start_height
        if "e" in edges:
            width = max(1040, start_width + dx)
        if "s" in edges:
            height = max(620, start_height + dy)
        if "w" in edges:
            width = max(1040, start_width - dx)
            x = window_x + start_width - width
        if "n" in edges:
            height = max(620, start_height - dy)
            y = window_y + start_height - height
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    def _on_chrome_release(self, _event: tk.Event[Any]) -> None:
        self._drag_origin = None
        self._resize_origin = None

    def _on_chrome_double(self, event: tk.Event[Any]) -> None:
        x, y = self._relative_pointer(event)
        if y < TITLEBAR_HEIGHT and self._title_control_at(x, y) is None:
            self._drag_origin = None
            self._toggle_maximize()

    def _toggle_maximize(self) -> None:
        if self._maximized:
            self.root.geometry(self._normal_geometry)
            self._maximized = False
            return
        self._normal_geometry = self.root.geometry()
        if os.name == "nt":
            class Rect(ctypes.Structure):
                _fields_ = [
                    ("left", ctypes.c_long),
                    ("top", ctypes.c_long),
                    ("right", ctypes.c_long),
                    ("bottom", ctypes.c_long),
                ]

            rect = Rect()
            if ctypes.windll.user32.SystemParametersInfoW(
                0x0030, 0, ctypes.byref(rect), 0
            ):
                width = rect.right - rect.left
                height = rect.bottom - rect.top
                self.root.geometry(
                    f"{width}x{height}+{rect.left}+{rect.top}"
                )
                self._maximized = True
                return
        self.root.geometry(f"{self.root.winfo_screenwidth()}x{self.root.winfo_screenheight()}+0+0")
        self._maximized = True

    def _window_hwnd(self) -> int:
        if os.name != "nt":
            return int(self.root.winfo_id())
        hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
        ancestor = ctypes.windll.user32.GetAncestor(hwnd, 2)
        return int(ancestor or hwnd or self.root.winfo_id())

    def _minimize_window(self) -> None:
        if os.name == "nt":
            ctypes.windll.user32.ShowWindow(self._window_hwnd(), 6)
        else:
            self.root.iconify()

    def _ensure_taskbar_window(self) -> None:
        if os.name != "nt" or self._destroyed:
            return
        hwnd = self._window_hwnd()
        user32 = ctypes.windll.user32
        get_style = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
        set_style = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
        ex_style = get_style(hwnd, -20)
        ex_style = (ex_style | 0x00040000) & ~0x00000080
        set_style(hwnd, -20, ex_style)
        user32.SetWindowPos(
            hwnd,
            0,
            0,
            0,
            0,
            0,
            0x0002 | 0x0001 | 0x0004 | 0x0020,
        )

    def _draw_custom_titlebar(self) -> None:
        if not hasattr(self, "ui_root") or not self.ui_root.winfo_exists():
            return
        canvas = self.ui_root
        canvas.delete("chrome")
        width = max(1, canvas.winfo_width())
        logo_x = 18
        _rounded_rect(
            canvas,
            logo_x,
            9,
            logo_x + 24,
            33,
            radius=7,
            fill=ACCENT,
            outline=ACCENT_DARK,
            tags="chrome",
        )
        canvas.create_text(
            logo_x + 12,
            21,
            text="N",
            fill="#ffffff",
            font=("Segoe UI Variable Display", 10, "bold"),
            tags="chrome",
        )
        canvas.create_text(
            logo_x + 34,
            21,
            text="NodeScope 节点测速台",
            anchor="w",
            fill=TEXT,
            font=("Microsoft YaHei UI", 9, "bold"),
            tags="chrome",
        )
        canvas.create_text(
            width - 128,
            21,
            text=f"v{__version__}",
            anchor="e",
            fill=MUTED,
            font=("Segoe UI Variable Display", 8),
            tags="chrome",
        )
        self._title_controls = {}
        right = width - 12
        for name, glyph in (
            ("close", "×"),
            ("maximize", "□" if not self._maximized else "❐"),
            ("minimize", "—"),
        ):
            left = right - 34
            top, bottom = 7, 35
            self._title_controls[name] = (left, top, right, bottom)
            hovered = self._hover_title_control == name
            fill = (
                "#d95353"
                if name == "close" and hovered
                else CURRENT_PALETTE.secondary_hover
                if hovered
                else ""
            )
            _rounded_rect(
                canvas,
                left,
                top,
                right,
                bottom,
                radius=8,
                fill=fill,
                outline="",
                tags="chrome",
            )
            canvas.create_text(
                (left + right) / 2,
                21,
                text=glyph,
                fill="#ffffff"
                if name == "close" and hovered
                else TEXT,
                font=("Segoe UI Variable Display", 11),
                tags="chrome",
            )
            right = left - 5
        try:
            canvas.tag_raise("chrome", "wallpaper")
        except tk.TclError:
            canvas.tag_raise("chrome")

    def _on_backdrop_configure(self, _event: tk.Event[Any] | None = None) -> None:
        self._layout_floating_cards()
        self._draw_custom_titlebar()
        if self._background_resize_job is not None:
            try:
                self.root.after_cancel(self._background_resize_job)
            except tk.TclError:
                pass
        self._background_resize_job = self.root.after(70, self._render_background)

    def _layout_floating_cards(self) -> None:
        if not hasattr(self, "ui_root") or not self.ui_root.winfo_exists():
            return
        width = max(900, self.ui_root.winfo_width())
        height = max(560, self.ui_root.winfo_height())
        margin = 20
        gap = 10
        card_width = width - margin * 2
        header_height = max(124, self.header_card.winfo_reqheight())
        summary_height = max(92, self._summary_card.winfo_reqheight())
        footer_height = max(28, self._footer_card.winfo_reqheight())

        top = TITLEBAR_HEIGHT + 10
        header_box = (margin, top, card_width, header_height)
        summary_box = (margin, top + header_height + gap, card_width, summary_height)
        footer_y = height - margin - footer_height
        table_y = summary_box[1] + summary_height + gap
        table_height = max(130, footer_y - table_y - gap)
        table_box = (margin, table_y, card_width, table_height)
        footer_box = (margin, footer_y, card_width, footer_height)

        for window, (x, y, w, h) in (
            (self._header_window, header_box),
            (self._summary_window, summary_box),
            (self._table_window, table_box),
            (self._footer_window, footer_box),
        ):
            self.ui_root.coords(window, x, y)
            self.ui_root.itemconfigure(window, width=w, height=h)

        self.ui_root.delete("shadow")
        for x, y, w, h in (
            header_box,
            summary_box,
            table_box,
            footer_box,
        ):
            _rounded_rect(
                self.ui_root,
                x + 2,
                y + 3,
                x + w + 2,
                y + h + 3,
                radius=12 if h < 60 else 14,
                fill=CURRENT_PALETTE.shadow,
                outline="",
                stipple="gray25",
                tags="shadow",
            )
        try:
            self.ui_root.tag_lower("shadow", "card")
        except tk.TclError:
            pass

    def _load_background_source(self) -> None:
        candidates: list[Path] = []
        if self.background_path:
            candidates.append(Path(self.background_path))
        default_path = _default_background_path()
        if default_path is not None:
            candidates.append(default_path)
        for path in candidates:
            try:
                with Image.open(path) as image:
                    self._background_source = image.convert("RGB").copy()
                return
            except (OSError, ValueError):
                continue
        self._background_source = None

    def _render_background(self) -> None:
        self._background_resize_job = None
        if not hasattr(self, "ui_root") or not self.ui_root.winfo_exists():
            return
        width = max(1, self.ui_root.winfo_width())
        height = max(1, self.ui_root.winfo_height())
        self.ui_root.delete("wallpaper")
        if self._background_source is None:
            self.ui_root.configure(bg=BG)
            self.ui_root.tag_lower("wallpaper")
            self._draw_custom_titlebar()
            return
        fitted = ImageOps.fit(
            self._background_source,
            (width, height),
            method=Image.Resampling.LANCZOS,
        ).filter(ImageFilter.GaussianBlur(1.15))
        overlay = Image.new(
            "RGBA",
            fitted.size,
            CURRENT_PALETTE.image_overlay,
        )
        draw = ImageDraw.Draw(overlay)
        gradient_color = (
            (10, 10, 14)
            if self.resolved_theme == "Dark"
            else (255, 252, 248)
        )
        for row in range(TITLEBAR_HEIGHT):
            alpha = int(135 * (1 - row / max(1, TITLEBAR_HEIGHT - 1)))
            draw.line(
                [(0, row), (width, row)],
                fill=(*gradient_color, alpha),
            )
        composed = Image.alpha_composite(fitted.convert("RGBA"), overlay).convert("RGB")
        self._background_photo = ImageTk.PhotoImage(composed)
        self.ui_root.create_image(
            0,
            0,
            anchor="nw",
            image=self._background_photo,
            tags="wallpaper",
        )
        self.ui_root.tag_lower("wallpaper")
        self._draw_custom_titlebar()
        try:
            self.ui_root.tag_lower("shadow", "card")
        except tk.TclError:
            pass

    def _choose_background(self) -> None:
        path = filedialog.askopenfilename(
            title="选择背景图片",
            filetypes=[
                ("图片", "*.jpg *.jpeg *.png *.webp *.bmp"),
                ("所有文件", "*.*"),
            ],
        )
        if not path:
            return
        try:
            with Image.open(path) as image:
                loaded = image.convert("RGB").copy()
        except (OSError, ValueError) as exc:
            messagebox.showerror("无法加载图片", str(exc), parent=self.root)
            return
        self.background_path = str(Path(path).resolve())
        self._background_source = loaded
        self.preferences.set_background(self.background_path)
        self._render_background()
        self.status_label.configure(text=f"背景图片已更换：{Path(path).name}")

    def _reset_background(self) -> None:
        self.background_path = ""
        self.preferences.set_background("")
        self._load_background_source()
        self._render_background()
        self.status_label.configure(text="已恢复默认背景图片。")

    def _show_background_menu(self) -> None:
        x = self.background_button.winfo_rootx()
        y = self.background_button.winfo_rooty() + self.background_button.winfo_height()
        try:
            self.background_menu.tk_popup(x, y)
        finally:
            self.background_menu.grab_release()

    def _show_theme_menu(self) -> None:
        x = self.theme_button.winfo_rootx()
        y = self.theme_button.winfo_rooty() + self.theme_button.winfo_height()
        try:
            self.theme_menu.tk_popup(x, y)
        finally:
            self.theme_menu.grab_release()

    def _change_theme_mode(self, mode: str) -> None:
        if mode not in THEME_MODES:
            return
        self.theme_mode = mode
        self.theme_var.set(mode)
        self.theme_button.configure(text=f"主题：{THEME_LABELS[mode]} ▾")
        self.preferences.set_theme_mode(mode)
        if self._busy():
            self._pending_theme_mode = mode
            self.status_label.configure(text="主题将在当前测速结束后切换。")
            return
        self._apply_theme_mode()

    def _poll_system_theme(self) -> None:
        if self._destroyed:
            return
        if self.theme_mode == "System":
            resolved = resolve_theme("System")
            if resolved != self.resolved_theme:
                if self._busy():
                    self._pending_theme_mode = "System"
                else:
                    self._apply_theme_mode()
        self.root.after(2000, self._poll_system_theme)

    def _apply_theme_mode(self) -> None:
        resolved = resolve_theme(self.theme_mode)
        if resolved == self.resolved_theme:
            return
        self.resolved_theme = resolved
        _activate_palette(palette_for(resolved))
        self._rebuild_ui_for_theme()

    def _rebuild_ui_for_theme(self) -> None:
        old_status = (
            self.status_label.cget("text") if hasattr(self, "status_label") else ""
        )
        old_current = (
            self.current_label.cget("text") if hasattr(self, "current_label") else ""
        )
        for menu_name in ("material_menu", "theme_menu", "background_menu"):
            menu = getattr(self, menu_name, None)
            if menu is not None:
                try:
                    menu.destroy()
                except tk.TclError:
                    pass
        if hasattr(self, "ui_root"):
            try:
                self.ui_root.destroy()
            except tk.TclError:
                pass
        self.root.configure(bg=BG)
        self._setup_style()
        self._build_ui()
        self._register_drop_target()
        self.table.set_results(self.results)
        self.source_label.configure(text=self.source_text)
        self._update_summary(self.last_summary)
        self.status_label.configure(text=old_status)
        if old_current:
            self.current_label.configure(text=old_current)
        self._render_background()
        apply_material(
            self.root,
            self.window_material,
            dark=self.resolved_theme == "Dark",
        )
        if self.worker and self.worker.is_alive():
            self._set_running_controls(True)
        elif self.loading:
            self._set_busy_controls(True)
        else:
            self._set_busy_controls(False)

    def _apply_saved_material(self) -> None:
        apply_material(
            self.root,
            self.window_material,
            dark=self.resolved_theme == "Dark",
        )

    def _choose_material(self, material: str) -> None:
        if material not in MATERIALS:
            return
        self.window_material = material
        self.material_var.set(material)
        self.material_button.configure(text=f"{material}  ▾")
        self.preferences.set_window_material(material)
        apply_material(self.root, material, dark=self.resolved_theme == "Dark")
        self.status_label.configure(text=f"窗口材质已切换为 {material}。")

    def _show_material_menu(self) -> None:
        x = self.material_button.winfo_rootx()
        y = self.material_button.winfo_rooty() + self.material_button.winfo_height()
        try:
            self.material_menu.tk_popup(x, y)
        finally:
            self.material_menu.grab_release()

    def _drop_enter(self, event: tk.Event[Any]) -> str:
        if not self._busy():
            self.source_label.configure(
                text="松开鼠标以加载 YAML 配置", fg=ACCENT
            )
            self.status_label.configure(text="拖入 Clash / Mihomo YAML 文件即可加载")
        event.action = "copy"
        return "copy"

    def _drop_leave(self, _event: tk.Event[Any]) -> str:
        self.source_label.configure(text=self.source_text, fg=TEXT)
        return "break"

    def _drop_files(self, event: tk.Event[Any]) -> str:
        self.source_label.configure(text=self.source_text, fg=TEXT)
        if self._busy():
            self.status_label.configure(text="当前正在加载或测速，暂时不能切换配置。")
            return "break"
        try:
            paths = list(self.root.tk.splitlist(event.data))
        except (tk.TclError, TypeError):
            paths = [str(event.data)]
        supported = [
            Path(path)
            for path in paths
            if Path(path).suffix.lower() in {".yaml", ".yml"}
        ]
        if not supported:
            messagebox.showwarning(
                "不支持的文件",
                "请拖入 .yaml 或 .yml 格式的 Clash/Mihomo 配置文件。",
                parent=self.root,
            )
            return "break"
        selected = supported[0]
        if not selected.is_file():
            messagebox.showerror("文件不存在", str(selected), parent=self.root)
            return "break"
        if len(supported) > 1:
            self.status_label.configure(
                text=f"一次只加载一个配置，已选择 {selected.name}。"
            )
        self._begin_load(str(selected))
        return "break"

    def _choose_file(self) -> None:
        if self._busy():
            return
        path = filedialog.askopenfilename(
            title="选择 Clash/Mihomo YAML",
            filetypes=[
                ("Clash/Mihomo YAML", "*.yaml *.yml"),
                ("所有文件", "*.*"),
            ],
        )
        if path:
            self._begin_load(path)

    def _choose_url(self) -> None:
        if self._busy():
            return
        url = simpledialog.askstring(
            "导入 Clash 订阅",
            "粘贴 Clash/Mihomo 订阅链接：\n链接只用于本次导入，不会保存。",
            parent=self.root,
            show="*",
        )
        if url:
            self._begin_load(url.strip())

    def _begin_load(self, source: str) -> None:
        self.loading = True
        self._set_busy_controls(True)
        self.status_label.configure(text="正在读取并验证配置…")
        self.source_label.configure(text="正在加载…")

        def worker() -> None:
            try:
                loaded = load_config(source)
                self.events.put(("load_success", loaded))
            except Exception as exc:
                self.events.put(("load_error", str(exc)))

        threading.Thread(target=worker, daemon=True, name="config-loader").start()

    def _apply_loaded(self, loaded: LoadedConfig) -> None:
        self.loading = False
        self.nodes = loaded.nodes
        self.active_nodes.clear()
        if loaded.source_path:
            self.preferences.set_last_yaml(loaded.source_path)
        self.source_text = f"{loaded.source_label}  ·  {len(self.nodes)} 个节点"
        self.results = [
            NodeResult(index=index, name=node.name, type=node.type)
            for index, node in enumerate(loaded.nodes, start=1)
        ]
        self.table.set_results(self.results)
        self.last_summary = RunSummary(total_nodes=len(self.results))
        self.current_label.configure(text="等待开始测速")
        self.source_label.configure(text=self.source_text, fg=TEXT)
        warning = f"  提示：{'; '.join(loaded.warnings[:2])}" if loaded.warnings else ""
        self.status_label.configure(text=f"配置导入成功。{warning}".strip())
        self.progress.configure(maximum=max(1, len(self.nodes)), value=0)
        self.progress_label.configure(text=f"0 / {len(self.nodes)}")
        self.start_button.configure(state="normal")
        self.export_csv_button.configure(state="disabled")
        self.export_json_button.configure(state="disabled")
        self._set_busy_controls(False)

    def _auto_load_last_yaml(self) -> None:
        if self._busy() or self.nodes:
            return
        saved = self.preferences.preferences.last_yaml_path.strip()
        if not saved:
            return
        path = Path(saved)
        if not path.is_file() or path.suffix.lower() not in {".yaml", ".yml"}:
            self.status_label.configure(
                text=f"未自动加载：上次配置不存在或格式不支持（{path.name}）。"
            )
            return
        self.status_label.configure(text=f"正在自动加载上次配置：{path.name}")
        self._begin_load(str(path))

    def _open_settings(self) -> None:
        if self._busy():
            return
        dialog = SettingsDialog(self.root, self.settings)
        self.root.wait_window(dialog)
        if dialog.result is not None:
            self.settings = dialog.result
            self.status_label.configure(text="测速设置已更新。")

    def _start_test(self) -> None:
        if not self.nodes or self._busy():
            return
        try:
            self.settings.validate()
        except ValueError as exc:
            messagebox.showerror("设置无效", str(exc), parent=self.root)
            return

        selected_settings = copy.deepcopy(self.settings)
        self.results = [
            NodeResult(index=index, name=node.name, type=node.type)
            for index, node in enumerate(self.nodes, start=1)
        ]
        self.table.set_results(self.results)
        self.cancel_event = threading.Event()
        self.run_started_at = time.monotonic()
        self.current_node = ""
        self.active_nodes.clear()
        import re

        pattern = (
            re.compile(selected_settings.name_filter, re.I)
            if selected_settings.name_filter
            else None
        )
        eligible_count = sum(
            1
            for node in self.nodes
            if pattern is None or pattern.search(node.name)
        )
        if eligible_count == 0:
            messagebox.showinfo("没有匹配节点", "当前名称过滤条件没有匹配任何节点。", parent=self.root)
            return
        self.progress.configure(maximum=eligible_count, value=0)
        self.progress_label.configure(text=f"0 / {eligible_count}")
        self.traffic_label.configure(text="流量 0 B")
        self.elapsed_label.configure(text="耗时 00:00")
        self.status_label.configure(text="正在启动内置 Mihomo…")
        self._set_running_controls(True)

        def worker() -> None:
            runners: list[MihomoRunner] = []
            try:
                runner_count = min(selected_settings.parallel_nodes, eligible_count)
                for _index in range(runner_count):
                    runner = MihomoRunner(copy.deepcopy(self.nodes))
                    runner.start()
                    runners.append(runner)
                self.events.put(("core_ready", len(runners)))

                def callback(event: str, result: NodeResult, summary: RunSummary) -> None:
                    self.events.put((event, (result, summary)))

                engine = BenchmarkEngine(
                    runners,
                    selected_settings,
                    self.cancel_event,
                    callback,
                )
                final_results = engine.run()
                self.events.put(("benchmark_complete", final_results))
            except BenchmarkCancelled:
                self.events.put(("benchmark_cancelled", None))
            except Exception as exc:
                self.events.put(("worker_error", str(exc)))
            finally:
                for runner in runners:
                    runner.close()
                self.events.put(("worker_done", None))

        self.worker = threading.Thread(target=worker, daemon=True, name="benchmark")
        self.worker.start()
        self.root.after(200, self._update_elapsed)

    def _cancel_test(self) -> None:
        if self.worker and self.worker.is_alive():
            self.cancel_event.set()
            self.cancel_button.configure(state="disabled")
            self.status_label.configure(text="正在停止，等待当前连接超时结束…")

    def _process_events(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "load_success":
                    self._apply_loaded(payload)
                elif kind == "load_error":
                    self.loading = False
                    self.source_label.configure(text=self.source_text, fg=TEXT)
                    self.status_label.configure(text="配置导入失败。")
                    self._set_busy_controls(False)
                    messagebox.showerror("配置导入失败", str(payload), parent=self.root)
                elif kind == "core_ready":
                    self.status_label.configure(
                        text=f"Mihomo 已启动，{payload} 路节点并行测速"
                    )
                elif kind == "node_started":
                    result, summary = payload
                    self.current_node = result.name
                    self.active_nodes.add(result.name)
                    names = "、".join(sorted(self.active_nodes))
                    self.current_label.configure(text=f"并行测试：{names}")
                    self._update_result(result)
                    self._update_summary(summary)
                elif kind == "node_finished":
                    result, summary = payload
                    self.active_nodes.discard(result.name)
                    if self.active_nodes:
                        names = "、".join(sorted(self.active_nodes))
                        self.current_label.configure(text=f"并行测试：{names}")
                    else:
                        self.current_label.configure(text="正在切换下一批节点…")
                    self._update_result(result)
                    self._update_summary(summary)
                    if result.status == "success":
                        self.status_label.configure(
                            text=f"完成：{result.name}  ·  {result.average_mb_s:.2f} MB/s"
                        )
                    else:
                        self.status_label.configure(
                            text=f"跳过：{result.name}  ·  {result.error}"
                        )
                elif kind == "run_finished":
                    result, summary = payload
                    self.last_summary = summary
                    self._update_summary(summary)
                elif kind == "benchmark_complete":
                    tested = {result.name: result for result in payload}
                    self.results = [
                        tested.get(result.name, result) for result in self.results
                    ]
                    self.table.set_results(self.results)
                    self.active_nodes.clear()
                    self.current_label.configure(text="测速完成")
                    success_count = sum(
                        result.status == "success" for result in self.results
                    )
                    failed_count = sum(
                        result.status not in {"success", "pending"}
                        for result in self.results
                    )
                    if failed_count:
                        self.status_label.configure(
                            text=(
                                f"测速完成：{success_count} 个成功，"
                                f"{failed_count} 个失败。选中失败节点可查看原因。"
                            )
                        )
                    else:
                        self.status_label.configure(
                            text=f"测速完成：{success_count} 个节点全部成功。点击列头可排序。"
                        )
                elif kind == "benchmark_cancelled":
                    self.active_nodes.clear()
                    self.status_label.configure(text="测速已停止。")
                elif kind == "worker_error":
                    self.status_label.configure(text="测速失败。")
                    messagebox.showerror("测速失败", str(payload), parent=self.root)
                elif kind == "worker_done":
                    self.worker = None
                    self._set_running_controls(False)
                    has_results = any(
                        result.status in {"success", "failed", "cancelled"}
                        for result in self.results
                    )
                    self.export_csv_button.configure(
                        state="normal" if has_results else "disabled"
                    )
                    self.export_json_button.configure(
                        state="normal" if has_results else "disabled"
                    )
                    self.start_button.configure(
                        state="normal" if self.nodes else "disabled"
                    )
                    if self._pending_theme_mode is not None:
                        self._pending_theme_mode = None
                        self.root.after_idle(self._apply_theme_mode)
                    if self.closing:
                        self._destroyed = True
                        self.root.destroy()
        except queue.Empty:
            pass
        if not self._destroyed:
            self.table.refresh()
        if not self._destroyed:
            self.root.after(100, self._process_events)

    def _update_result(self, result: NodeResult) -> None:
        self.table.update_result(result)

    def _update_summary(self, summary: RunSummary) -> None:
        self.progress.configure(value=summary.completed_nodes)
        self.progress_label.configure(
            text=f"{summary.completed_nodes} / {summary.total_nodes}"
        )
        self.traffic_label.configure(text=f"流量 {format_bytes(summary.total_bytes)}")
        self.elapsed_label.configure(
            text=f"耗时 {format_duration(summary.elapsed_seconds)}"
        )

    def _update_elapsed(self) -> None:
        if self.worker and self.worker.is_alive() and not self.closing:
            elapsed = time.monotonic() - self.run_started_at
            self.elapsed_label.configure(text=f"耗时 {format_duration(elapsed)}")
            self.root.after(500, self._update_elapsed)

    def _sort_changed(self, _key: str) -> None:
        pass

    def _row_selected(self, result: NodeResult | None) -> None:
        if result is None:
            return
        if result.error:
            self.status_label.configure(text=f"{result.name}：{result.error}")
        elif result.status == "success":
            self.status_label.configure(
                text=(
                    f"{result.name}：RTT {result.rtt_avg_ms:.1f} ms，"
                    f"平均 {result.average_mb_s:.2f} MB/s"
                )
            )
        else:
            self.status_label.configure(text=f"{result.name}：等待测试")

    def _set_running_controls(self, running: bool) -> None:
        state = "disabled" if running else "normal"
        self.import_file_button.configure(state=state)
        self.import_url_button.configure(state=state)
        self.settings_button.configure(state=state)
        self.start_button.configure(state="disabled" if running else "normal")
        self.cancel_button.configure(state="normal" if running else "disabled")
        if running:
            self.export_csv_button.configure(state="disabled")
            self.export_json_button.configure(state="disabled")

    def _set_busy_controls(self, busy: bool) -> None:
        state = "disabled" if busy else "normal"
        self.import_file_button.configure(state=state)
        self.import_url_button.configure(state=state)
        self.settings_button.configure(state=state)
        self.start_button.configure(
            state="disabled" if busy or not self.nodes else "normal"
        )

    def _busy(self) -> bool:
        return self.loading or bool(self.worker and self.worker.is_alive())

    def _export(self, kind: str) -> None:
        if not self.results:
            return
        extension = ".csv" if kind == "csv" else ".json"
        path = filedialog.asksaveasfilename(
            title="导出测速结果",
            defaultextension=extension,
            filetypes=[(f"{kind.upper()} 文件", f"*{extension}")],
            initialfile=f"nodescope-results{extension}",
        )
        if not path:
            return
        target = Path(path)
        try:
            summary = copy.deepcopy(self.last_summary)
            summary.total_bytes = sum(
                result.bytes_downloaded for result in self.results
            )
            if kind == "csv":
                export_csv(target, self.results, summary, self.settings)
            else:
                export_json(target, self.results, summary, self.settings)
        except (OSError, ValueError) as exc:
            messagebox.showerror("导出失败", str(exc), parent=self.root)
            return
        self.status_label.configure(text=f"已导出：{target}")

    def _show_help(self) -> None:
        messagebox.showinfo(
            "使用说明",
            "1. 导入 Clash/Mihomo YAML 或 Clash 格式订阅。\n"
            "2. 测速时建议关闭 TUN/系统代理，避免二次代理影响结果。\n"
            "3. 默认 3 节点并行、延迟采样 3 次、每节点下载 4 秒，并按 HTTP 延迟升序展示；速度每 250 毫秒采样一次；HTTP 失败仍继续测速。\n"
            "4. RTT 使用 HTTPS generate_204 请求，并启用 Mihomo 统一延迟口径。\n"
            "5. UDP NAT 类型和上传速度不在 v1 测试范围内。\n"
            "6. 订阅链接和节点凭据不会写入导出结果。",
            parent=self.root,
        )

    def _on_close(self) -> None:
        if self.closing:
            return
        if self.worker and self.worker.is_alive():
            self.closing = True
            self.cancel_event.set()
            self.status_label.configure(text="正在安全关闭测速核心…")
            return
        self._destroyed = True
        self.root.destroy()


def _latency_text(value: float | None, status: str) -> str:
    if value is not None:
        return f"{value:.1f} ms"
    if status == "testing":
        return "测试中"
    if status in {"failed", "cancelled"}:
        return "失败"
    return "—"


def _number_text(value: float | None, unit: str) -> str:
    if value is None:
        return "—"
    if value >= 100:
        return f"{value:.1f} {unit}"
    return f"{value:.2f} {unit}"


def _latency_color(value: float | None) -> str:
    if value is None:
        return MUTED
    if value <= 100:
        return GREEN
    if value <= 200:
        return BLUE
    if value <= 400:
        return AMBER
    return RED


def _speed_color(value: float | None) -> str:
    if value is None:
        return MUTED
    if value >= 20:
        return GREEN
    if value >= 5:
        return BLUE
    if value > 0:
        return AMBER
    return RED


def _truncate(value: str, maximum: int) -> str:
    return value if len(value) <= maximum else value[: maximum - 1] + "…"


def _app_icon_path() -> Path | None:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidate = Path(sys._MEIPASS) / "nodescope" / "assets" / "nodescope.ico"
    else:
        candidate = Path(__file__).resolve().parent.parent / "assets" / "nodescope.ico"
    return candidate if candidate.is_file() else None


def _default_background_path() -> Path | None:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidate = (
            Path(sys._MEIPASS)
            / "nodescope"
            / "assets"
            / "background-hutao.jpg"
        )
    else:
        candidate = (
            Path(__file__).resolve().parent.parent
            / "assets"
            / "background-hutao.jpg"
        )
    return candidate if candidate.is_file() else None


def run_app() -> None:
    root = TkinterDnD.Tk()
    MainWindow(root)
    root.mainloop()
