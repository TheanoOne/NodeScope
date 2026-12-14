from __future__ import annotations

import copy
import os
import re
import socket
import ssl
import statistics
import subprocess
import threading
import time
from collections.abc import Callable

from .mihomo import MihomoError, MihomoRunner
from .models import FALLBACK_SPEED_URL, NodeResult, RunSummary, TestSettings
from .network import CurlError, creation_flags, curl_ssl_args, find_curl


class BenchmarkCancelled(Exception):
    pass


class BenchmarkError(Exception):
    pass


EventCallback = Callable[[str, NodeResult, RunSummary], None]
SPEED_SAMPLE_INTERVAL_SECONDS = 0.25
_PARTIAL_SAMPLE_MIN_SECONDS = 0.2


class _SpeedSampleCollector:
    """把流式读取的字节数换算为固定时间窗口内的 MB/s 样本。"""

    def __init__(
        self,
        started_at: float,
        interval_seconds: float = SPEED_SAMPLE_INTERVAL_SECONDS,
    ) -> None:
        self.started_at = started_at
        self.interval_seconds = interval_seconds
        self.last_mark = started_at
        self.window_start = started_at
        self.window_bytes = 0
        self.samples: list[float] = []

    def add(self, byte_count: int, now: float) -> None:
        self.window_bytes += byte_count
        while now >= self.last_mark + self.interval_seconds:
            mark = self.last_mark + self.interval_seconds
            duration = max(mark - self.window_start, 0.001)
            self.samples.append(self.window_bytes / 1_000_000 / duration)
            self.window_start = mark
            self.last_mark = mark
            self.window_bytes = 0

    def finish(self, now: float) -> list[float]:
        partial_duration = max(now - self.window_start, 0.001)
        if partial_duration >= _PARTIAL_SAMPLE_MIN_SECONDS and self.window_bytes:
            self.samples.append(
                self.window_bytes / 1_000_000 / partial_duration
            )
        return self.samples


class BenchmarkEngine:
    def __init__(
        self,
        runner: MihomoRunner | list[MihomoRunner],
        settings: TestSettings,
        cancel_event: threading.Event,
        callback: EventCallback,
    ) -> None:
        settings.validate()
        self.runners = runner if isinstance(runner, list) else [runner]
        if not self.runners:
            raise ValueError("至少需要一个 Mihomo 测试核心。")
        self.runner = self.runners[0]
        self.settings = settings
        self.cancel_event = cancel_event
        self.callback = callback
        self._jobs_lock = threading.Lock()
        self._summary_lock = threading.Lock()
        self._filter = re.compile(settings.name_filter, re.I) if settings.name_filter else None
        eligible_nodes = [
            node
            for node in self.runner.nodes
            if self._filter is None or self._filter.search(node.name)
        ]
        self.eligible_names = {node.name for node in eligible_nodes}
        self.summary = RunSummary(total_nodes=len(eligible_nodes))

    def run(self) -> list[NodeResult]:
        started = time.monotonic()
        jobs = [
            (index, node)
            for index, node in enumerate(self.runner.nodes, start=1)
            if node.name in self.eligible_names
        ]
        cursor = 0
        results_by_index: dict[int, NodeResult] = {}
        worker_errors: list[str] = []

        def next_job() -> tuple[int, object] | None:
            nonlocal cursor
            with self._jobs_lock:
                if cursor >= len(jobs):
                    return None
                job = jobs[cursor]
                cursor += 1
                return job

        def worker(runner: MihomoRunner) -> None:
            while True:
                self._check_cancel()
                job = next_job()
                if job is None:
                    return
                original_index, node = job
                result = NodeResult(index=original_index, name=node.name, type=node.type)
                result.status = "testing"
                self._emit("node_started", result)
                try:
                    runner.select(node.name, timeout=self.settings.timeout_seconds)
                    time.sleep(0.08)
                    try:
                        self._measure_latency(runner, result, node.name)
                    except Exception as exc:
                        result.metric_errors["rtt"] = _friendly_error(exc)
                        self._emit("node_progress", result)
                        raise
                    self._emit("node_progress", result)
                    errors: list[str] = []
                    try:
                        self._measure_http_latency(runner, result)
                    except Exception as exc:
                        detail = _friendly_error(exc).removeprefix(
                            "HTTP 延迟测试失败："
                        )
                        result.metric_errors["http"] = detail
                        errors.append(f"HTTP 延迟：{detail}")
                    self._emit("node_progress", result)
                    try:
                        self._measure_download_with_fallback(runner, result)
                    except Exception as exc:
                        detail = _friendly_error(exc)
                        result.metric_errors["download"] = detail
                        errors.append(f"下载测速：{detail}")
                        self._emit("node_progress", result)
                    result.error = "；".join(errors)
                    if result.average_mb_s is None:
                        raise BenchmarkError(result.error or "下载测速失败")
                    result.status = "success"
                except BenchmarkCancelled:
                    result.status = "cancelled"
                    result.error = "用户取消"
                    self._emit("node_finished", result)
                    return
                except Exception as exc:
                    result.status = "failed"
                    result.error = _friendly_error(exc)
                    if not result.metric_errors:
                        result.metric_errors["rtt"] = result.error
                    self._emit("node_progress", result)
                with self._summary_lock:
                    self.summary.completed_nodes += 1
                    self.summary.total_bytes += result.bytes_downloaded
                    self.summary.elapsed_seconds = time.monotonic() - started
                    results_by_index[original_index] = result
                self._emit("node_finished", result)

        active_runners = self.runners[: max(1, min(len(self.runners), len(jobs)))]
        threads: list[threading.Thread] = []
        for index, runner in enumerate(active_runners, start=1):
            thread = threading.Thread(
                target=_capture_worker_error,
                args=(worker, runner, worker_errors),
                daemon=True,
                name=f"node-benchmark-{index}",
            )
            threads.append(thread)
            thread.start()
        for thread in threads:
            thread.join()

        with self._summary_lock:
            self.summary.elapsed_seconds = time.monotonic() - started
            final_summary = copy.deepcopy(self.summary)
        results = [results_by_index[key] for key in sorted(results_by_index)]
        self.callback(
            "run_finished",
            copy.deepcopy(results[-1] if results else NodeResult(0, "", "")),
            final_summary,
        )
        if worker_errors:
            raise BenchmarkError("；".join(worker_errors))
        if self.cancel_event.is_set():
            raise BenchmarkCancelled()
        return results

    def _measure_latency(
        self, runner: MihomoRunner, result: NodeResult, node_name: str
    ) -> None:
        samples: list[float] = []
        errors: list[str] = []
        consecutive_failures = 0
        for attempt in range(self.settings.ping_count):
            self._check_cancel()
            try:
                samples.append(
                    runner.measure_node_delay(
                        node_name,
                        self.settings.latency_url,
                        self.settings.timeout_seconds,
                    )
                )
                consecutive_failures = 0
            except (OSError, BenchmarkError, MihomoError) as exc:
                errors.append(str(exc))
                consecutive_failures += 1
                if consecutive_failures >= 2:
                    break
            if attempt + 1 < self.settings.ping_count:
                self._cancelable_sleep(self.settings.ping_interval_seconds)
        if not samples:
            detail = errors[-1] if errors else "连接失败"
            raise BenchmarkError(f"延迟测试失败：{detail}")
        result.rtt_avg_ms = statistics.fmean(samples)
        result.rtt_stddev_ms = statistics.pstdev(samples)

    def _measure_http_latency(
        self, runner: MihomoRunner, result: NodeResult
    ) -> None:
        self._check_cancel()
        command = [
            find_curl(),
            "--silent",
            "--show-error",
            "--location",
            "--output",
            os.devnull,
            "--write-out",
            "%{http_code} %{time_starttransfer}",
            "--max-time",
            str(self.settings.timeout_seconds),
            "--connect-timeout",
            str(self.settings.timeout_seconds),
            "--proxy",
            f"http://{runner.proxy_address}",
            "--noproxy",
            "",
            "--user-agent",
            "NodeScope/1.0",
            *curl_ssl_args(),
            self.settings.latency_url,
        ]
        try:
            process = subprocess.run(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=self.settings.timeout_seconds + 3,
                creationflags=creation_flags(),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired, CurlError) as exc:
            raise BenchmarkError(f"HTTP 延迟测试失败：{_friendly_error(exc)}") from exc
        if process.returncode != 0:
            message = process.stderr.decode("utf-8", "replace").strip()
            raise BenchmarkError(
                f"HTTP 延迟测试失败：{message or f'curl 退出代码 {process.returncode}'}"
            )
        fields = process.stdout.decode("ascii", "replace").strip().split()
        if len(fields) != 2:
            raise BenchmarkError("HTTP 延迟测试失败：curl 返回格式无效。")
        try:
            status = int(fields[0])
            transfer_seconds = float(fields[1])
        except ValueError as exc:
            raise BenchmarkError("HTTP 延迟测试失败：curl 返回格式无效。") from exc
        if not 200 <= status < 400:
            raise BenchmarkError(f"HTTP 延迟测试失败：HTTP {status}")
        result.http_latency_ms = transfer_seconds * 1000

    def _measure_download_with_fallback(
        self, runner: MihomoRunner, result: NodeResult
    ) -> None:
        urls = [self.settings.speed_url]
        if FALLBACK_SPEED_URL != self.settings.speed_url:
            urls.append(FALLBACK_SPEED_URL)
        failures: list[str] = []
        for url in urls:
            if self.cancel_event.is_set():
                raise BenchmarkCancelled()
            try:
                self._measure_download(runner, result, url)
                if failures:
                    result.error = "；".join(failures + [f"已改用备用测速地址成功"])
                return
            except BenchmarkCancelled:
                raise
            except Exception as exc:
                failures.append(f"{_safe_url_label(url)}：{_friendly_error(exc)}")
        raise BenchmarkError("；".join(failures))

    def _measure_download(
        self, runner: MihomoRunner, result: NodeResult, url: str
    ) -> None:
        self._check_cancel()
        started = time.perf_counter()
        collector = _SpeedSampleCollector(started)
        total_bytes = 0
        result.average_mb_s = None
        result.maximum_mb_s = None
        result.second_samples = []
        result.bytes_downloaded = 0

        command = [
            find_curl(),
            "--silent",
            "--show-error",
            "--location",
            "--output",
            "-",
            "--max-time",
            str(self.settings.speed_duration_seconds + 0.25),
            "--connect-timeout",
            str(self.settings.timeout_seconds),
            "--proxy",
            f"http://{runner.proxy_address}",
            "--noproxy",
            "",
            "--user-agent",
            "NodeScope/1.0",
            *curl_ssl_args(),
            url,
        ]
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=creation_flags(),
            )
        except (OSError, CurlError) as exc:
            raise BenchmarkError(f"下载测速启动失败：{_friendly_error(exc)}") from exc

        try:
            read = getattr(process.stdout, "read1", process.stdout.read)
            while True:
                self._check_cancel()
                elapsed = time.perf_counter() - started
                if (
                    elapsed >= self.settings.speed_duration_seconds
                    or total_bytes >= self.settings.speed_cap_bytes
                ):
                    break
                try:
                    chunk = read(64 * 1024)
                except OSError as exc:
                    if total_bytes == 0:
                        raise BenchmarkError(
                            f"下载测速读取失败：{_friendly_error(exc)}"
                        ) from exc
                    break
                if not chunk:
                    break
                total_bytes += len(chunk)
                sample_count = len(collector.samples)
                collector.add(len(chunk), time.perf_counter())
                if len(collector.samples) > sample_count:
                    live_elapsed = max(time.perf_counter() - started, 0.001)
                    result.bytes_downloaded = total_bytes
                    result.second_samples = list(collector.samples)
                    result.average_mb_s = (
                        total_bytes / 1_000_000 / live_elapsed
                    )
                    result.maximum_mb_s = max(collector.samples)
                    self._emit("node_progress", result)
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)

        stderr_text = ""
        if process.stderr is not None:
            stderr_text = process.stderr.read().decode("utf-8", "replace").strip()
            process.stderr.close()
        if process.stdout is not None:
            process.stdout.close()

        elapsed = max(time.perf_counter() - started, 0.001)
        samples = collector.finish(time.perf_counter())

        result.bytes_downloaded = total_bytes
        if total_bytes == 0:
            detail = stderr_text or f"curl 退出代码 {process.returncode}"
            raise BenchmarkError(f"下载测速没有收到任何数据：{detail}")
        result.average_mb_s = total_bytes / 1_000_000 / elapsed
        result.maximum_mb_s = max(samples) if samples else result.average_mb_s
        result.second_samples = samples

    def _emit(self, event: str, result: NodeResult) -> None:
        with self._summary_lock:
            summary = copy.deepcopy(self.summary)
        self.callback(event, copy.deepcopy(result), summary)

    def _check_cancel(self) -> None:
        if self.cancel_event.is_set():
            raise BenchmarkCancelled()

    def _cancelable_sleep(self, seconds: float) -> None:
        if seconds <= 0:
            return
        if self.cancel_event.wait(seconds):
            raise BenchmarkCancelled()


def _friendly_error(exc: BaseException) -> str:
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "连接超时"
    if isinstance(exc, ssl.SSLError):
        return f"TLS 错误：{exc}"
    message = str(exc).strip()
    return message[:300] if message else exc.__class__.__name__


def _safe_url_label(url: str) -> str:
    host = url.split("://", 1)[-1].split("/", 1)[0]
    return host[:80]


def _capture_worker_error(
    worker: Callable[[MihomoRunner], None],
    runner: MihomoRunner,
    errors: list[str],
) -> None:
    try:
        worker(runner)
    except BenchmarkCancelled:
        pass
    except Exception as exc:
        errors.append(_friendly_error(exc))
