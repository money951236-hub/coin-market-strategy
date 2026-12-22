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

    def test_user_excluded_kly_xym_zil_never_enter_upbit_scope_from_stale_rows(self):
        chains = [{"chain_id": "ethereum", "ticker": "ETH"}]
        result = app.apply_upbit_public_wallet_status(
            [
                {"currency": "KLY", "network_name": "Ethereum", "block_state": "normal"},
                {"currency": "XYM", "network_name": "Ethereum", "block_state": "normal"},
                {"currency": "ZIL", "network_name": "Ethereum", "block_state": "normal"},
                {"currency": "LIVE", "network_name": "Ethereum", "block_state": "normal"},
            ],
            {"KLY", "XYM", "ZIL", "LIVE"},
            chains,
        )
        self.assertEqual(result["asset_count"], 1)
        self.assertEqual(chains[0]["upbit_assets"], {"LIVE"})

    def test_evrmore_remains_excluded_even_if_present_in_public_page(self):
        chains = [
            {"chain_id": "evrmore", "ticker": "EVR"},
            {"chain_id": "ethereum", "ticker": "ETH"},
        ]
        result = app.apply_upbit_public_wallet_status(
            [
                {"currency": "EVR", "network_name": "Evrmore", "block_state": "normal"},
                {"currency": "LIVE", "network_name": "Ethereum", "block_state": "normal"},
            ],
            {"EVR", "LIVE"},
            chains,
        )
        self.assertEqual(result["asset_count"], 1)
        self.assertEqual(chains[1]["upbit_assets"], {"LIVE"})
        self.assertNotIn("upbit_assets", chains[0])


    def test_every_curated_upbit_label_targets_an_existing_chain(self):
        chains = __import__("json").loads(
            (Path(__file__).resolve().parents[1] / "chains.json").read_text(encoding="utf-8")
        )["chains"]
        chain_ids = {chain["chain_id"] for chain in chains}
        missing = sorted(set(app.UPBIT_PUBLIC_NETWORK_NAME_ALIASES.values()) - chain_ids)
        self.assertEqual(missing, [])

    def test_upbit_quarkchain_family_alias_targets_all_nine_configured_networks(self):
        chains = __import__("json").loads(
            (Path(__file__).resolve().parents[1] / "chains.json").read_text(encoding="utf-8")
        )["chains"]
        expected = {"qkc_root", *(f"qkc_shard_{index}" for index in range(8))}
        resolved = {
            chain["chain_id"]
            for chain in app.resolve_upbit_public_networks("Quarkchain", chains)
        }
        self.assertEqual(resolved, expected)

    def test_unknown_upbit_label_is_not_guessed_from_a_matching_asset_ticker(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "NEW"},
            {"chain_id": "solana", "ticker": "SOL"},
        ]
        self.assertEqual(app.resolve_upbit_public_networks("NEW", chains), [])


if __name__ == "__main__":
    unittest.main()
