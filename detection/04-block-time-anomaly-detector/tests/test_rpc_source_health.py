"""Tests for reporting independent RPC endpoint health."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

import httpx

from src.chain_monitor import BlockInfo, ChainMonitor


class TestRpcSourceHealth(unittest.TestCase):
    def _monitor(self, endpoints):
        config = {
            "chain_id": "test_chain",
            "name": "Test Chain",
            "ticker": "TST",
            "rpc_type": "evm",
            "rpc_endpoints": endpoints,
            "avg_block_time": 5,
        }
        monitor = ChainMonitor(config, client=httpx.Client())
        self.addCleanup(monitor._client.close)
        return monitor

    def test_counts_successful_and_configured_endpoints(self):
        monitor = self._monitor(["https://rpc-a.example", "https://rpc-b.example"])

        def fetch(_client, endpoint):
            if endpoint.endswith("rpc-b.example"):
                raise RuntimeError("simulated endpoint outage")
            return BlockInfo(height=123, timestamp=0.0, chain_id="")

        monitor._fetcher = fetch
        status = monitor.poll()

        self.assertIsNone(status.error)
        self.assertEqual(status.rpc_success_count, 1)
        self.assertEqual(status.rpc_endpoint_count, 2)
        self.assertFalse(status.rpc_heights_agree)

    def test_counts_both_healthy_endpoints(self):
        monitor = self._monitor(["https://rpc-a.example", "https://rpc-b.example"])
        monitor._fetcher = lambda _client, _endpoint: BlockInfo(
            height=456,
            timestamp=0.0,
            chain_id="",
        )

        status = monitor.poll()

        self.assertEqual(status.rpc_success_count, 2)
        self.assertEqual(status.rpc_endpoint_count, 2)
        self.assertTrue(status.rpc_heights_agree)

    def test_disagreeing_heights_are_not_marked_as_agreement(self):
        monitor = self._monitor(["https://rpc-a.example", "https://rpc-b.example"])

        def fetch(_client, endpoint):
            height = 500 if endpoint.endswith("rpc-a.example") else 503
            return BlockInfo(height=height, timestamp=0.0, chain_id="")

        monitor._fetcher = fetch
        status = monitor.poll()

        self.assertEqual(status.rpc_success_count, 2)
        self.assertFalse(status.rpc_heights_agree)

    def test_all_endpoint_failures_are_reported_as_zero_healthy(self):
        monitor = self._monitor(["https://rpc-a.example", "https://rpc-b.example"])

        def fail(_client, _endpoint):
            raise RuntimeError("simulated outage")

        monitor._fetcher = fail
        status = monitor.poll()

        self.assertIsNotNone(status.error)
        self.assertEqual(status.rpc_success_count, 0)
        self.assertEqual(status.rpc_endpoint_count, 2)
        self.assertFalse(status.rpc_heights_agree)


if __name__ == "__main__":
    unittest.main()
