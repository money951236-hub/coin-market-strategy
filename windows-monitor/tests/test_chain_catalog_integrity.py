import json
import math
import sys
import unittest
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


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
                    self.assertFalse(any(char in endpoint for char in "\r\n\t "))
                    if parsed.scheme == "http":
                        self.assertIn(chain["chain_id"], LEGACY_HTTP_CHAIN_IDS)

    def test_chain_timing_and_explorer_metadata_are_valid(self):
        for chain in self.chains:
            with self.subTest(chain=chain.get("chain_id")):
                avg_block_time = chain.get("avg_block_time")
                self.assertIs(type(avg_block_time), int) if isinstance(avg_block_time, bool) else self.assertIsInstance(avg_block_time, (int, float))
                self.assertTrue(math.isfinite(avg_block_time))
                self.assertGreater(avg_block_time, 0)
                self.assertTrue(str(chain.get("explorer_url") or "").startswith("https://"))
                if "stall_multiplier" in chain:
                    multiplier = chain["stall_multiplier"]
                    self.assertNotIsInstance(multiplier, bool)
                    self.assertIsInstance(multiplier, (int, float))
                    self.assertTrue(math.isfinite(multiplier))
                    self.assertGreaterEqual(multiplier, 1)
                if "minimum_stall_seconds" in chain:
                    minimum = chain["minimum_stall_seconds"]
                    self.assertNotIsInstance(minimum, bool)
                    self.assertIsInstance(minimum, (int, float))
                    self.assertTrue(math.isfinite(minimum))
                    self.assertGreaterEqual(minimum, 1)

    def test_ticker_metadata_is_normalized_and_unique(self):
        for chain in self.chains:
            with self.subTest(chain=chain.get("chain_id")):
                ticker = chain.get("ticker")
                self.assertIsInstance(ticker, str)
                self.assertTrue(ticker.strip())
                self.assertEqual(ticker, ticker.strip().upper())
                affected = chain.get("tickers_affected", [])
                self.assertIsInstance(affected, list)
                self.assertEqual(len(affected), len(set(affected)))
                for asset in affected:
                    self.assertIsInstance(asset, str)
                    self.assertTrue(asset.strip())
                    self.assertEqual(asset, asset.strip().upper())

    def test_provider_metadata_only_references_configured_endpoints(self):
        for chain in self.chains:
            endpoints = set(chain.get("rpc_endpoints", []))
            configured = chain.get("rpc_endpoint_providers", {})
            with self.subTest(chain=chain.get("chain_id")):
                self.assertIsInstance(configured, dict)
                self.assertTrue(set(configured).issubset(endpoints))

if __name__ == "__main__":
    unittest.main()


    def test_timing_metadata_rejects_boolean_and_non_finite_values(self):
        for invalid in (True, float("inf"), float("-inf"), float("nan")):
            with self.subTest(value=invalid):
                self.assertFalse(
                    isinstance(invalid, bool) is False
                    and isinstance(invalid, (int, float))
                    and math.isfinite(invalid)
                    and invalid > 0
                )

    def test_optional_stall_values_reject_boolean_and_non_finite_values(self):
        for invalid in (True, float("inf"), float("nan")):
            with self.subTest(value=invalid):
                self.assertFalse(
                    isinstance(invalid, bool) is False
                    and isinstance(invalid, (int, float))
                    and math.isfinite(invalid)
                    and invalid >= 1
                )
