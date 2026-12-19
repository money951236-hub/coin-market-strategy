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


if __name__ == "__main__":
    unittest.main()
