from __future__ import annotations

import base64
import tempfile
import unittest
from pathlib import Path

from nodescope.config_loader import ConfigLoadError, load_config


class ConfigLoaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(
            prefix="nodescope-tests-", dir=Path(__file__).parent
        )
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _write(self, name: str, text: str) -> Path:
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_loads_inline_nodes_and_renames_duplicates(self) -> None:
        path = self._write(
            "inline.yaml",
            """
proxies:
  - name: 剩余流量：99.34 GB
    type: vmess
    server: 127.0.0.1
    port: 10000
    uuid: 00000000-0000-0000-0000-000000000000
    alterId: 0
  - name: "🪧 官网 : 性价比机场.com"
    type: vmess
    server: 127.0.0.1
    port: 10000
    uuid: 00000000-0000-0000-0000-000000000000
    alterId: 0
  - name: 香港家宽
    type: ss
    server: 127.0.0.1
    port: 10001
    cipher: aes-128-gcm
    password: test
  - name: 香港家宽
    type: trojan
    server: 127.0.0.1
    port: 10002
    password: test
  - name: DIRECT
    type: direct
proxy-groups:
  - name: PROXY
    type: select
    proxies: [香港家宽, DIRECT]
""",
        )
        loaded = load_config(str(path))
        self.assertEqual([node.name for node in loaded.nodes], ["香港家宽", "香港家宽 (2)"])
        self.assertEqual([node.type for node in loaded.nodes], ["ss", "trojan"])
        self.assertTrue(any("重复" in warning for warning in loaded.warnings))
        self.assertTrue(any("伪节点" in warning for warning in loaded.warnings))
        self.assertEqual(loaded.source_label, "inline.yaml")

    def test_loads_local_proxy_provider(self) -> None:
        provider = self._write(
            "provider.yaml",
            """
proxies:
  - name: 日本 A
    type: vmess
    server: 127.0.0.1
    port: 20001
    uuid: 00000000-0000-0000-0000-000000000000
    alterId: 0
""",
        )
        path = self._write(
            "provider-main.yaml",
            f"""
proxy-providers:
  sample:
    type: file
    path: {provider.name}
    override:
      additional-prefix: "[Sample] "
""",
        )
        loaded = load_config(str(path))
        self.assertEqual([node.name for node in loaded.nodes], ["[Sample] 日本 A"])
        self.assertEqual(loaded.nodes[0].config["name"], "[Sample] 日本 A")

    def test_rejects_base64_subscription_with_actionable_message(self) -> None:
        payload = base64.b64encode(
            b"ss://YWVzLTEyOC1nY206cGFzc0BleGFtcGxlLmNvbTo0NDM="
        ).decode()
        path = self._write("base64.txt", payload)
        with self.assertRaises(ConfigLoadError) as context:
            load_config(str(path))
        self.assertIn("Clash/Mihomo YAML", str(context.exception))

    def test_rejects_invalid_yaml(self) -> None:
        path = self._write("broken.yaml", "proxies: [\n")
        with self.assertRaises(ConfigLoadError):
            load_config(str(path))

    def test_rejects_yaml_without_nodes(self) -> None:
        path = self._write("empty.yaml", "proxies: []\n")
        with self.assertRaises(ConfigLoadError) as context:
            load_config(str(path))
        self.assertIn("没有找到可测试的节点", str(context.exception))


if __name__ == "__main__":
    unittest.main()
