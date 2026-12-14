from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from http.client import HTTPConnection
from pathlib import Path
from typing import Any
from urllib.parse import quote
from urllib.request import ProxyHandler, build_opener

import yaml

from .models import ProxyNode


class MihomoError(Exception):
    pass


def find_mihomo_binary() -> Path:
    override = os.environ.get("NODESCOPE_MIHOMO")
    candidates: list[Path] = []
    if override:
        candidates.append(Path(override))
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidates.append(Path(sys._MEIPASS) / "nodescope" / "assets" / "mihomo.exe")
    project_root = Path(__file__).resolve().parent.parent
    candidates.append(project_root / "assets" / "mihomo.exe")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    raise MihomoError("未找到内置 Mihomo 核心，请重新安装或运行 build.ps1。")


class MihomoRunner:
    """Runs one isolated Mihomo process and switches its test selector."""

    GROUP_NAME = "NODESCOPE-TEST"

    def __init__(self, nodes: list[ProxyNode], timeout: float = 20.0) -> None:
        if not nodes:
            raise ValueError("没有可启动的节点。")
        self.nodes = nodes
        self.timeout = timeout
        self.mixed_port = _free_port()
        self.controller_port = _free_port(excluding={self.mixed_port})
        self.secret = secrets.token_urlsafe(24)
        self.binary = find_mihomo_binary()
        self.temp_dir: Path | None = None
        self.process: subprocess.Popen[bytes] | None = None
        self._log_handle = None

    def __enter__(self) -> "MihomoRunner":
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    @property
    def proxy_address(self) -> str:
        return f"127.0.0.1:{self.mixed_port}"

    def start(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="nodescope-mihomo-"))
        config_path = self.temp_dir / "config.yaml"
        log_path = self.temp_dir / "mihomo.log"
        config = self._build_config()
        config_path.write_text(
            yaml.safe_dump(config, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )

        creation_flags = 0
        if os.name == "nt":
            creation_flags = subprocess.CREATE_NO_WINDOW
        self._log_handle = log_path.open("wb")
        try:
            self.process = subprocess.Popen(
                [
                    str(self.binary),
                    "-d",
                    str(self.temp_dir),
                    "-f",
                    str(config_path),
                ],
                stdout=self._log_handle,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                creationflags=creation_flags,
            )
        except OSError as exc:
            self._flush_log()
            raise MihomoError(f"无法启动内置 Mihomo：{exc}") from exc

        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                self._flush_log()
                raise MihomoError(self._startup_error())
            try:
                self._controller_json("GET", "/version", timeout=0.75)
                return
            except (OSError, MihomoError):
                time.sleep(0.15)
        self.close()
        raise MihomoError("内置 Mihomo 启动超时，请检查节点配置是否有效。")

    def select(self, name: str, timeout: float = 10.0) -> None:
        self._controller_json(
            "PUT",
            f"/proxies/{quote(self.GROUP_NAME, safe='')}",
            payload={"name": name},
            timeout=timeout,
        )

    def measure_node_delay(
        self, node_name: str, url: str, timeout: float
    ) -> float:
        timeout_ms = max(1, int(timeout * 1000))
        path = (
            f"/proxies/{quote(node_name, safe='')}/delay"
            f"?url={quote(url, safe='')}&timeout={timeout_ms}"
        )
        response = self._controller_json("GET", path, timeout=timeout + 1.5)
        delay = response.get("delay")
        if not isinstance(delay, (int, float)) or delay < 0:
            raise MihomoError("Mihomo 未返回有效节点延迟。")
        return float(delay)

    def close(self) -> None:
        if self.process is not None:
            try:
                if self.process.poll() is None:
                    self.process.terminate()
                    try:
                        self.process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        self.process.kill()
                        self.process.wait(timeout=2)
            except OSError:
                pass
            self.process = None
        if self._log_handle is not None:
            try:
                self._log_handle.close()
            except OSError:
                pass
            self._log_handle = None
        if self.temp_dir is not None:
            temp_dir = self.temp_dir
            self.temp_dir = None
            if os.environ.get("NODESCOPE_KEEP_TEMP") != "1":
                shutil.rmtree(temp_dir, ignore_errors=True)

    def _build_config(self) -> dict[str, Any]:
        proxies = [node.config for node in self.nodes]
        names = [node.name for node in self.nodes]
        return {
            "mixed-port": self.mixed_port,
            "allow-lan": False,
            "bind-address": "127.0.0.1",
            "mode": "rule",
            "log-level": os.environ.get("NODESCOPE_LOG_LEVEL", "warning"),
            "ipv6": True,
            "unified-delay": True,
            "external-controller": f"127.0.0.1:{self.controller_port}",
            "secret": self.secret,
            "proxies": proxies,
            "proxy-groups": [
                {
                    "name": self.GROUP_NAME,
                    "type": "select",
                    "proxies": names,
                }
            ],
            "rules": [f"MATCH,{self.GROUP_NAME}"],
        }

    def _controller_json(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        timeout: float,
    ) -> dict[str, Any]:
        connection = HTTPConnection(
            "127.0.0.1", self.controller_port, timeout=timeout
        )
        body = None
        headers = {"Authorization": f"Bearer {self.secret}"}
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            raw = response.read()
            if response.status >= 400:
                message = raw.decode("utf-8", "replace")[:300]
                if response.status == 504 and "timeout" in message.lower():
                    raise MihomoError("节点连接超时")
                raise MihomoError(
                    f"Mihomo API 返回 HTTP {response.status}: {message}"
                )
            if not raw:
                return {}
            try:
                value = json.loads(raw)
            except json.JSONDecodeError:
                return {}
            return value if isinstance(value, dict) else {}
        finally:
            connection.close()

    def _flush_log(self) -> None:
        if self._log_handle is not None:
            try:
                self._log_handle.flush()
            except OSError:
                pass

    def _startup_error(self) -> str:
        details = self._safe_log_tail()
        if details:
            return f"内置 Mihomo 启动失败：{details}"
        return "内置 Mihomo 启动失败，请检查配置中的节点参数。"

    def _safe_log_tail(self, lines: int = 6) -> str:
        if self.temp_dir is None:
            return ""
        log_path = self.temp_dir / "mihomo.log"
        if not log_path.is_file():
            return ""
        try:
            rows = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return ""
        selected = [row.strip() for row in rows[-lines:] if row.strip()]
        cleaned = [
            row.replace(self.secret, "<redacted>")
            .replace(str(self.temp_dir), "<temp>")
            for row in selected
        ]
        text = " | ".join(cleaned)
        for node in self.nodes:
            for key in (
                "server",
                "password",
                "uuid",
                "auth",
                "auth-str",
                "psk",
                "obfs-password",
            ):
                value = node.config.get(key)
                if isinstance(value, str) and len(value) >= 3:
                    text = text.replace(value, "<redacted>")
        return text[:800]


def _free_port(excluding: set[int] | None = None) -> int:
    excluding = excluding or set()
    for _ in range(30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
        if port not in excluding:
            return port
    raise MihomoError("无法分配本地测试端口。")


def direct_opener() -> Any:
    """Return an opener that never uses a system or inherited HTTP proxy."""

    return build_opener(ProxyHandler({}))
