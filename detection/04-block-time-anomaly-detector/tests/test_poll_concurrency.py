"""Regression tests for concurrent polling of independent chains."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from threading import Barrier

sys.path.insert(0, str(Path(__file__).parent.parent))

from main import poll_all
from src.chain_monitor import AnomalyLevel, BlockInfo, ChainStatus
from src.halt_detector import HaltDetector
from src.signal_emitter import SignalEmitter
from src.state_store import StateStore


class _BarrierMonitor:
    """A fake chain monitor that only completes when peers poll alongside it."""

    def __init__(self, chain_id: str, barrier: Barrier):
        self.chain_id = chain_id
        self.name = chain_id
        self.ticker = chain_id.upper()
        self.rpc_type = "mock"
        self.avg_block_time = 5.0
        self.tickers_affected = [self.ticker]
        self.barrier = barrier

    def poll(self):
        self.barrier.wait(timeout=2.0)
        block = BlockInfo(height=100, timestamp=0.0, chain_id=self.chain_id)
        return ChainStatus(
            chain_id=self.chain_id,
            chain_name=self.name,
            ticker=self.ticker,
            rpc_type=self.rpc_type,
            latest_block=block,
            avg_block_time=self.avg_block_time,
            anomaly_level=AnomalyLevel.NONE,
            seconds_since_last_block=0.0,
        )


class TestConcurrentPolling(unittest.TestCase):
    def test_poll_all_queries_independent_chains_concurrently(self):
        # A three-party barrier times out if poll_all calls monitors serially.
        barrier = Barrier(3)
        monitors = [
            _BarrierMonitor(f"chain_{index}", barrier)
            for index in range(3)
        ]

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_store = StateStore(state_file=root / "chain_state.json")
            emitter = SignalEmitter(signals_dir=root / "signals")
            statuses = poll_all(
                monitors,
                HaltDetector(),
                emitter,
                state_store,
            )

        self.assertEqual(
            [status.chain_id for status in statuses],
            ["chain_0", "chain_1", "chain_2"],
        )
        self.assertTrue(all(status.latest_block is not None for status in statuses))


if __name__ == "__main__":
    unittest.main()
