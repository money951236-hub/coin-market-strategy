import json
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(ROOT))

import probe_initia_progression


class InitiaDiagnosticGuardTests(unittest.TestCase):
    def test_active_catalogue_incident_disables_legacy_diagnostic(self):
        chains = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))["chains"]
        initia = next(chain for chain in chains if chain["chain_id"] == "initia")
        self.assertFalse(probe_initia_progression.should_run_initia_diagnostic(initia))

    def test_resolved_or_unflagged_chain_can_be_diagnosed(self):
        self.assertTrue(probe_initia_progression.should_run_initia_diagnostic({
            "chain_id": "initia",
            "official_incident": {"status": "resolved"},
        }))
        self.assertTrue(probe_initia_progression.should_run_initia_diagnostic({
            "chain_id": "initia",
        }))


if __name__ == "__main__":
    unittest.main()
