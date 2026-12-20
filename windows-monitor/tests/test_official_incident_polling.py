import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import chain_polling_suppressed_by_official_incident


class OfficialIncidentPollingTests(unittest.TestCase):
    def test_real_catalog_keeps_initia_rpc_suppressed_until_official_resolution(self):
        import json
        catalog = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(catalog.read_text(encoding="utf-8"))["chains"]
        initia = next(chain for chain in chains if chain.get("chain_id") == "initia")
        self.assertEqual(initia["official_incident"]["status"], "active")
        self.assertTrue(chain_polling_suppressed_by_official_incident(initia))


    def test_active_official_security_halt_suppresses_rpc_polling(self):
        chain = {
            "chain_id": "initia",
            "official_incident": {
                "status": "active",
                "title": "Initia L1 security incident halt",
                "reason": "Officially halted after security incident.",
                "source_url": "https://x.com/initia",
            },
        }
        self.assertTrue(chain_polling_suppressed_by_official_incident(chain))

    def test_cleared_or_missing_incident_does_not_suppress_rpc_polling(self):
        self.assertFalse(chain_polling_suppressed_by_official_incident({"chain_id": "initia"}))
        self.assertFalse(chain_polling_suppressed_by_official_incident({
            "chain_id": "initia",
            "official_incident": {
                "status": "resolved",
                "title": "Restarted",
                "reason": "Official restart notice received.",
                "source_url": "https://x.com/initia",
            },
        }))


if __name__ == "__main__":
    unittest.main()
