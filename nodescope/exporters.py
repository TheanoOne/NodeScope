from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path

from . import APP_NAME, __version__
from .models import NodeResult, RunSummary, TestSettings


def export_csv(
    path: Path,
    results: list[NodeResult],
    summary: RunSummary,
    settings: TestSettings,
) -> None:
    fieldnames = list(results[0].export_dict()) if results else []
    if not fieldnames:
        raise ValueError("没有可导出的测试结果。")
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for result in results:
            row = result.export_dict()
            row["每秒速度_MB_s"] = " ".join(
                f"{value:.2f}" for value in result.second_samples
            )
            row["分项错误"] = json.dumps(
                row["分项错误"],
                ensure_ascii=False,
                sort_keys=True,
            )
            writer.writerow(row)
        writer.writerow({})
        writer.writerow({"序号": "测试耗时(秒)", "节点名称": f"{summary.elapsed_seconds:.2f}"})
        writer.writerow(
            {"序号": "累计流量(bytes)", "节点名称": summary.total_bytes}
        )
        writer.writerow(
            {"序号": "测速地址", "节点名称": settings.speed_url}
        )


def export_json(
    path: Path,
    results: list[NodeResult],
    summary: RunSummary,
    settings: TestSettings,
) -> None:
    data = {
        "application": APP_NAME,
        "version": __version__,
        "exported_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "settings": {
            "ping_count": settings.ping_count,
            "timeout_seconds": settings.timeout_seconds,
            "speed_duration_seconds": settings.speed_duration_seconds,
            "speed_cap_mb": settings.speed_cap_mb,
            "latency_url": settings.latency_url,
            "speed_url": settings.speed_url,
            "name_filter": settings.name_filter,
            "parallel_nodes": settings.parallel_nodes,
        },
        "summary": {
            "elapsed_seconds": round(summary.elapsed_seconds, 3),
            "total_bytes": summary.total_bytes,
            "completed_nodes": summary.completed_nodes,
            "total_nodes": summary.total_nodes,
        },
        "results": [result.export_dict() for result in results],
    }
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def format_bytes(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1000 or unit == "GB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.2f} {unit}"
        value /= 1000
    return f"{value:.2f} GB"


def format_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    minutes, secs = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"
