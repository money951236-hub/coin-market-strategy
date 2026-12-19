import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import live_rpc_smoke


class LiveRpcProbeTimeoutTests(unittest.TestCase):
    def test_probe_uses_the_requested_bounded_http_timeout(self):
        fake_client = Mock()
        fake_client.__enter__ = Mock(return_value=fake_client)
        fake_client.__exit__ = Mock(return_value=False)

        chain = {
            "chain_id": "test-chain",
            "rpc_type": "explorer_getblockcount",
            "rpc_endpoints": ["https://rpc.example.invalid"],
        }

        with patch.object(live_rpc_smoke.httpx, "Client", return_value=fake_client) as client_factory, \\
             patch.object(live_rpc_smoke.app, "rpc_height", return_value=123):
            result_chain, endpoints = live_rpc_smoke.probe(chain, timeout_seconds=2.75)

        client_factory.assert_called_once_with(
            timeout=2.75,
            headers={"User-Agent": "ChainPulse-Live-Smoke/1.0"},
        )
        self.assertEqual(result_chain["chain_id"], "test-chain")
        self.assertEqual(len(endpoints), 1)
        self.assertTrue(endpoints[0]["ok"])
        self.assertEqual(endpoints[0]["height"], "123")


if __name__ == "__main__":
    unittest.main()
