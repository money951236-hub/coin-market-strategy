import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))

import long_chain_progression


class LongChainProgressionScopeTests(unittest.TestCase):
    def test_extended_polling_excludes_initia_and_observes_validity_instead(self):
        self.assertEqual(long_chain_progression.TARGETS, {"ecash", "siacoin", "bsv", "bsv_kallubi_candidate", "validity"})
        self.assertEqual(long_chain_progression.SAMPLE_INTERVAL_SECONDS, 60)
        self.assertEqual(long_chain_progression.RECHECKS, 60)
        self.assertEqual(long_chain_progression.RECHECKS * long_chain_progression.SAMPLE_INTERVAL_SECONDS, 3600)
        self.assertNotIn("initia", long_chain_progression.TARGETS)
        kallubi = long_chain_progression.live_rpc_smoke.bsv_rpc_candidates()
        self.assertEqual(len(kallubi), 1)
        self.assertEqual(kallubi[0]["chain_id"], "bsv_kallubi_candidate")
        self.assertFalse(kallubi[0]["configured_for_monitoring"])
        self.assertFalse(kallubi[0]["production_quorum"])


class LongChainProgressionSummaryTests(unittest.TestCase):
    def sample(self, number, height, tip_age, sampled_at):
        return {
            "sample_number": number,
            "sampled_at_utc": sampled_at,
            "height_consensus": {"latest_height": str(height)},
            "endpoints": [{
                "endpoint": "https://rpc.example",
                "ok": True,
                "height": str(height),
                "tip_age_seconds": tip_age,
            }],
        }

    def test_stable_height_and_aging_tip_are_reported_without_halt_verdict(self):
        samples = [
            self.sample(0, 100, 120, "2026-12-21T00:00:00+00:00"),
            self.sample(1, 100, 720, "2026-12-21T00:10:00+00:00"),
        ]
        result = long_chain_progression.summarize_chain_samples(samples)
        self.assertEqual(result["height_progression_status"], "height_stable_in_observed_window")
        self.assertFalse(result["height_changed"])
        self.assertEqual(result["first_observed_tip_age_seconds"], 120)
        self.assertEqual(result["last_observed_tip_age_seconds"], 720)
        self.assertEqual(result["maximum_observed_tip_age_seconds"], 720)
        self.assertIn("does not prove a chain halt", result["interpretation"])
        self.assertEqual(result["endpoints"]["rpc.example"]["successful_samples"], 2)

    def test_height_increase_is_reported_as_observed_progression(self):
        samples = [
            self.sample(0, 100, 500, "2026-12-21T00:00:00+00:00"),
            self.sample(1, 101, 15, "2026-12-21T00:10:00+00:00"),
        ]
        result = long_chain_progression.summarize_chain_samples(samples)
        self.assertTrue(result["height_changed"])
        self.assertEqual(result["height_progression_status"], "height_increased")
        self.assertEqual(result["last_height"], 101)
        self.assertIn("height increased", result["interpretation"])

    def test_height_decrease_is_not_misreported_as_progression(self):
        samples = [
            self.sample(0, 100, 30, "2026-12-21T00:00:00+00:00"),
            self.sample(1, 99, 45, "2026-12-21T00:10:00+00:00"),
        ]
        result = long_chain_progression.summarize_chain_samples(samples)
        self.assertTrue(result["height_changed"])
        self.assertTrue(result["height_decreased"])
        self.assertFalse(result["height_increased"])
        self.assertEqual(result["height_progression_status"], "height_decreased_or_reorg")
        self.assertIn("possible reorganization", result["interpretation"])

    def test_one_successful_height_sample_is_insufficient_data(self):
        result = long_chain_progression.summarize_chain_samples([
            self.sample(0, 100, 60, "2026-12-21T00:00:00+00:00")
        ])
        self.assertIsNone(result["height_changed"])
        self.assertEqual(result["height_progression_status"], "insufficient_data")
        self.assertEqual(result["sample_count"], 1)



if __name__ == "__main__":
    unittest.main()
