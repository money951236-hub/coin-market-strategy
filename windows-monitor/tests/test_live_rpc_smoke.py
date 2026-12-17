import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import live_rpc_smoke
import probe_initia_progression


class InitiaRpcCandidateTests(unittest.TestCase):
    def test_initia_candidates_are_diagnostic_only_and_not_configured(self):
        candidates = live_rpc_smoke.initia_rpc_candidates()
        self.assertEqual(len(candidates), 3)
        self.assertEqual(
            {candidate["chain_id"] for candidate in candidates},
            {
                "initia_lavenderfive_candidate",
                "initia_cosmos_directory_candidate",
                "initia_autostake_candidate",
            },
        )
        for candidate in candidates:
            self.assertEqual(candidate["rpc_type"], "tendermint")
            self.assertFalse(candidate["configured_for_monitoring"])
            self.assertFalse(candidate["production_quorum"])
            self.assertIn("https://", candidate["rpc_endpoints"][0])
            self.assertNotIn("endpoint_auth", candidate)

        config = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))
        initia = next(chain for chain in config["chains"] if chain["chain_id"] == "initia")
        for candidate in candidates:
            self.assertNotIn(candidate["rpc_endpoints"][0], initia["rpc_endpoints"])



class InitiaRestDiagnosticTests(unittest.TestCase):
    def test_parses_cometbft_rest_latest_block_height_and_timestamp(self):
        payload = {"block": {"header": {"height": "24692814", "time": "2026-12-16T12:56:45.315854Z"}}}
        self.assertEqual(
            probe_initia_progression.parse_initia_rest_block(payload),
            ("24692814", "2026-12-16T12:56:45.315854Z"),
        )

    def test_missing_rest_height_is_not_treated_as_success(self):
        self.assertEqual(probe_initia_progression.parse_initia_rest_block({"block": {}}), (None, None))

class ProgressionTargetTests(unittest.TestCase):
    def test_quarkchain_root_and_all_eight_shards_are_repeatedly_sampled(self):
        config = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))
        qkc_ids = {c["chain_id"] for c in config["chains"] if c["chain_id"].startswith("qkc_")}
        self.assertEqual(qkc_ids, {"qkc_root", *(f"qkc_shard_{i}" for i in range(8))})
        self.assertTrue(all(live_rpc_smoke.is_progression_target(chain_id) for chain_id in qkc_ids))
        for shard in range(8):
            chain = next(c for c in config["chains"] if c["chain_id"] == f"qkc_shard_{shard}")
            self.assertEqual(len(chain["rpc_endpoints"]), 2)
            self.assertEqual(
                chain["rpc_endpoints"][1],
                f"http://eth-jrpc.mainnet.quarkchain.io:{39000 + shard}",
            )

    def test_unrelated_chains_are_not_added_to_targeted_diagnostic(self):
        self.assertFalse(live_rpc_smoke.is_progression_target("ethereum"))
        self.assertTrue(live_rpc_smoke.is_progression_target("ecash"))
        self.assertTrue(live_rpc_smoke.is_progression_target("initia"))

    def test_qkc_official_alternate_shard_endpoints_are_diagnostic_only(self):
        candidates = live_rpc_smoke.qkc_rpc_candidates()
        self.assertEqual(len(candidates), 8)
        for shard, candidate in enumerate(candidates):
            self.assertEqual(candidate["chain_id"], f"qkc_shard_{shard}_official_http_candidate")
            self.assertEqual(
                candidate["rpc_endpoints"],
                [f"http://eth-jrpc.mainnet.quarkchain.io:{39000 + shard}"],
            )
            self.assertFalse(candidate["configured_for_monitoring"])
            self.assertFalse(candidate["production_quorum"])
            self.assertTrue(live_rpc_smoke.is_progression_target(candidate["chain_id"]))


if __name__ == "__main__":
    unittest.main()
