from __future__ import annotations

import tkinter as tk
import unittest
from types import SimpleNamespace

from nodescope.models import NodeResult
from nodescope.ui import ResultTable, _compact_speed_samples


class ResultSortingTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk unavailable: {exc}")
        self.root.withdraw()
        self.table = ResultTable(
            self.root,
            on_sort=lambda _key: None,
            on_select=lambda _result: None,
        )
        self.table.pack()
        self.results = [
            NodeResult(
                index=1,
                name="较慢节点",
                type="vmess",
                status="success",
                http_latency_ms=260,
                average_mb_s=30,
            ),
            NodeResult(
                index=2,
                name="最快节点",
                type="trojan",
                status="success",
                http_latency_ms=80,
                average_mb_s=8,
            ),
            NodeResult(
                index=3,
                name="缺少延迟",
                type="ss",
                status="success",
                average_mb_s=20,
            ),
            NodeResult(
                index=4,
                name="失效节点",
                type="vmess",
                status="failed",
                error="连接超时",
            ),
        ]
        self.table.set_results(self.results)

    def tearDown(self) -> None:
        if getattr(self, "root", None) is not None:
            self.root.destroy()

    def test_default_sort_is_http_latency_ascending(self) -> None:
        self.assertEqual(self.table.sort_key, "http_latency")
        self.assertFalse(self.table.sort_desc)
        self.assertEqual(
            [result.name for result in self.table.sorted_results()],
            ["最快节点", "较慢节点", "缺少延迟", "失效节点"],
        )

    def test_http_column_starts_ascending_when_selected_again(self) -> None:
        self.table._header_clicked(SimpleNamespace(x=700, y=10))
        self.assertEqual(self.table.sort_key, "average")
        self.assertTrue(self.table.sort_desc)

        self.table._header_clicked(SimpleNamespace(x=600, y=10))
        self.assertEqual(self.table.sort_key, "http_latency")
        self.assertFalse(self.table.sort_desc)

    def test_long_series_is_compacted_without_dropping_peaks(self) -> None:
        samples = [float(index) for index in range(96)]
        compacted = _compact_speed_samples(samples)
        self.assertEqual(len(compacted), 48)
        self.assertEqual(compacted[0], 1.0)
        self.assertEqual(compacted[-1], 95.0)


if __name__ == "__main__":
    unittest.main()
