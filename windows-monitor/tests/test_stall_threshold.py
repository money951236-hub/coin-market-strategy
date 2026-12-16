import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class StallThresholdTests(unittest.TestCase):
    def test_fast_chain_uses_ten_minute_minimum(self):
        self.assertEqual(
            app.stall_threshold_seconds({"avg_block_time": 2, "stall_multiplier": 3}),
            600,
        )

    def test_slow_chain_uses_average_interval_multiplier(self):
        self.assertEqual(
            app.stall_threshold_seconds({
                "avg_block_time": 900,
                "stall_multiplier": 3,
                "minimum_stall_seconds": 60,
            }),
            2700,
        )

    def test_configured_minimum_cannot_reduce_global_floor(self):
        self.assertEqual(
            app.stall_threshold_seconds({
                "avg_block_time": 0,
                "stall_multiplier": 1,
                "minimum_stall_seconds": 30,
            }),
            600,
        )

    def test_expected_terminal_height_is_detected(self):
        chain = {"terminal_height": 12345}
        self.assertTrue(app.is_expected_terminal_state(chain, 12345))
        self.assertTrue(app.is_expected_terminal_state(chain, 12346))
        self.assertFalse(app.is_expected_terminal_state(chain, 12344))

    def test_chain_without_terminal_height_is_not_marked_terminal(self):
        self.assertFalse(app.is_expected_terminal_state({}, 999999))


if __name__ == "__main__":
    unittest.main()
