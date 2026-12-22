import json
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))

import long_chain_progression


class LongChainProgressionScopeTests(unittest.TestCase):
    def test_extended_polling_excludes_initia_and_observes_validity_instead(self):
        self.assertEqual(long_chain_progression.TARGETS, {"ecash", "siacoin", "bsv", "validity"})
        self.assertEqual(long_chain_progression.SAMPLE_INTERVAL_SECONDS, 60)
        self.assertEqual(long_chain_progression.RECHECKS, 60)
        self.assertEqual(long_chain_progression.RECHECKS * long_chain_progression.SAMPLE_INTERVAL_SECONDS, 3600)
        self.assertNotIn("initia", long_chain_progression.TARGETS)
        config = json.loads((long_chain_progression.ROOT / "chains.json").read_text(encoding="utf-8"))
        bsv = next(chain for chain in config["chains"] if chain["chain_id"] == "bsv")
        self.assertIn("https://node.kallubi-bsv-explorer.de/v1/bsv/main", bsv["rpc_endpoints"])
        self.assertEqual(sum(chain["chain_id"] == "bsv" for chain in config["chains"]), 1)
        self.assertNotIn("bsv_kallubi_candidate", long_chain_progression.TARGETS)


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

    def test_height_advance_gaps_measure_long_stop_start_cycles(self):
        samples = [
            self.sample(0, 100, 30, "2026-12-21T00:00:00+00:00"),
            self.sample(1, 101, 30, "2026-12-21T00:05:00+00:00"),
            self.sample(2, 101, 330, "2026-12-21T00:10:00+00:00"),
            self.sample(3, 101, 630, "2026-12-21T00:15:00+00:00"),
            self.sample(4, 102, 30, "2026-12-21T00:25:00+00:00"),
        ]
        result = long_chain_progression.summarize_chain_samples(samples)
        self.assertEqual(result["height_advance_observations"], 2)
        self.assertEqual(result["maximum_seconds_between_height_advances"], 1200.0)
        self.assertEqual(result["last_height_advance_at_utc"], "2026-12-21T00:25:00+00:00")
        self.assertEqual(result["seconds_since_last_height_advance_at_end"], 0.0)

    def test_even_number_of_advance_gaps_uses_arithmetic_median(self):
        samples = [
            self.sample(0, 100, 30, "2026-12-21T00:00:00+00:00"),
            self.sample(1, 101, 30, "2026-12-21T00:05:00+00:00"),
            self.sample(2, 102, 30, "2026-12-21T00:15:00+00:00"),
            self.sample(3, 103, 30, "2026-12-21T00:30:00+00:00"),
        ]
        result = long_chain_progression.summarize_chain_samples(samples)
        self.assertEqual(result["maximum_seconds_between_height_advances"], 900.0)
        self.assertEqual(result["median_seconds_between_height_advances"], 750.0)

    def test_rpc_height_divergence_is_reported_separately_from_chain_progression(self):
        samples = [
            {
                "sample_number": 0,
                "sampled_at_utc": "2026-12-22T00:00:00+00:00",
                "height_consensus": {"latest_height": 100, "responding": 2, "agreeing": 1, "height_spread": 2},
                "endpoints": [
                    {"endpoint": "https://rpc-a.example", "ok": True, "height": 100},
                    {"endpoint": "https://rpc-b.example", "ok": True, "height": 98},
                ],
            },
            {
                "sample_number": 1,
                "sampled_at_utc": "2026-12-22T00:01:00+00:00",
                "height_consensus": {"latest_height": 101, "responding": 2, "agreeing": 2, "height_spread": 0},
                "endpoints": [
                    {"endpoint": "https://rpc-a.example", "ok": True, "height": 101},
                    {"endpoint": "https://rpc-b.example", "ok": True, "height": 101},
                ],
            },
        ]
        result = long_chain_progression.summarize_chain_samples(samples)
        self.assertEqual(result["samples_with_multiple_rpc_responses"], 2)
        self.assertEqual(result["samples_with_rpc_height_divergence"], 1)
        self.assertEqual(result["rpc_height_divergence_percent"], 50.0)
        self.assertEqual(result["maximum_rpc_height_spread"], 2)
        self.assertEqual(result["endpoints"]["rpc-a.example"]["availability_percent"], 100.0)
        self.assertEqual(result["endpoints"]["rpc-b.example"]["availability_percent"], 100.0)

    def test_endpoint_availability_and_failure_rates_are_reported(self):
        samples = [
            {
                "sample_number": 0,
                "sampled_at_utc": "2026-12-22T00:00:00+00:00",
                "height_consensus": {"latest_height": 100, "responding": 1, "agreeing": 1, "height_spread": 0},
                "endpoints": [
                    {"endpoint": "https://rpc-a.example", "ok": True, "height": 100},
                    {"endpoint": "https://rpc-b.example", "ok": False, "error": "HTTP 502"},
                ],
            },
            {
                "sample_number": 1,
                "sampled_at_utc": "2026-12-22T00:01:00+00:00",
                "height_consensus": {"latest_height": 101, "responding": 2, "agreeing": 2, "height_spread": 0},
                "endpoints": [
                    {"endpoint": "https://rpc-a.example", "ok": True, "height": 101},
                    {"endpoint": "https://rpc-b.example", "ok": True, "height": 101},
                ],
            },
        ]
        result = long_chain_progression.summarize_chain_samples(samples)
        self.assertEqual(result["endpoints"]["rpc-a.example"]["availability_percent"], 100.0)
        self.assertEqual(result["endpoints"]["rpc-b.example"]["availability_percent"], 50.0)
        self.assertEqual(result["endpoints"]["rpc-b.example"]["failure_rate_percent"], 50.0)
        self.assertEqual(result["rpc_failures"], 1)


    def test_provider_independence_is_separate_from_rpc_availability(self):
        samples = [{
            "sample_number": 0,
            "sampled_at_utc": "2026-12-22T00:00:00+00:00",
            "height_consensus": {"latest_height": 100, "responding": 2, "agreeing": 2, "height_spread": 0},
            "endpoints": [
                {
                    "endpoint": "https://rpc-a.example", "ok": True, "height": 100,
                    "provider_identity": {
                        "endpoint_host": "rpc-a.example", "provider_label": "publicnode_allnodes",
                        "operator_identity": "allnodes", "identity_status": "verified_operator_domain",
                    },
                },
                {
                    "endpoint": "https://rpc-b.example", "ok": True, "height": 100,
                    "provider_identity": {
                        "endpoint_host": "rpc-b.example", "provider_label": "publicnode_allnodes",
                        "operator_identity": "allnodes", "identity_status": "verified_operator_domain",
                    },
                },
            ],
        }]
        result = long_chain_progression.summarize_chain_samples(samples)
        audit = result["provider_independence_audit"]
        self.assertEqual(result["rpc_failures"], 0)
        self.assertEqual(audit["successful_endpoint_count"], 2)
        self.assertEqual(audit["unique_verified_operator_count"], 1)
        self.assertEqual(audit["duplicate_operator_groups"], {"allnodes": 2})
        self.assertFalse(audit["all_endpoints_have_distinct_verified_operators"])

    def test_unknown_provider_does_not_count_as_independent_operator(self):
        samples = [{
            "sample_number": 0,
            "sampled_at_utc": "2026-12-22T00:00:00+00:00",
            "height_consensus": {"latest_height": 100, "responding": 1, "agreeing": 1, "height_spread": 0},
            "endpoints": [{
                "endpoint": "https://unknown.example", "ok": True, "height": 100,
                "provider_identity": {
                    "endpoint_host": "unknown.example", "provider_label": None,
                    "operator_identity": None, "identity_status": "unknown",
                },
            }],
        }]
        audit = long_chain_progression.summarize_chain_samples(samples)["provider_independence_audit"]
        self.assertEqual(audit["unknown_or_unverified_endpoint_count"], 1)
        self.assertEqual(audit["unique_verified_operator_count"], 0)
        self.assertFalse(audit["all_endpoints_have_distinct_verified_operators"])

    def test_one_successful_height_sample_is_insufficient_data(self):
        result = long_chain_progression.summarize_chain_samples([
            self.sample(0, 100, 60, "2026-12-21T00:00:00+00:00")
        ])
        self.assertIsNone(result["height_changed"])
        self.assertEqual(result["height_progression_status"], "insufficient_data")
        self.assertEqual(result["sample_count"], 1)


if __name__ == "__main__":
    unittest.main()
