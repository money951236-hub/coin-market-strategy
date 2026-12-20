import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import (
    chain_has_current_exchange_listing,
    chain_is_in_exchange_scope,
    prune_exchange_assets_to_current_markets,
    apply_upbit_public_wallet_status,
    apply_bithumb_asset_networks,
)


class DelistedAssetScopeTests(unittest.TestCase):
    def test_zil_is_removed_from_both_exchange_scopes_when_not_in_live_markets(self):
        chain = {
            "chain_id": "zilliqa",
            "ticker": "ZIL",
            "upbit_assets": {"ZIL"},
            "bithumb_assets": {"ZIL"},
        }

        removed_upbit = prune_exchange_assets_to_current_markets(
            [chain], "Upbit", {"BTC", "ETH"}
        )
        removed_bithumb = prune_exchange_assets_to_current_markets(
            [chain], "Bithumb", {"BTC", "ETH"}
        )

        self.assertEqual(removed_upbit, 1)
        self.assertEqual(removed_bithumb, 1)
        self.assertNotIn("upbit_assets", chain)
        self.assertNotIn("bithumb_assets", chain)
        self.assertFalse(chain_has_current_exchange_listing(chain))
        self.assertFalse(chain_is_in_exchange_scope(chain, True, True))

    def test_failed_upbit_network_refresh_preserves_last_known_good_mapping(self):
        chain = {
            "chain_id": "example",
            "ticker": "EX",
            "upbit_assets": {"EX"},
            "upbit_public_status": {"status": "normal", "currencies": ["EX"]},
        }

        with self.assertRaises(ValueError):
            apply_upbit_public_wallet_status([], {"EX"}, [chain])

        self.assertEqual(chain["upbit_assets"], {"EX"})
        self.assertEqual(chain["upbit_public_status"]["status"], "normal")

    def test_failed_bithumb_network_refresh_preserves_last_known_good_mapping(self):
        chain = {
            "chain_id": "example",
            "ticker": "EX",
            "bithumb_assets": {"EX"},
        }

        with self.assertRaises(ValueError):
            apply_bithumb_asset_networks({"status": "9999", "data": {}}, [chain], {"EX"})

        self.assertEqual(chain["bithumb_assets"], {"EX"})

    def test_asset_still_listed_on_one_exchange_remains_in_that_exchange_scope(self):
        chain = {
            "chain_id": "example",
            "ticker": "EX",
            "upbit_assets": {"EX"},
            "bithumb_assets": {"EX"},
        }

        prune_exchange_assets_to_current_markets([chain], "Upbit", {"EX", "BTC"})
        prune_exchange_assets_to_current_markets([chain], "Bithumb", {"BTC"})

        self.assertEqual(chain.get("upbit_assets"), {"EX"})
        self.assertNotIn("bithumb_assets", chain)
        self.assertTrue(chain_has_current_exchange_listing(chain))
        self.assertTrue(chain_is_in_exchange_scope(chain, True, True))
        self.assertFalse(chain_is_in_exchange_scope(chain, False, True))


    def test_withdrawal_only_upbit_rows_outside_current_markets_are_excluded(self):
        chains = [
            {"chain_id": "klayr", "ticker": "KLY"},
            {"chain_id": "symbol", "ticker": "XYM"},
        ]
        rows = [
            {"currency": "BTC", "network_name": "Unmapped BTC Network",
             "wallet_state": "working", "block_state": "normal"},
            {"currency": "KLY", "network_name": "Klayr",
             "wallet_state": "withdraw_only", "block_state": "normal"},
            {"currency": "XYM", "network_name": "Symbol",
             "wallet_state": "withdraw_only", "block_state": "normal"},
        ]

        summary = apply_upbit_public_wallet_status(rows, {"BTC"}, chains)

        self.assertEqual(summary["market_asset_count"], 1)
        self.assertEqual(summary["asset_count"], 1)
        self.assertFalse(chain_has_current_exchange_listing(chains[0]))
        self.assertFalse(chain_has_current_exchange_listing(chains[1]))

    def test_withdrawal_only_bithumb_rows_outside_current_markets_are_excluded(self):
        chains = [
            {"chain_id": "klayr", "ticker": "KLY"},
            {"chain_id": "symbol", "ticker": "XYM"},
        ]
        payload = {
            "status": "0000",
            "data": [
                {"currency": "BTC", "net_type": "BTC",
                 "deposit_status": 1, "withdrawal_status": 1},
                {"currency": "KLY", "net_type": "KLY",
                 "deposit_status": 0, "withdrawal_status": 1},
                {"currency": "XYM", "net_type": "XYM",
                 "deposit_status": 0, "withdrawal_status": 1},
            ],
        }

        summary = apply_bithumb_asset_networks(payload, chains, {"BTC"})

        self.assertEqual(summary["market_asset_count"], 1)
        self.assertEqual(summary["asset_count"], 1)
        self.assertFalse(chain_has_current_exchange_listing(chains[0]))
        self.assertFalse(chain_has_current_exchange_listing(chains[1]))


if __name__ == "__main__":
    unittest.main()
