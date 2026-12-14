from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Mapping


class CurlError(Exception):
    pass


def find_curl() -> str:
    executable = shutil.which("curl")
    if executable:
        return executable
    if os.name == "nt":
        windows_curl = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "curl.exe")
        if os.path.isfile(windows_curl):
            return windows_curl
    raise CurlError("找不到系统 curl.exe，无法执行 HTTPS 请求。")


def curl_ssl_args() -> list[str]:
    if os.name == "nt":
        return ["--ssl-no-revoke", "--ca-native"]
    return []


def creation_flags() -> int:
    if os.name == "nt":
        return subprocess.CREATE_NO_WINDOW
    return 0


def fetch_bytes(
    url: str,
    *,
    timeout: float,
    max_bytes: int,
    headers: Mapping[str, str] | None = None,
) -> bytes:
    command = [
        find_curl(),
        "--silent",
        "--show-error",
        "--location",
        "--fail",
        "--max-time",
        str(timeout),
        "--connect-timeout",
        str(min(timeout, 15)),
        "--max-filesize",
        str(max_bytes),
        *curl_ssl_args(),
    ]
    for key, value in (headers or {}).items():
        if "\r" not in key and "\n" not in key and "\r" not in value and "\n" not in value:
            command.extend(["--header", f"{key}: {value}"])
    command.append(url)
    try:
        process = subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout + 3,
            creationflags=creation_flags(),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CurlError("订阅下载超时或 curl 启动失败。") from exc
    if process.returncode != 0:
        message = process.stderr.decode("utf-8", "replace").strip()
        if len(message) > 400:
            message = message[:400]
        raise CurlError(message or f"curl 退出代码 {process.returncode}")
    if len(process.stdout) > max_bytes:
        raise CurlError("订阅文件超过大小限制。")
    return process.stdout
