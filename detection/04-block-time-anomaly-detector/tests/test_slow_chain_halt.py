import unittest

from src.halt_detector import HaltDetector


class SlowChainHaltTests(unittest.TestCase):
    def test_fast_polling_does_not_halt_bitcoin_prematurely(self):
        detector = HaltDetector(consecutive_threshold=3)

        for _ in range(30):
            record = detector.observe("bitcoin", 900000, eligible=False)

        self.assertFalse(record.halt_confirmed)
        self.assertEqual(record.consecutive_stalls, 0)

    def test_halt_confirms_only_after_eligible_observations(self):
        detector = HaltDetector(consecutive_threshold=3)
        detector.observe("bitcoin", 900000, eligible=False)

        detector.observe("bitcoin", 900000, eligible=True)
        detector.observe("bitcoin", 900000, eligible=True)
        record = detector.observe("bitcoin", 900000, eligible=True)

        self.assertTrue(record.halt_confirmed)
        self.assertEqual(record.consecutive_stalls, 3)

    def test_new_height_resets_slow_chain_stall(self):
        detector = HaltDetector(consecutive_threshold=3)
        detector.observe("bitcoin", 900000, eligible=True)
        detector.observe("bitcoin", 900000, eligible=True)
        record = detector.observe("bitcoin", 900001, eligible=False)

        self.assertFalse(record.halt_confirmed)
        self.assertEqual(record.consecutive_stalls, 0)
        self.assertEqual(record.stalled_height, 900001)


if __name__ == "__main__":
    unittest.main()
