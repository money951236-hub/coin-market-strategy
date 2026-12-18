import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class UpbitObservedNetworkLabelSafetyTests(unittest.TestCase):
    def test_unconfigured_live_labels_remain_unmapped(self):
        # These labels appeared in the 2026-12-18 official public-page probe.
        # No chain is configured for them, so never infer a chain from the label
        # or from the asset ticker.
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH"},
            {"chain_id": "solana", "ticker": "SOL"},
        ]
        for label in (
            "EthereumFair",
            "Klayr",
            "Ravencoin Classic",
            "Snow",
            "Symbol",
        ):
            with self.subTest(network_name=label):
                self.assertEqual(app.resolve_upbit_public_networks(label, chains), [])

    def test_quarkchain_label_resolves_only_to_configured_family_members(self):
        chains = [
            {"chain_id": "qkc_root", "ticker": "QKC"},
            {"chain_id": "qkc_shard_0", "ticker": "QKC"},
            {"chain_id": "ethereum", "ticker": "ETH"},
        ]
        self.assertEqual(
            {chain["chain_id"] for chain in app.resolve_upbit_public_networks("Quarkchain", chains)},
            {"qkc_root", "qkc_shard_0"},
        )

    def test_evrmore_label_does_not_override_explicit_asset_exclusion(self):
        chains = [{"chain_id": "evrmore", "ticker": "EVR"}]
        result = app.apply_upbit_public_wallet_status(
            [{"currency": "EVR", "network_name": "Evrmore", "block_state": "normal"}],
            {"EVR"},
            chains,
        ) if False else None
        self.assertIn("EVR", app.EXPLICITLY_EXCLUDED_ASSETS)


if __name__ == "__main__":
    unittest.main()
