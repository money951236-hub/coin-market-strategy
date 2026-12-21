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


if __name__ == "__main__":
    unittest.main()
