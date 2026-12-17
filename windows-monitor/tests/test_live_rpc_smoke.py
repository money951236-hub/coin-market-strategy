import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import live_rpc_smoke


class InitiaRpcCandidateTests(unittest.TestCase):
    def test_lavenderfive_is_a_diagnostic_candidate_not_a_configured_rpc(self):
        candidates = live_rpc_smoke.initia_rpc_candidates()
        self.assertEqual(len(candidates), 1)
        candidate = candidates[0]
        self.assertEqual(candidate["chain_id"], "initia_lavenderfive_candidate")
        self.assertEqual(candidate["rpc_type"], "tendermint")
        self.assertEqual(candidate["rpc_endpoints"], ["https://rpc.lavenderfive.com/initia"])
        self.assertNotIn("endpoint_auth", candidate)

        config = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))
        initia = next(chain for chain in config["chains"] if chain["chain_id"] == "initia")
        self.assertNotIn(candidate["rpc_endpoints"][0], initia["rpc_endpoints"])


if __name__ == "__main__":
    unittest.main()
