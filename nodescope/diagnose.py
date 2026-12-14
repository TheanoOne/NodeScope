from __future__ import annotations

import argparse
import json
import threading
import time
import traceback
from pathlib import Path

from . import __version__
from .benchmark import BenchmarkEngine
from .config_loader import load_config
from .mihomo import MihomoRunner
from .models import NodeResult, TestSettings


def run_diagnose(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="NodeScope --diagnose")
    parser.add_argument("--config", required=True)
    parser.add_argument("--node", default="")
    parser.add_argument("--output", required=True)
    parser.add_argument("--timeout", type=float, default=4.0)
    parser.add_argument("--speed-seconds", type=float, default=2.0)
    args = parser.parse_args(argv)

    report: dict[str, object] = {
        "version": __version__,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    runner: MihomoRunner | None = None
    try:
        config = load_config(args.config)
        if not config.nodes:
            raise RuntimeError("配置中没有节点。")
        node = next(
            (
                candidate
                for candidate in config.nodes
                if args.node and args.node.lower() in candidate.name.lower()
            ),
            config.nodes[0],
        )
        settings = TestSettings(
            ping_count=1,
            ping_interval_seconds=0,
            timeout_seconds=args.timeout,
            speed_duration_seconds=max(1.0, args.speed_seconds),
            speed_cap_mb=32,
            parallel_nodes=1,
        )
        result = NodeResult(index=1, name=node.name, type=node.type)
        runner = MihomoRunner([node], timeout=15)
        runner.start()
        engine = BenchmarkEngine(
            runner, settings, threading.Event(), lambda *_args: None
        )
        runner.select(node.name, timeout=settings.timeout_seconds)
        steps: dict[str, object] = {}
        try:
            engine._measure_latency(runner, result, node.name)
            steps["latency"] = {
                "ok": True,
                "rtt_avg_ms": result.rtt_avg_ms,
                "rtt_stddev_ms": result.rtt_stddev_ms,
            }
        except Exception:
            steps["latency"] = {"ok": False, "traceback": traceback.format_exc()}
        try:
            engine._measure_http_latency(runner, result)
            steps["http"] = {
                "ok": True,
                "latency_ms": result.http_latency_ms,
            }
        except Exception:
            steps["http"] = {"ok": False, "traceback": traceback.format_exc()}
        try:
            engine._measure_download_with_fallback(runner, result)
            steps["download"] = {
                "ok": True,
                "average_mb_s": result.average_mb_s,
                "maximum_mb_s": result.maximum_mb_s,
                "bytes": result.bytes_downloaded,
            }
        except Exception:
            steps["download"] = {"ok": False, "traceback": traceback.format_exc()}
        report.update(
            {
                "ok": all(
                    bool(value.get("ok"))
                    for value in steps.values()
                    if isinstance(value, dict)
                ),
                "node": node.name,
                "steps": steps,
            }
        )
    except Exception:
        report.update({"ok": False, "fatal": traceback.format_exc()})
    finally:
        if runner is not None:
            runner.close()

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return 0 if report.get("ok") else 2
