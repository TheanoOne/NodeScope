from __future__ import annotations

import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nodescope.logging_setup import (
    configure_logging,
    redact_text,
    shutdown_logging,
)


class LoggingSetupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(
            prefix="nodescope-logs-", dir=Path(__file__).parent
        )
        self.log_dir = Path(self.temp.name)

    def tearDown(self) -> None:
        shutdown_logging()
        self.temp.cleanup()

    def test_redacts_urls_passwords_and_tokens(self) -> None:
        text = (
            "url=https://user:pass@example.com/sub?token=abc123 "
            "password=hunter2 token: xyz Authorization: Bearer abc.def"
        )

        redacted = redact_text(text)

        for secret in (
            "user:pass",
            "abc123",
            "hunter2",
            "xyz",
            "abc.def",
        ):
            self.assertNotIn(secret, redacted)
        self.assertIn("https://example.com/…[已脱敏]", redacted)
        self.assertIn("password=***", redacted)
        self.assertIn("token: ***", redacted)

    def test_writes_utf8_log_and_rotates(self) -> None:
        logger = logging.getLogger("nodescope.test")
        with patch("nodescope.logging_setup.MAX_LOG_BYTES", 1):
            path = configure_logging(self.log_dir, force=True)
            self.assertEqual(path, self.log_dir / "nodescope.log")
            logger.info("中文日志 password=secret")
            logger.info("第二条 password=another")
        for handler in logging.getLogger().handlers:
            handler.flush()

        content = path.read_text(encoding="utf-8")
        backup = (self.log_dir / "nodescope.log.1").read_text(encoding="utf-8")
        combined = content + backup
        self.assertIn("中文日志", combined)
        self.assertIn("第二条", combined)
        self.assertNotIn("secret", content)
        self.assertNotIn("another", combined)
        self.assertTrue((self.log_dir / "nodescope.log.1").is_file())

    def test_suppresses_only_known_pywebview_introspection_noise(self) -> None:
        path = configure_logging(self.log_dir, force=True)
        pywebview_logger = logging.getLogger("pywebview")
        pywebview_logger.error(
            "Error while processing window.native.ActiveControl.CoreWebView2: "
            "CoreWebView2 can only be accessed from the UI thread."
        )
        pywebview_logger.error("真正需要记录的 pywebview 错误")
        for handler in logging.getLogger().handlers:
            handler.flush()

        content = path.read_text(encoding="utf-8")
        self.assertNotIn("window.native.ActiveControl.CoreWebView2", content)
        self.assertNotIn("CoreWebView2 can only be accessed", content)
        self.assertIn("真正需要记录的 pywebview 错误", content)


if __name__ == "__main__":
    unittest.main()
