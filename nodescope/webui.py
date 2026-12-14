from __future__ import annotations

import base64
import copy
import ctypes
import io
import queue
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any
from ctypes import wintypes

import webview
from PIL import Image, ImageOps

from . import APP_NAME, __version__
from .benchmark import BenchmarkCancelled, BenchmarkEngine
from .config_loader import load_config
from .exporters import export_csv, export_json
from .mihomo import MihomoRunner
from .models import NodeResult, ProxyNode, RunSummary, TestSettings
from .preferences import PreferencesStore
from .theme import THEME_MODES, resolve_theme
from .window_material import MATERIALS


def _settings_from_options(options: dict[str, Any]) -> TestSettings:
    if not isinstance(options, dict):
        raise ValueError("设置数据格式无效。")
    defaults = TestSettings()
    settings = TestSettings(
        ping_count=int(options.get("ping_count", defaults.ping_count)),
        timeout_seconds=float(
            options.get("timeout_seconds", defaults.timeout_seconds)
        ),
        speed_duration_seconds=float(
            options.get(
                "speed_duration_seconds",
                defaults.speed_duration_seconds,
            )
        ),
        speed_cap_mb=int(options.get("speed_cap_mb", defaults.speed_cap_mb)),
        latency_url=str(
            options.get("latency_url", defaults.latency_url)
        ),
        speed_url=str(options.get("speed_url", defaults.speed_url)),
        name_filter=str(options.get("name_filter", defaults.name_filter)),
        parallel_nodes=int(
            options.get("parallel_nodes", defaults.parallel_nodes)
        ),
    )
    settings.validate()
    return settings


def _settings_payload(settings: TestSettings) -> dict[str, Any]:
    return {
        "ping_count": settings.ping_count,
        "timeout_seconds": settings.timeout_seconds,
        "speed_duration_seconds": settings.speed_duration_seconds,
        "speed_cap_mb": settings.speed_cap_mb,
        "latency_url": settings.latency_url,
        "speed_url": settings.speed_url,
        "name_filter": settings.name_filter,
        "parallel_nodes": settings.parallel_nodes,
    }


def _saved_settings(raw: dict[str, Any]) -> TestSettings:
    try:
        return _settings_from_options(raw)
    except (TypeError, ValueError):
        return TestSettings()


TEST_SETTINGS_REVISION = 2
LEGACY_DEFAULT_SPEED_CAP_MB = 128


class _MonitorInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def _centered_in_work_area(
    work_area: tuple[int, int, int, int],
    window_size: tuple[int, int],
) -> tuple[int, int]:
    left, top, right, bottom = work_area
    width, height = window_size
    return (
        left + (right - left - width) // 2,
        top + (bottom - top - height) // 2,
    )


def _cursor_monitor_work_area() -> tuple[int, int, int, int] | None:
    if sys.platform != "win32":
        return None
    try:
        user32 = ctypes.windll.user32
        point = wintypes.POINT()
        user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        if not user32.GetCursorPos(ctypes.byref(point)):
            return None
        user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        user32.MonitorFromPoint.restype = wintypes.HANDLE
        monitor = user32.MonitorFromPoint(point, 2)
        if not monitor:
            return None
        info = _MonitorInfo()
        info.cbSize = ctypes.sizeof(_MonitorInfo)
        user32.GetMonitorInfoW.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(_MonitorInfo),
        ]
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return None
        return (
            int(info.rcWork.left),
            int(info.rcWork.top),
            int(info.rcWork.right),
            int(info.rcWork.bottom),
        )
    except (AttributeError, OSError, ctypes.ArgumentError):
        return None


def _center_and_show_window(window: webview.Window) -> None:
    if not window.events.shown.wait(10):
        return
    try:
        work_area = _cursor_monitor_work_area()
        native = getattr(window, "native", None)
        if work_area is not None and native is not None and sys.platform == "win32":
            try:
                try:
                    from System import Action
                except ImportError:
                    import webview.platforms.winforms  # noqa: F401

                    from System import Action

                def position_window() -> None:
                    user32 = ctypes.windll.user32
                    handle = native.Handle
                    hwnd = int(handle.ToInt64())
                    rect = wintypes.RECT()
                    user32.GetWindowRect.argtypes = [
                        wintypes.HWND,
                        ctypes.POINTER(wintypes.RECT),
                    ]
                    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                        return
                    size = (rect.right - rect.left, rect.bottom - rect.top)
                    x, y = _centered_in_work_area(work_area, size)
                    user32.SetWindowPos.argtypes = [
                        wintypes.HWND,
                        wintypes.HWND,
                        ctypes.c_int,
                        ctypes.c_int,
                        ctypes.c_int,
                        ctypes.c_int,
                        wintypes.UINT,
                    ]
                    user32.SetWindowPos(
                        hwnd,
                        0,
                        x,
                        y,
                        0,
                        0,
                        0x0001 | 0x0004 | 0x0010,
                    )

                native.Invoke(Action(position_window))
            except (AttributeError, OSError, TypeError, ValueError):
                pass
    finally:
        try:
            window.show()
        except Exception:
            pass


def _run_on_window_ui_thread(window: webview.Window, callback: Any) -> Any:
    if sys.platform != "win32":
        return callback()
    native = getattr(window, "native", None)
    if native is None:
        return callback()
    try:
        try:
            from System import Action
        except ImportError:
            import webview.platforms.winforms  # noqa: F401

            from System import Action
    except ImportError:
        return callback()

    outcome: dict[str, Any] = {}

    def invoke() -> None:
        try:
            outcome["value"] = callback()
        except BaseException as exc:
            outcome["error"] = exc

    native.Invoke(Action(invoke))
    if "error" in outcome:
        raise outcome["error"]
    return outcome.get("value")


class WebApi:
    def __init__(self) -> None:
        self.window: webview.Window | None = None
        self.preferences = PreferencesStore()
        self.nodes: list[ProxyNode] = []
        self.results: dict[str, NodeResult] = {}
        saved_raw = self.preferences.preferences.test_settings
        self.settings = _saved_settings(
            saved_raw
        )
        if (
            saved_raw
            and self.preferences.preferences.test_settings_revision
            < TEST_SETTINGS_REVISION
            and self.settings.speed_cap_mb == LEGACY_DEFAULT_SPEED_CAP_MB
        ):
            self.settings.speed_cap_mb = 32
        self.summary = RunSummary()
        self.events: queue.Queue[dict[str, Any]] = queue.Queue()
        self.cancel_event = threading.Event()
        self.worker: threading.Thread | None = None
        self._busy = False
        self.status = "就绪。测速前建议暂时关闭 TUN/系统代理。"
        self.source_name = "未导入配置"
        self._background_cache_path = ""
        self._background_cache_value = ""
        self._closing = False
        self._maximized = False
        self._dialog_lock = threading.Lock()
        self._run_started_at: float | None = None

    def bootstrap(self) -> dict[str, Any]:
        self._migrate_settings()
        last_path = self.preferences.preferences.last_yaml_path
        if last_path and Path(last_path).is_file():
            try:
                loaded = load_config(last_path)
                self._apply_loaded(loaded.nodes, loaded.source_label)
                self.status = "已自动加载上次 YAML。"
            except Exception as exc:
                self.status = f"上次 YAML 自动加载失败：{exc}"
        return self._state(include_background=True)

    def _migrate_settings(self) -> None:
        saved = self.preferences.preferences
        if not saved.test_settings:
            return
        if saved.test_settings_revision >= TEST_SETTINGS_REVISION:
            return
        if self.settings.speed_cap_mb == LEGACY_DEFAULT_SPEED_CAP_MB:
            self.settings.speed_cap_mb = 32
        self.preferences.set_test_settings(
            _settings_payload(self.settings),
            revision=TEST_SETTINGS_REVISION,
        )

    def choose_yaml(self) -> dict[str, Any]:
        if self.window is None:
            return {"ok": False, "message": "窗口尚未初始化。"}
        if not self._dialog_lock.acquire(blocking=False):
            return {"ok": False, "message": "另一个文件选择窗口正在打开。"}
        try:
            paths = _run_on_window_ui_thread(
                self.window,
                lambda: self.window.create_file_dialog(
                    webview.FileDialog.OPEN,
                    allow_multiple=False,
                    file_types=(
                        "Clash/Mihomo YAML (*.yaml;*.yml)",
                        "所有文件 (*.*)",
                    ),
                ),
            )
        except Exception as exc:
            return {"ok": False, "message": f"无法打开 YAML 选择器：{exc}"}
        finally:
            self._dialog_lock.release()
        if not paths:
            return {"ok": False, "cancelled": True}
        return self.load_yaml_path(paths[0])

    def load_yaml_path(self, path: str) -> dict[str, Any]:
        try:
            loaded = load_config(path)
        except Exception as exc:
            self.status = f"配置导入失败：{exc}"
            return {"ok": False, "message": self.status}
        self.preferences.set_last_yaml(path)
        self._apply_loaded(loaded.nodes, loaded.source_label)
        self.status = f"配置导入成功：{loaded.source_label}"
        return {"ok": True, **self._state()}

    def load_yaml_content(self, filename: str, content: str) -> dict[str, Any]:
        if len(content.encode("utf-8")) > 20 * 1024 * 1024:
            return {"ok": False, "message": "YAML 文件超过 20 MB。"}
        safe_name = re.sub(r"[^0-9A-Za-z._\-\u4e00-\u9fff]+", "_", Path(filename).name)
        safe_name = safe_name or "dragged-config.yaml"
        last_error: Exception | None = None
        for directory in (self.preferences.data_dir, self.preferences.fallback_dir):
            try:
                imports = directory / "imports"
                imports.mkdir(parents=True, exist_ok=True)
                target = imports / safe_name
                target.write_text(content, encoding="utf-8")
                return self.load_yaml_path(str(target))
            except OSError as exc:
                last_error = exc
        return {"ok": False, "message": f"无法保存拖入的配置：{last_error}"}

    def load_subscription(self, url: str) -> dict[str, Any]:
        if self.busy:
            return {"ok": False, "message": "当前正在测速。"}
        try:
            loaded = load_config(url)
        except Exception as exc:
            self.status = f"订阅导入失败：{exc}"
            return {"ok": False, "message": self.status}
        self._apply_loaded(loaded.nodes, loaded.source_label)
        self.status = f"订阅导入成功：{loaded.source_label}"
        return {"ok": True, **self._state()}

    def start_test(self, options: dict[str, Any]) -> dict[str, Any]:
        if self.busy or self.worker is not None:
            return {"ok": False, "message": "当前已有测速任务。"}
        if not self.nodes:
            return {"ok": False, "message": "请先导入节点配置。"}
        try:
            settings = _settings_from_options(options)
        except (TypeError, ValueError) as exc:
            return {"ok": False, "message": f"设置无效：{exc}"}
        self.preferences.set_test_settings(
            _settings_payload(settings),
            revision=TEST_SETTINGS_REVISION,
        )
        self.settings = settings
        eligible = [
            node
            for node in self.nodes
            if not settings.name_filter
            or re.search(settings.name_filter, node.name, re.I)
        ]
        if not eligible:
            return {"ok": False, "message": "名称过滤没有匹配任何节点。"}
        self.events = queue.Queue()
        self.cancel_event = threading.Event()
        self.results = {
            node.name: NodeResult(index=index, name=node.name, type=node.type)
            for index, node in enumerate(self.nodes, start=1)
        }
        self.summary = RunSummary(total_nodes=len(eligible))
        self.busy = True
        self._run_started_at = time.monotonic()
        self.status = "正在启动内置 Mihomo…"
        self.worker = threading.Thread(
            target=self._run_worker,
            args=(settings, len(eligible)),
            daemon=True,
            name="web-benchmark",
        )
        self.worker.start()
        return {"ok": True, **self._state()}

    def save_settings(self, options: dict[str, Any]) -> dict[str, Any]:
        try:
            settings = _settings_from_options(options)
        except (TypeError, ValueError) as exc:
            return {"ok": False, "message": f"设置无效：{exc}"}
        if not self.preferences.set_test_settings(
            _settings_payload(settings),
            revision=TEST_SETTINGS_REVISION,
        ):
            return {"ok": False, "message": "无法写入本地设置文件。"}
        self.settings = settings
        return {"ok": True, "settings": _settings_payload(settings)}

    def cancel_test(self) -> dict[str, Any]:
        if self.busy:
            self.cancel_event.set()
            self.status = "正在停止测速…"
        return self._state()

    def poll(self) -> dict[str, Any]:
        events: list[dict[str, Any]] = []
        while True:
            try:
                events.append(self.events.get_nowait())
            except queue.Empty:
                break
        latest_summary: dict[str, Any] | None = None
        for event in events:
            event_summary = event.get("summary")
            if isinstance(event_summary, dict):
                latest_summary = event_summary
        if latest_summary is not None:
            self.summary = RunSummary(
                completed_nodes=int(
                    latest_summary.get("completed_nodes", 0)
                ),
                total_nodes=int(
                    latest_summary.get("total_nodes", self.summary.total_nodes)
                ),
                total_bytes=int(latest_summary.get("total_bytes", 0)),
                elapsed_seconds=float(
                    latest_summary.get("elapsed_seconds", 0.0)
                ),
            )
        if self.busy is False and self.worker is not None and not self.worker.is_alive():
            self.worker = None
        return {
            "events": events,
            "busy": self.busy,
            "status": self.status,
            "summary": self._summary_dict(),
            "theme_mode": self.preferences.preferences.theme_mode,
            "resolved_theme": resolve_theme(
                self.preferences.preferences.theme_mode
            ),
            "window_maximized": self._window_maximized(),
        }

    def set_theme(self, mode: str) -> dict[str, Any]:
        if mode not in THEME_MODES:
            return {"ok": False, "message": "未知主题模式。"}
        self.preferences.set_theme_mode(mode)
        return {
            "ok": True,
            "theme_mode": mode,
            "resolved_theme": resolve_theme(mode),
        }

    def set_material(self, material: str) -> dict[str, Any]:
        if material not in MATERIALS:
            return {"ok": False, "message": "未知材质。"}
        self.preferences.set_window_material(material)
        return {"ok": True, "material": material}

    def choose_background(self) -> dict[str, Any]:
        if self.window is None:
            return {"ok": False}
        if not self._dialog_lock.acquire(blocking=False):
            return {"ok": False, "message": "另一个文件选择窗口正在打开。"}
        try:
            paths = _run_on_window_ui_thread(
                self.window,
                lambda: self.window.create_file_dialog(
                    webview.FileDialog.OPEN,
                    allow_multiple=False,
                    file_types=(
                        "图片 (*.jpg;*.jpeg;*.png;*.webp;*.bmp)",
                        "所有文件 (*.*)",
                    ),
                ),
            )
        except Exception as exc:
            return {"ok": False, "message": f"无法打开图片选择器：{exc}"}
        finally:
            self._dialog_lock.release()
        if not paths:
            return {"ok": False, "cancelled": True}
        path = str(Path(paths[0]).resolve())
        try:
            data = _image_data_url(path)
        except Exception as exc:
            return {"ok": False, "message": f"背景加载失败：{exc}"}
        self.preferences.set_background(path)
        return {
            "ok": True,
            "background": data,
            "background_path": path,
        }

    def reset_background(self) -> dict[str, Any]:
        self.preferences.set_background("")
        path = _default_background_path()
        return {
            "ok": True,
            "background": _image_data_url(path) if path else "",
            "background_path": "",
        }

    def export_results(self, kind: str) -> dict[str, Any]:
        if self.window is None or not self.results:
            return {"ok": False, "message": "没有可导出的结果。"}
        extension = ".csv" if kind == "csv" else ".json"
        if not self._dialog_lock.acquire(blocking=False):
            return {"ok": False, "message": "另一个文件选择窗口正在打开。"}
        try:
            paths = _run_on_window_ui_thread(
                self.window,
                lambda: self.window.create_file_dialog(
                    webview.FileDialog.SAVE,
                    save_filename=f"nodescope-results{extension}",
                    file_types=(
                        (
                            "CSV 文件 (*.csv)"
                            if kind == "csv"
                            else "JSON 文件 (*.json)"
                        ),
                    ),
                ),
            )
        except Exception as exc:
            return {"ok": False, "message": f"无法打开导出窗口：{exc}"}
        finally:
            self._dialog_lock.release()
        if not paths:
            return {"ok": False, "cancelled": True}
        target = Path(paths[0] if isinstance(paths, (list, tuple)) else paths)
        results = self._ordered_results()
        summary = copy.deepcopy(self.summary)
        summary.total_bytes = sum(result.bytes_downloaded for result in results)
        try:
            if kind == "csv":
                export_csv(target, results, summary, self.settings)
            else:
                export_json(target, results, summary, self.settings)
        except Exception as exc:
            return {"ok": False, "message": f"导出失败：{exc}"}
        return {"ok": True, "path": str(target)}

    def window_action(self, action: str) -> dict[str, Any]:
        if self.window is None:
            return {"ok": False}
        if action == "minimize":
            self.window.minimize()
        elif action == "maximize":
            if self._window_maximized():
                self.window.restore()
                self._maximized = False
            else:
                self.window.maximize()
                self._maximized = True
        elif action == "close":
            self._closing = True
            self.cancel_event.set()
            if self.busy:
                threading.Thread(
                    target=self._close_after_worker,
                    daemon=True,
                ).start()
            else:
                self.window.destroy()
            return {"ok": True}
        return {"ok": True, "maximized": self._maximized}

    def _window_maximized(self) -> bool:
        if self.window is not None:
            try:
                state = self.window.state
            except Exception:
                state = ""
            if state == "maximized":
                self._maximized = True
            elif state == "normal":
                self._maximized = False
        return self._maximized

    def _run_worker(self, settings: TestSettings, eligible_count: int) -> None:
        runners: list[MihomoRunner] = []
        try:
            for _index in range(min(settings.parallel_nodes, eligible_count)):
                runner = MihomoRunner(copy.deepcopy(self.nodes))
                runner.start()
                runners.append(runner)

            def callback(event: str, result: NodeResult, summary: RunSummary) -> None:
                self.events.put(
                    {
                        "type": event,
                        "result": _result_dict(result),
                        "summary": self._summary_dict(summary),
                    }
                )

            engine = BenchmarkEngine(
                runners, settings, self.cancel_event, callback
            )
            final_results = engine.run()
            self.results = {result.name: result for result in final_results}
            self.summary = copy.deepcopy(engine.summary)
            self.status = (
                f"测速完成：{sum(r.succeeded for r in final_results)} 成功，"
                f"{sum(not r.succeeded for r in final_results)} 失败。"
            )
            self.events.put(
                {
                    "type": "complete",
                    "results": [_result_dict(r) for r in final_results],
                    "summary": self._summary_dict(self.summary),
                }
            )
        except BenchmarkCancelled:
            self.status = "测速已停止。"
            self.events.put({"type": "cancelled"})
        except Exception as exc:
            self.status = f"测速失败：{exc}"
            self.events.put({"type": "error", "message": str(exc)})
        finally:
            for runner in runners:
                runner.close()
            self.busy = False
            self.events.put({"type": "worker_done"})

    @property
    def busy(self) -> bool:
        return self._busy

    @busy.setter
    def busy(self, value: bool) -> None:
        self._busy = bool(value)

    def _close_after_worker(self) -> None:
        deadline = time.monotonic() + 35
        while self.worker is not None and self.worker.is_alive():
            if time.monotonic() >= deadline:
                break
            time.sleep(0.1)
        if self.window is not None:
            try:
                self.window.destroy()
            except Exception:
                pass

    def _apply_loaded(
        self, nodes: list[ProxyNode], source_name: str
    ) -> None:
        self.nodes = nodes
        self.source_name = f"{source_name} · {len(nodes)} 个节点"
        self.results = {
            node.name: NodeResult(index=index, name=node.name, type=node.type)
            for index, node in enumerate(nodes, start=1)
        }
        self.summary = RunSummary(total_nodes=len(nodes))

    def _state(self, *, include_background: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "ok": True,
            "version": __version__,
            "nodes": [
                {
                    "index": index,
                    "name": node.name,
                    "type": node.type,
                }
                for index, node in enumerate(self.nodes, start=1)
            ],
            "results": [_result_dict(result) for result in self._ordered_results()],
            "source": self.source_name,
            "status": self.status,
            "summary": self._summary_dict(),
            "theme_mode": self.preferences.preferences.theme_mode,
            "resolved_theme": resolve_theme(
                self.preferences.preferences.theme_mode
            ),
            "material": self.preferences.preferences.window_material,
            "background_path": self.preferences.preferences.background_path,
            "busy": self.busy,
            "settings": _settings_payload(self.settings),
        }
        if include_background:
            path = self.preferences.preferences.background_path
            if not path or not Path(path).is_file():
                default = _default_background_path()
                path = str(default) if default else ""
            data["background"] = _image_data_url(path) if path else ""
        return data

    def _ordered_results(self) -> list[NodeResult]:
        return sorted(self.results.values(), key=lambda result: result.index)

    def _summary_dict(self, summary: RunSummary | None = None) -> dict[str, Any]:
        value = summary or self.summary
        data = {
            "elapsed_seconds": round(value.elapsed_seconds, 3),
            "total_bytes": value.total_bytes,
            "completed_nodes": value.completed_nodes,
            "total_nodes": value.total_nodes,
        }
        if self.busy and self._run_started_at is not None:
            data["elapsed_seconds"] = round(
                max(
                    value.elapsed_seconds,
                    time.monotonic() - self._run_started_at,
                ),
                3,
            )
        return data


def run_web_app() -> None:
    api = WebApi()
    asset_root = _web_asset_root()
    template = (asset_root / "index.html").read_text(encoding="utf-8")
    styles = (asset_root / "style.css").read_text(encoding="utf-8")
    script = (asset_root / "app.js").read_text(encoding="utf-8")
    preferences = api.preferences.preferences
    initial_theme = resolve_theme(preferences.theme_mode).lower()
    template = template.replace(
        'data-theme="light"', f'data-theme="{initial_theme}"'
    ).replace(
        'data-material="Acrylic"',
        f'data-material="{preferences.window_material}"',
    )
    html = (
        template.replace(
            '<link rel="stylesheet" href="style.css">',
            f"<style>{styles}</style>",
        )
        .replace("__NODESCOPE_BOOTSTRAP__", "null")
        .replace(
            '<script src="app.js"></script>',
            f"<script>{script}</script>",
        )
    )
    window = webview.create_window(
        f"{APP_NAME} v{__version__}",
        html=html,
        js_api=api,
        width=1280,
        height=800,
        min_size=(1040, 620),
        hidden=True,
        frameless=True,
        easy_drag=False,
        draggable=False,
        shadow=True,
        resizable=True,
        background_color="#16181f",
    )
    api.window = window
    webview.start(
        _center_and_show_window,
        args=(window,),
        debug=False,
        private_mode=True,
        icon=str(_app_icon_path()) if _app_icon_path() else None,
        gui="edgechromium",
    )


def _web_asset_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "nodescope" / "web"
    return Path(__file__).resolve().parent.parent / "web"


def _app_icon_path() -> Path | None:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        path = Path(sys._MEIPASS) / "nodescope" / "assets" / "nodescope.ico"
    else:
        path = Path(__file__).resolve().parent.parent / "assets" / "nodescope.ico"
    return path if path.is_file() else None


def _default_background_path() -> Path | None:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        path = (
            Path(sys._MEIPASS)
            / "nodescope"
            / "assets"
            / "background-hutao.jpg"
        )
    else:
        path = (
            Path(__file__).resolve().parent.parent
            / "assets"
            / "background-hutao.jpg"
        )
    return path if path.is_file() else None


def _image_data_url(path: str | Path) -> str:
    with Image.open(path) as image:
        source = image.convert("RGB")
        source.thumbnail((1920, 1080), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        source.save(buffer, format="JPEG", quality=78, optimize=True)
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def _result_dict(result: NodeResult) -> dict[str, Any]:
    return {
        "index": result.index,
        "name": result.name,
        "type": result.type,
        "status": result.status,
        "rtt": result.rtt_avg_ms,
        "rtt_std": result.rtt_stddev_ms,
        "http": result.http_latency_ms,
        "average": result.average_mb_s,
        "maximum": result.maximum_mb_s,
        "samples": result.second_samples,
        "bytes": result.bytes_downloaded,
        "error": result.error,
        "errors": dict(result.metric_errors),
        "udp": "未测试",
    }
