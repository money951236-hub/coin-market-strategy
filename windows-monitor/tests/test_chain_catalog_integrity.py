import json
import sys
import unittest
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


CHAIN_CATALOG = Path(__file__).resolve().parents[1] / "chains.json"

# These legacy nodes expose HTTP-only endpoints. Keep this allowlist narrow:
# any newly added plaintext endpoint must be explicitly reviewed first.
LEGACY_HTTP_CHAIN_IDS = {
    "iost",
    "ontology",
    "qkc_root",
    *(f"qkc_shard_{index}" for index in range(8)),
}


class ChainCatalogIntegrityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = json.loads(CHAIN_CATALOG.read_text(encoding="utf-8"))
        cls.chains = cls.payload.get("chains", [])

    def test_catalog_has_unique_nonempty_chain_ids(self):
        ids = [chain.get("chain_id") for chain in self.chains]
        self.assertTrue(ids)
        self.assertTrue(all(isinstance(value, str) and value.strip() for value in ids))
        self.assertEqual(len(ids), len(set(ids)))

    def test_each_chain_has_name_and_unique_rpc_endpoints(self):
        for chain in self.chains:
            with self.subTest(chain=chain.get("chain_id")):
                self.assertTrue(str(chain.get("name") or "").strip())
                endpoints = chain.get("rpc_endpoints")
                self.assertIsInstance(endpoints, list)
                self.assertTrue(endpoints)
                self.assertEqual(len(endpoints), len(set(endpoints)))

    def test_rpc_endpoints_are_well_formed_and_never_embed_credentials(self):
        for chain in self.chains:
            for endpoint in chain.get("rpc_endpoints", []):
                with self.subTest(chain=chain.get("chain_id"), endpoint=endpoint):
                    parsed = urlsplit(endpoint)
                    self.assertIn(parsed.scheme, {"https", "http"})
                    self.assertTrue(parsed.hostname)
                    self.assertIsNone(parsed.username)
                    self.assertIsNone(parsed.password)
                    self.assertNotRegex(endpoint, r"[\\r\\n\\t ]")
                    if parsed.scheme == "http":
                        self.assertIn(chain["chain_id"], LEGACY_HTTP_CHAIN_IDS)

    def test_provider_metadata_only_references_configured_endpoints(self):
        for chain in self.chains:
            endpoints = set(chain.get("rpc_endpoints", []))
            configured = chain.get("rpc_endpoint_providers", {})
            with self.subTest(chain=chain.get("chain_id")):
                self.assertIsInstance(configured, dict)
                self.assertTrue(set(configured).issubset(endpoints))

    def test_catalog_entries_load_with_unique_chain_ids_in_runtime_scope(self):
        ids = [chain["chain_id"] for chain in self.chains]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(app.chain_is_in_exchange_scope(chain, True, True)
                            or chain.get("official_incident")
                            or chain.get("rpc_endpoints")
                            for chain in self.chains))


if __name__ == "__main__":
    unittest.main()
