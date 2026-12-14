from __future__ import annotations

import threading
import time
import unittest

from nodescope.benchmark import BenchmarkEngine, BenchmarkError
from nodescope.models import ProxyNode, TestSettings


class FakeRunner:
    def __init__(self, count: int = 1) -> None:
        self.nodes = [
            ProxyNode(
                f"测试节点 {index}",
                "vmess",
                {"name": f"测试节点 {index}", "type": "vmess"},
            )
            for index in range(1, count + 1)
        ]

    def select(self, _name: str, timeout: float = 10.0) -> None:
        pass


class BenchmarkFlowTests(unittest.TestCase):
    def test_http_failure_does_not_prevent_download_speed(self) -> None:
        engine = BenchmarkEngine(
            FakeRunner(),  # type: ignore[arg-type]
            TestSettings(ping_count=1, speed_duration_seconds=1),
            threading.Event(),
            lambda *_args: None,
        )

        def latency(_runner, result, _name: str) -> None:
            result.rtt_avg_ms = 120
            result.rtt_stddev_ms = 5

        def http_failure(_runner, _result) -> None:
            raise BenchmarkError("HTTP 测试失败")

        def download(_runner, result) -> None:
            result.average_mb_s = 8
            result.maximum_mb_s = 10
            result.second_samples = [8.0]
            result.bytes_downloaded = 8_000_000

        engine._measure_latency = latency  # type: ignore[method-assign]
        engine._measure_http_latency = http_failure  # type: ignore[method-assign]
        engine._measure_download_with_fallback = download  # type: ignore[method-assign]
        results = engine.run()

        self.assertEqual(results[0].status, "success")
        self.assertEqual(results[0].average_mb_s, 8)
        self.assertIn("HTTP 延迟", results[0].error)
        self.assertEqual(results[0].metric_errors["http"], "HTTP 测试失败")
        self.assertNotIn("download", results[0].metric_errors)

    def test_download_failure_preserves_latency_metrics_and_marks_download(
        self,
    ) -> None:
        engine = BenchmarkEngine(
            FakeRunner(),  # type: ignore[arg-type]
            TestSettings(ping_count=1, speed_duration_seconds=1),
            threading.Event(),
            lambda *_args: None,
        )

        def latency(_runner, result, _name: str) -> None:
            result.rtt_avg_ms = 88
            result.rtt_stddev_ms = 3

        def http(_runner, result) -> None:
            result.http_latency_ms = 120

        def download(_runner, _result) -> None:
            raise BenchmarkError("下载失败")

        engine._measure_latency = latency  # type: ignore[method-assign]
        engine._measure_http_latency = http  # type: ignore[method-assign]
        engine._measure_download_with_fallback = download  # type: ignore[method-assign]
        results = engine.run()

        self.assertEqual(results[0].status, "failed")
        self.assertEqual(results[0].rtt_avg_ms, 88)
        self.assertEqual(results[0].http_latency_ms, 120)
        self.assertEqual(results[0].metric_errors["download"], "下载失败")
        self.assertNotIn("rtt", results[0].metric_errors)

    def test_emits_progress_after_each_completed_metric(self) -> None:
        events: list[tuple[str, object, object]] = []
        engine = BenchmarkEngine(
            FakeRunner(),  # type: ignore[arg-type]
            TestSettings(ping_count=1, speed_duration_seconds=1),
            threading.Event(),
            lambda event, result, _summary: events.append(
                (
                    event,
                    result.rtt_avg_ms,
                    result.http_latency_ms,
                )
            ),
        )

        def latency(_runner, result, _name: str) -> None:
            result.rtt_avg_ms = 90
            result.rtt_stddev_ms = 4

        def http(_runner, result) -> None:
            result.http_latency_ms = 130

        def download(_runner, result) -> None:
            result.average_mb_s = 5
            result.maximum_mb_s = 6
            result.second_samples = [5.0]
            result.bytes_downloaded = 5_000_000

        engine._measure_latency = latency  # type: ignore[method-assign]
        engine._measure_http_latency = http  # type: ignore[method-assign]
        engine._measure_download_with_fallback = download  # type: ignore[method-assign]
        engine.run()

        progress = [event for event in events if event[0] == "node_progress"]
        self.assertEqual(progress[:2], [("node_progress", 90, None), ("node_progress", 90, 130)])
        self.assertEqual(events[-2][0], "node_finished")
        self.assertEqual(events[-1][0], "run_finished")

    def test_runs_three_nodes_in_parallel(self) -> None:
        runners = [FakeRunner(6) for _ in range(3)]
        engine = BenchmarkEngine(
            runners,  # type: ignore[arg-type]
            TestSettings(ping_count=1, speed_duration_seconds=1),
            threading.Event(),
            lambda *_args: None,
        )
        lock = threading.Lock()
        active = 0
        maximum_active = 0

        def latency(_runner, result, _name: str) -> None:
            nonlocal active, maximum_active
            with lock:
                active += 1
                maximum_active = max(maximum_active, active)
            time.sleep(0.08)
            result.rtt_avg_ms = 100
            result.rtt_stddev_ms = 2

        def http(_runner, result) -> None:
            result.http_latency_ms = 150

        def download(_runner, result) -> None:
            result.average_mb_s = 5
            result.maximum_mb_s = 6
            result.second_samples = [5.0]
            result.bytes_downloaded = 5_000_000
            nonlocal active
            with lock:
                active -= 1

        engine._measure_latency = latency  # type: ignore[method-assign]
        engine._measure_http_latency = http  # type: ignore[method-assign]
        engine._measure_download_with_fallback = download  # type: ignore[method-assign]
        results = engine.run()

        self.assertEqual(len(results), 6)
        self.assertEqual(maximum_active, 3)
        self.assertEqual(engine.summary.completed_nodes, 6)

    def test_faster_defaults(self) -> None:
        settings = TestSettings()
        self.assertEqual(settings.ping_count, 3)
        self.assertEqual(settings.speed_duration_seconds, 4)
        self.assertEqual(settings.timeout_seconds, 3)
        self.assertEqual(settings.parallel_nodes, 3)
        self.assertEqual(settings.speed_cap_mb, 32)


if __name__ == "__main__":
    unittest.main()
