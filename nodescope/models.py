from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any
from urllib.parse import urlsplit


DEFAULT_SPEED_URL = (
    "https://dl.google.com/chrome/mac/universal/stable/GGRO/googlechrome.dmg"
)
DEFAULT_LATENCY_URL = "https://www.gstatic.com/generate_204"
FALLBACK_SPEED_URL = "https://proof.ovh.net/files/100Mb.dat"


@dataclass(slots=True)
class ProxyNode:
    """A proxy definition that can be passed back to Mihomo."""

    name: str
    type: str
    config: dict[str, Any]


@dataclass(slots=True)
class LoadedConfig:
    nodes: list[ProxyNode]
    source_label: str
    source_path: str | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass(slots=True)
class TestSettings:
    ping_count: int = 3
    ping_interval_seconds: float = 0.15
    timeout_seconds: float = 3.0
    speed_duration_seconds: float = 4.0
    speed_cap_mb: int = 32
    latency_url: str = DEFAULT_LATENCY_URL
    speed_url: str = DEFAULT_SPEED_URL
    name_filter: str = ""
    parallel_nodes: int = 3

    @property
    def speed_cap_bytes(self) -> int:
        return self.speed_cap_mb * 1_000_000

    def validate(self) -> None:
        if not 1 <= self.ping_count <= 50:
            raise ValueError("延迟采样次数必须在 1 到 50 之间。")
        if not 0 <= self.ping_interval_seconds <= 5:
            raise ValueError("采样间隔必须在 0 到 5 秒之间。")
        if not 0.5 <= self.timeout_seconds <= 30:
            raise ValueError("超时时间必须在 0.5 到 30 秒之间。")
        if not 1 <= self.speed_duration_seconds <= 120:
            raise ValueError("下载测速时长必须在 1 到 120 秒之间。")
        if not 1 <= self.speed_cap_mb <= 2048:
            raise ValueError("单节点流量上限必须在 1 到 2048 MB 之间。")
        if not 1 <= self.parallel_nodes <= 8:
            raise ValueError("并行节点数必须在 1 到 8 之间。")
        for label, value in (
            ("延迟测试地址", self.latency_url),
            ("下载测速地址", self.speed_url),
        ):
            parsed = urlsplit(value)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise ValueError(f"{label}必须是完整的 HTTP(S) URL。")
        if self.name_filter:
            try:
                re.compile(self.name_filter)
            except re.error as exc:
                raise ValueError(f"节点名称过滤表达式无效：{exc}") from exc


@dataclass(slots=True)
class NodeResult:
    index: int
    name: str
    type: str
    status: str = "pending"
    rtt_avg_ms: float | None = None
    rtt_stddev_ms: float | None = None
    http_latency_ms: float | None = None
    average_mb_s: float | None = None
    maximum_mb_s: float | None = None
    second_samples: list[float] = field(default_factory=list)
    bytes_downloaded: int = 0
    error: str = ""
    metric_errors: dict[str, str] = field(default_factory=dict)

    @property
    def succeeded(self) -> bool:
        return self.status == "success"

    def export_dict(self) -> dict[str, Any]:
        return {
            "序号": self.index,
            "节点名称": self.name,
            "类型": self.type,
            "状态": {
                "pending": "等待",
                "testing": "测试中",
                "success": "成功",
                "failed": "失败",
                "cancelled": "已取消",
            }.get(self.status, self.status),
            "延迟RTT_ms": _round(self.rtt_avg_ms, 2),
            "RTT标准差_ms": _round(self.rtt_stddev_ms, 2),
            "HTTP延迟_ms": _round(self.http_latency_ms, 2),
            "平均速度_MB_s": _round(self.average_mb_s, 3),
            "最大速度_MB_s": _round(self.maximum_mb_s, 3),
            "每秒速度_MB_s": [_round(value, 3) for value in self.second_samples],
            "消耗流量_bytes": self.bytes_downloaded,
            "UDP类型": "未测试",
            "分项错误": dict(self.metric_errors),
            "错误": self.error,
        }


@dataclass(slots=True)
class RunSummary:
    elapsed_seconds: float = 0.0
    total_bytes: int = 0
    completed_nodes: int = 0
    total_nodes: int = 0


def _round(value: float | None, digits: int) -> float | None:
    return round(value, digits) if value is not None else None
