from __future__ import annotations

import select
import socket
import socketserver
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from nodescope.benchmark import BenchmarkEngine
from nodescope.mihomo import MihomoRunner, find_mihomo_binary
from nodescope.models import ProxyNode, TestSettings


def _relay(left: socket.socket, right: socket.socket) -> None:
    peers = {left: right, right: left}
    try:
        while True:
            readable, _, errors = select.select([left, right], [], [left, right], 1.0)
            if errors:
                return
            if not readable:
                continue
            for source in readable:
                try:
                    data = source.recv(65536)
                except OSError:
                    return
                if not data:
                    return
                try:
                    peers[source].sendall(data)
                except (ConnectionAbortedError, ConnectionResetError, OSError):
                    return
    finally:
        try:
            left.close()
        except OSError:
            pass
        try:
            right.close()
        except OSError:
            pass


class TargetHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(200_000_000))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        chunk = b"N" * 65536
        deadline = time.monotonic() + 8
        try:
            while time.monotonic() < deadline:
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def log_message(self, _format: str, *_args: object) -> None:
        pass


class ProxyHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        request_line = self.rfile.readline(65536).decode("latin-1").strip()
        if not request_line:
            return
        parts = request_line.split()
        if len(parts) != 3:
            return
        method, target, _version = parts
        headers: list[tuple[str, str]] = []
        while True:
            line = self.rfile.readline(65536)
            if line in {b"\r\n", b"\n", b""}:
                break
            text = line.decode("latin-1").rstrip("\r\n")
            if ":" in text:
                key, value = text.split(":", 1)
                headers.append((key.strip(), value.strip()))

        if method.upper() == "CONNECT":
            try:
                host, port_text = target.rsplit(":", 1)
                upstream = socket.create_connection(
                    (host.strip("[]"), int(port_text)), timeout=4
                )
            except (OSError, ValueError):
                self.wfile.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                return
            self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            self.wfile.flush()
            _relay(self.connection, upstream)
            return

        parsed = urlsplit(target)
        if not parsed.hostname:
            self.wfile.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            return
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        try:
            upstream = socket.create_connection((parsed.hostname, port), timeout=4)
        except OSError:
            self.wfile.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            return
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        request = [f"{method} {path} HTTP/1.1"]
        request.extend(f"{key}: {value}" for key, value in headers)
        upstream.sendall(("\r\n".join(request) + "\r\n\r\n").encode("latin-1"))
        _relay(self.connection, upstream)


class ThreadingServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class MihomoIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        try:
            find_mihomo_binary()
        except Exception as exc:
            raise unittest.SkipTest(f"Mihomo unavailable: {exc}") from exc

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(
            prefix="nodescope-integration-", dir=Path(__file__).parent
        )
        self.target = ThreadingHTTPServer(("127.0.0.1", 0), TargetHandler)
        self.target_thread = threading.Thread(
            target=self.target.serve_forever, daemon=True
        )
        self.target_thread.start()
        self.proxy = ThreadingServer(("127.0.0.1", 0), ProxyHandler)
        self.proxy_thread = threading.Thread(
            target=self.proxy.serve_forever, daemon=True
        )
        self.proxy_thread.start()

    def tearDown(self) -> None:
        self.proxy.shutdown()
        self.proxy.server_close()
        self.target.shutdown()
        self.target.server_close()
        self.temp.cleanup()

    def test_mihomo_http_proxy_node_end_to_end(self) -> None:
        target_port = self.target.server_address[1]
        proxy_port = self.proxy.server_address[1]
        node = ProxyNode(
            name="本地模拟节点",
            type="http",
            config={
                "name": "本地模拟节点",
                "type": "http",
                "server": "127.0.0.1",
                "port": proxy_port,
            },
        )
        settings = TestSettings(
            ping_count=2,
            ping_interval_seconds=0,
            timeout_seconds=3,
            speed_duration_seconds=1.2,
            speed_cap_mb=20,
            latency_url=f"http://127.0.0.1:{target_port}/test.bin",
            speed_url=f"http://127.0.0.1:{target_port}/test.bin",
        )
        cancel = threading.Event()
        events: list[str] = []

        def callback(event: str, _result: object, _summary: object) -> None:
            events.append(event)

        with MihomoRunner([node]) as runner:
            self.assertIsNotNone(runner.process)
            self.assertIsNotNone(runner.temp_dir)
            engine = BenchmarkEngine(runner, settings, cancel, callback)
            results = engine.run()

        self.assertIsNone(runner.process)
        self.assertIsNone(runner.temp_dir)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].status, "success", results[0].error)
        self.assertIsNotNone(results[0].rtt_avg_ms)
        self.assertIsNotNone(results[0].http_latency_ms)
        self.assertGreater(results[0].average_mb_s or 0, 0)
        self.assertGreater(results[0].bytes_downloaded, 0)
        self.assertIn("node_finished", events)
        self.assertIn("run_finished", events)

    def test_failed_node_is_reported_without_crashing_run(self) -> None:
        node = ProxyNode(
            name="不可用节点",
            type="http",
            config={
                "name": "不可用节点",
                "type": "http",
                "server": "192.0.2.1",
                "port": 9,
            },
        )
        settings = TestSettings(
            ping_count=1,
            ping_interval_seconds=0,
            timeout_seconds=1,
            speed_duration_seconds=1,
            speed_cap_mb=1,
            latency_url="https://example.com/",
            speed_url="https://example.com/",
        )

        with MihomoRunner([node]) as runner:
            engine = BenchmarkEngine(
                runner, settings, threading.Event(), lambda *_args: None
            )
            results = engine.run()

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].status, "failed")
        self.assertTrue(results[0].error)

    def test_three_mihomo_runners_execute_in_parallel(self) -> None:
        target_port = self.target.server_address[1]
        proxy_port = self.proxy.server_address[1]
        nodes = [
            ProxyNode(
                name=f"并行模拟节点 {index}",
                type="http",
                config={
                    "name": f"并行模拟节点 {index}",
                    "type": "http",
                    "server": "127.0.0.1",
                    "port": proxy_port,
                },
            )
            for index in range(1, 4)
        ]
        settings = TestSettings(
            ping_count=1,
            ping_interval_seconds=0,
            timeout_seconds=3,
            speed_duration_seconds=1.0,
            speed_cap_mb=20,
            latency_url=f"http://127.0.0.1:{target_port}/test.bin",
            speed_url=f"http://127.0.0.1:{target_port}/test.bin",
            parallel_nodes=3,
        )
        with (
            MihomoRunner(nodes) as runner1,
            MihomoRunner(nodes) as runner2,
            MihomoRunner(nodes) as runner3,
        ):
            engine = BenchmarkEngine(
                [runner1, runner2, runner3],
                settings,
                threading.Event(),
                lambda *_args: None,
            )
            results = engine.run()

        self.assertEqual(len(results), 3)
        self.assertTrue(all(result.status == "success" for result in results))


if __name__ == "__main__":
    unittest.main()
