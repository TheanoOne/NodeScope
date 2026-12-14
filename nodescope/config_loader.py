from __future__ import annotations

import base64
import copy
import io
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from .network import CurlError, fetch_bytes
from .models import LoadedConfig, ProxyNode


MAX_CONFIG_BYTES = 20 * 1024 * 1024
SUBSCRIPTION_UA = "mihomo/1.19.35 NodeScope/1.0"
NON_PROXY_TYPES = {"direct", "reject", "reject-drop", "pass", "compatible"}


class ConfigLoadError(Exception):
    pass


def load_config(source: str, timeout: float = 20.0) -> LoadedConfig:
    source = source.strip()
    if not source:
        raise ConfigLoadError("配置来源不能为空。")

    if _is_http_url(source):
        raw, base_dir = _fetch_remote(source, timeout)
        source_label = _redacted_source(source)
        source_path = None
    else:
        path = Path(source).expanduser()
        if not path.is_file():
            raise ConfigLoadError(f"找不到配置文件：{path}")
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise ConfigLoadError(f"无法读取配置文件：{exc}") from exc
        base_dir = path.parent
        source_label = path.name
        source_path = str(path.resolve())

    data = _parse_clash_yaml(raw)
    nodes: list[ProxyNode] = []
    warnings: list[str] = []
    seen: set[str] = set()

    _append_nodes(data.get("proxies"), nodes, seen, warnings)
    _load_proxy_providers(
        data.get("proxy-providers"),
        base_dir=base_dir,
        timeout=timeout,
        nodes=nodes,
        seen=seen,
        warnings=warnings,
    )

    if not nodes:
        raise ConfigLoadError(
            "配置中没有找到可测试的节点。请导入包含 proxies 或 proxy-providers "
            "的 Clash/Mihomo YAML。"
        )

    return LoadedConfig(
        nodes=nodes,
        source_label=source_label,
        source_path=source_path,
        warnings=warnings,
    )


def _is_http_url(value: str) -> bool:
    parsed = urlsplit(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.hostname)


def _fetch_remote(url: str, timeout: float) -> tuple[bytes, Path | None]:
    try:
        raw = fetch_bytes(
            url,
            timeout=timeout,
            max_bytes=MAX_CONFIG_BYTES,
            headers={
                "User-Agent": SUBSCRIPTION_UA,
                "Accept": "application/yaml,text/yaml,text/plain,*/*",
            },
        )
    except CurlError as exc:
        raise ConfigLoadError(
            f"无法下载 Clash 订阅（{_redacted_source(url)}）：{exc}"
        ) from exc
    return raw, None


def _parse_clash_yaml(raw: bytes) -> dict[str, Any]:
    text = _decode_text(raw).lstrip("\ufeff")
    if not text.strip():
        raise ConfigLoadError("配置内容为空。")

    try:
        parsed = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        parsed = None
        yaml_error = exc
    else:
        yaml_error = None

    if isinstance(parsed, dict):
        return parsed

    decoded = _try_base64_text(text)
    if decoded and any(token in decoded.lower() for token in ("ss://", "vmess://", "vless://", "trojan://", "hysteria://", "hy2://")):
        raise ConfigLoadError(
            "这是 Base64/单行节点订阅，不是 Clash/Mihomo YAML。请在机场面板选择 "
            "Clash、Clash Meta 或 Mihomo 格式后重新导入。"
        )

    if yaml_error is not None:
        raise ConfigLoadError(f"YAML 解析失败：{yaml_error}") from yaml_error
    raise ConfigLoadError(
        "订阅不是 Clash/Mihomo YAML。请选择 Clash/Mihomo 格式的配置或订阅链接。"
    )


def _load_proxy_providers(
    providers: Any,
    *,
    base_dir: Path | None,
    timeout: float,
    nodes: list[ProxyNode],
    seen: set[str],
    warnings: list[str],
) -> None:
    if not isinstance(providers, dict):
        return

    for provider_name, spec in providers.items():
        if not isinstance(spec, dict):
            warnings.append(f"Provider {provider_name} 格式无效，已跳过。")
            continue

        payload = spec.get("payload")
        if isinstance(payload, list):
            _append_nodes(payload, nodes, seen, warnings)
            continue

        provider_type = str(spec.get("type", "file")).lower()
        provider_url = spec.get("url")
        provider_path = spec.get("path")
        try:
            if provider_type == "http" or provider_url:
                if not isinstance(provider_url, str) or not _is_http_url(provider_url):
                    raise ConfigLoadError("远程 Provider 缺少有效 URL。")
                headers = spec.get("header")
                raw, _ = _fetch_remote_with_headers(provider_url, timeout, headers)
                provider_data = _parse_clash_yaml(raw)
            else:
                if not isinstance(provider_path, str) or not provider_path:
                    raise ConfigLoadError("本地 Provider 缺少 path。")
                path = Path(provider_path).expanduser()
                if not path.is_absolute():
                    if base_dir is None:
                        raise ConfigLoadError(
                            "远程配置中的相对 Provider 路径无法定位，请改用内联节点。"
                        )
                    path = base_dir / path
                if not path.is_file():
                    raise ConfigLoadError(f"Provider 文件不存在：{path}")
                provider_data = _parse_clash_yaml(path.read_bytes())
        except (ConfigLoadError, OSError) as exc:
            warnings.append(f"Provider {provider_name} 已跳过：{exc}")
            continue

        override = spec.get("override")
        prefix = ""
        if isinstance(override, dict) and isinstance(override.get("additional-prefix"), str):
            prefix = override["additional-prefix"]
        provider_nodes: list[ProxyNode] = []
        _append_nodes(provider_data.get("proxies"), provider_nodes, set(), warnings)
        for node in provider_nodes:
            node.config["name"] = f"{prefix}{node.name}"
            node.name = node.config["name"]
        _append_existing_nodes(provider_nodes, nodes, seen, warnings)


def _fetch_remote_with_headers(
    url: str, timeout: float, extra_headers: Any
) -> tuple[bytes, Path | None]:
    headers = {
        "User-Agent": SUBSCRIPTION_UA,
        "Accept": "application/yaml,text/yaml,text/plain,*/*",
    }
    if isinstance(extra_headers, dict):
        for key, value in extra_headers.items():
            if isinstance(key, str) and isinstance(value, str):
                headers[key] = value
    try:
        raw = fetch_bytes(
            url,
            timeout=timeout,
            max_bytes=MAX_CONFIG_BYTES,
            headers=headers,
        )
    except CurlError as exc:
        raise ConfigLoadError(
            f"下载 Provider 失败（{_redacted_source(url)}）：{exc}"
        ) from exc
    return raw, None


def _append_nodes(
    raw_nodes: Any,
    nodes: list[ProxyNode],
    seen: set[str],
    warnings: list[str],
) -> None:
    if raw_nodes is None:
        return
    if not isinstance(raw_nodes, list):
        warnings.append("proxies 不是列表，已跳过。")
        return
    for index, raw in enumerate(raw_nodes, start=1):
        if not isinstance(raw, dict):
            warnings.append(f"第 {index} 个节点格式无效，已跳过。")
            continue
        name = raw.get("name")
        proxy_type = raw.get("type")
        if not isinstance(name, str) or not name.strip() or not isinstance(proxy_type, str):
            warnings.append(f"第 {index} 个节点缺少 name/type，已跳过。")
            continue
        if _is_subscription_metadata(name.strip()):
            warnings.append(f"订阅信息伪节点“{name.strip()}”已忽略。")
            continue
        if proxy_type.strip().lower() in NON_PROXY_TYPES:
            continue
        config = copy.deepcopy(raw)
        unique_name = _unique_name(name.strip(), seen)
        if unique_name != name.strip():
            warnings.append(f"节点名称“{name.strip()}”重复，已改为“{unique_name}”。")
        config["name"] = unique_name
        _append_existing_nodes(
            [ProxyNode(unique_name, proxy_type.strip(), config)],
            nodes,
            seen,
            warnings,
            name_already_reserved=True,
        )


def _append_existing_nodes(
    new_nodes: list[ProxyNode],
    nodes: list[ProxyNode],
    seen: set[str],
    warnings: list[str],
    *,
    name_already_reserved: bool = False,
) -> None:
    for node in new_nodes:
        if name_already_reserved:
            nodes.append(node)
            continue
        unique_name = _unique_name(node.name, seen)
        if unique_name != node.name:
            warnings.append(f"节点名称“{node.name}”重复，已改为“{unique_name}”。")
        node.config["name"] = unique_name
        node.name = unique_name
        nodes.append(node)


def _unique_name(name: str, seen: set[str]) -> str:
    if name not in seen:
        seen.add(name)
        return name
    counter = 2
    while f"{name} ({counter})" in seen:
        counter += 1
    unique = f"{name} ({counter})"
    seen.add(unique)
    return unique


def _try_base64_text(text: str) -> str | None:
    compact = re.sub(r"\s+", "", text)
    if len(compact) < 12 or not re.fullmatch(r"[A-Za-z0-9+/=_-]+", compact):
        return None


def _is_subscription_metadata(name: str) -> bool:
    patterns = (
        r"剩余流量\s*[:：]",
        r"距离下次重置",
        r"套餐到期",
        r"官网\s*[:：]",
        r"不可用请.*更新订阅",
        r"^\s*(remaining|expire|expires|reset|official\s+site)\b",
    )
    return any(re.search(pattern, name, re.I) for pattern in patterns)
    try:
        padded = compact + "=" * (-len(compact) % 4)
        normalized = padded.replace("-", "+").replace("_", "/")
        return base64.b64decode(normalized, validate=False).decode("utf-8", "replace")
    except (ValueError, UnicodeError):
        return None


def _redacted_source(source: str) -> str:
    parsed = urlsplit(source)
    if parsed.scheme in {"http", "https"}:
        return f"{parsed.scheme}://{parsed.hostname}/..."
    return Path(source).name


def _decode_text(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")
