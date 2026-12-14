from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from nodescope.exporters import export_csv, export_json
from nodescope.models import NodeResult, RunSummary, TestSettings


class ModelExportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(
            prefix="nodescope-export-", dir=Path(__file__).parent
        )
        self.root = Path(self.temp.name)
        self.settings = TestSettings()
        self.results = [
            NodeResult(
                index=1,
                name='香港, "家宽"',
                type="ss",
                status="success",
                rtt_avg_ms=42.123,
                rtt_stddev_ms=4.2,
                http_latency_ms=150.2,
                average_mb_s=12.345,
                maximum_mb_s=14.5,
                second_samples=[10.0, 12.0, 14.5],
                bytes_downloaded=2_500_000,
                metric_errors={"http": "连接超时"},
            ),
            NodeResult(
                index=2,
                name="失效节点",
                type="trojan",
                status="failed",
                error="连接超时",
            ),
        ]
        self.summary = RunSummary(
            elapsed_seconds=12.5,
            total_bytes=2_500_000,
            completed_nodes=2,
            total_nodes=2,
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_settings_validation(self) -> None:
        self.settings.validate()
        bad = TestSettings(speed_url="not-a-url")
        with self.assertRaises(ValueError):
            bad.validate()

    def test_csv_export_escapes_special_characters(self) -> None:
        path = self.root / "results.csv"
        export_csv(path, self.results, self.summary, self.settings)
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(rows[0]["节点名称"], '香港, "家宽"')
        self.assertEqual(rows[0]["UDP类型"], "未测试")
        self.assertEqual(rows[0]["每秒速度_MB_s"], "10.00 12.00 14.50")
        self.assertEqual(json.loads(rows[0]["分项错误"]), {"http": "连接超时"})

    def test_json_export_has_metadata_and_no_secret_fields(self) -> None:
        path = self.root / "results.json"
        export_json(path, self.results, self.summary, self.settings)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["results"][0]["平均速度_MB_s"], 12.345)
        self.assertEqual(data["results"][0]["分项错误"], {"http": "连接超时"})
        self.assertEqual(data["results"][1]["错误"], "连接超时")
        self.assertNotIn("password", path.read_text(encoding="utf-8"))

    def test_result_export_does_not_include_proxy_config(self) -> None:
        exported = self.results[0].export_dict()
        self.assertNotIn("server", exported)
        self.assertNotIn("password", exported)


if __name__ == "__main__":
    unittest.main()
