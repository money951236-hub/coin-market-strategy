"""Regression tests for chains whose RPC does not expose block timestamps."""
import unittest
from unittest.mock import patch

from src.chain_monitor import BlockInfo, ChainMonitor


class MissingBlockTimestampTests(unittest.TestCase):
    def test_elapsed_time_accumulates_while_height_is_stalled(self):
        monitor = ChainMonitor({
            "chain_id": "polkadot",
            "name": "Polkadot",
            "ticker": "DOT",
            "rpc_type": "substrate",
            "rpc_endpoints": ["fake-rpc"],
            "avg_block_time": 6,
        }, client=object())

        monitor._fetcher = lambda *_args: BlockInfo(
            height=100, timestamp=0.0, chain_id="polkadot", fetched_at=1000,
        )

        with patch("src.chain_monitor.time.time", side_effect=[1000, 1015]):
            first = monitor.poll()
            second = monitor.poll()

        self.assertEqual(first.seconds_since_last_block, 0)
        self.assertEqual(second.seconds_since_last_block, 15)

    def test_new_height_resets_local_stall_clock(self):
        monitor = ChainMonitor({
            "chain_id": "polkadot",
            "name": "Polkadot",
            "ticker": "DOT",
            "rpc_type": "substrate",
            "rpc_endpoints": ["fake-rpc"],
            "avg_block_time": 6,
        }, client=object())

        heights = iter([100, 100, 101, 101])
        monitor._fetcher = lambda *_args: BlockInfo(
            height=next(heights), timestamp=0.0, chain_id="polkadot", fetched_at=1000,
        )

        with patch("src.chain_monitor.time.time", side_effect=[1000, 1015, 1020, 1027]):
            first = monitor.poll()
            stalled = monitor.poll()
            resumed = monitor.poll()
            after_resume = monitor.poll()

        self.assertEqual(first.seconds_since_last_block, 0)
        self.assertEqual(stalled.seconds_since_last_block, 15)
        self.assertEqual(resumed.seconds_since_last_block, 0)
        self.assertEqual(after_resume.seconds_since_last_block, 7)


if __name__ == "__main__":
    unittest.main()
