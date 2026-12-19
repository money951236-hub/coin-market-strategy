import unittest

from live_rpc_smoke import endpoint_provider_metadata


class ProviderMetadataTests(unittest.TestCase):
    def test_labels_are_not_misrepresented_as_verified(self):
        chain = {
            "rpc_endpoints": [
                "https://rpc-a.example/path",
                "https://rpc-b.example/path",
                "https://gateway.example/rpc",
                "https://unknown.example/rpc",
            ],
            "rpc_endpoint_providers": {
                "https://rpc-a.example/path": "operator_a",
                "https://rpc-b.example/path": "operator_b",
                "https://gateway.example/rpc": "drpc_gateway",
            },
        }
        rows = endpoint_provider_metadata(chain)
        self.assertEqual(
            [row["identity_status"] for row in rows],
            [
                "configured_label_unverified",
                "configured_label_unverified",
                "gateway_excluded",
                "unknown",
            ],
        )
        self.assertEqual(rows[0]["endpoint_host"], "rpc-a.example")
        self.assertNotIn("path", str(rows))
        self.assertNotIn("https://", str(rows))

    def test_missing_provider_map_is_unknown(self):
        rows = endpoint_provider_metadata({
            "rpc_endpoints": ["https://public-rpc.example/v1"],
        })
        self.assertEqual(rows[0]["provider_label"], None)
        self.assertEqual(rows[0]["identity_status"], "unknown")


if __name__ == "__main__":
    unittest.main()
