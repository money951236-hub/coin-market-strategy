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


if __name__ == "__main__":
    unittest.main()
