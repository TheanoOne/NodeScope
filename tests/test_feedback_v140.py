from __future__ import annotations

import unittest
from pathlib import Path


class FeedbackV140Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        root = Path(__file__).resolve().parent.parent / "web"
        cls.html = (root / "index.html").read_text(encoding="utf-8")
        cls.css = (root / "style.css").read_text(encoding="utf-8")
        cls.script = (root / "app.js").read_text(encoding="utf-8")

    def test_initial_run_buttons_disabled(self) -> None:
        self.assertIn(
            'id="btn-start" class="btn primary" disabled',
            self.html,
        )
        self.assertIn(
            'id="btn-stop" class="btn danger" disabled',
            self.html,
        )
        self.assertIn(".btn.primary:disabled", self.css)
        self.assertIn(".btn.danger:disabled", self.css)

    def test_running_rows_keep_original_order_and_show_status(self) -> None:
        self.assertIn("speed_cap_mb: 32,", self.script)
        self.assertIn("if (state.busy) {", self.script)
        self.assertIn("row-testing", self.script)
        self.assertIn("row-pending", self.script)
        self.assertIn("node-status-badge testing", self.script)
        self.assertIn(".node-status-badge.testing", self.css)
        self.assertNotIn("active * 0.5", self.script)

    def test_progress_bar_counts_only_finished_nodes(self) -> None:
        start = self.script.index("function updateSummary()")
        end = self.script.index("function ", start + 20)
        body = self.script[start:end]
        progress_calculation = body[: body.index('$("#progress-label")')]

        self.assertIn("const completed = Number(summary.completed_nodes || 0);", body)
        self.assertIn("(completed / total) * 100", body)
        self.assertNotIn("workDone", progress_calculation)
        self.assertNotIn("activeNodes", progress_calculation)
        self.assertNotIn("0.5", progress_calculation)

    def test_partial_metrics_and_failures_have_distinct_rendering(self) -> None:
        self.assertIn('event.type === "node_progress"', self.script)
        self.assertIn("function metricNumberCell", self.script)
        self.assertIn('cell("失败"', self.script)
        self.assertIn(".metric-failed", self.css)

    def test_bridge_initialization_and_client_logging_are_guarded(self) -> None:
        self.assertIn(
            'typeof api.bootstrap !== "function"',
            self.script,
        )
        self.assertIn("reportClientLog", self.script)
        self.assertIn("api.log_client", self.script)
        self.assertIn(
            'typeof api.window_action !== "function"',
            self.script,
        )


if __name__ == "__main__":
    unittest.main()
