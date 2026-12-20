import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class ExchangeTickerDisplayTests(unittest.TestCase):
    def test_shared_ticker_on_same_network_has_no_exchange_suffix(self):
        chains = [
            {"chain_id": "ethereum", "upbit_assets": {"USDT"},
             "bithumb_assets": {"USDT"}},
        ]
        self.assertEqual(
            app.format_exchange_ticker_display(chains[0], chains),
            "USDT",
        )

    def test_same_ticker_on_different_networks_is_split_by_exchange(self):
        chains = [
            {"chain_id": "ethereum", "upbit_assets": {"USDT"}},
            {"chain_id": "tron", "bithumb_assets": {"USDT"}},
        ]
        self.assertEqual(
            app.format_exchange_ticker_display(chains[0], chains),
            "USDT · 업비트",
        )
        self.assertEqual(
            app.format_exchange_ticker_display(chains[1], chains),
            "USDT · 빗썸",
        )

    def test_single_exchange_listing_does_not_show_redundant_suffix(self):
        chains = [
            {"chain_id": "bitcoin", "upbit_assets": {"BTC"}},
            {"chain_id": "ethereum", "bithumb_assets": {"ONLYB"}},
        ]
        self.assertEqual(app.format_exchange_ticker_display(chains[0], chains), "BTC")
        self.assertEqual(app.format_exchange_ticker_display(chains[1], chains), "ONLYB")

    def test_stale_exchange_mapping_is_hidden_until_that_mapping_is_ready(self):
        chains = [
            {"chain_id": "ethereum", "upbit_assets": {"USDT"},
             "bithumb_assets": {"USDT"}},
            {"chain_id": "tron", "bithumb_assets": {"USDT"}},
        ]
        self.assertEqual(
            app.format_exchange_ticker_display(
                chains[0], chains, upbit_ready=True, bithumb_ready=False
            ),
            "USDT",
        )
        self.assertEqual(
            app.format_exchange_ticker_display(
                chains[1], chains, upbit_ready=True, bithumb_ready=False
            ),
            "",
        )


    def test_single_missing_network_pair_requires_three_confirmations(self):
        previous = {("USDT", "Ethereum"), ("USDT", "Tron"), ("BTC", "Bitcoin")}
        partial = {("USDT", "Ethereum"), ("BTC", "Bitcoin")}
        accepted, pending, count, notice = app.confirm_network_pair_snapshot(
            "업비트", previous, partial
        )
        self.assertEqual(accepted, previous)
        self.assertEqual(pending, partial)
        self.assertEqual(count, 1)
        self.assertIn("기존 감시 연결 보존", notice)

        accepted, pending, count, notice = app.confirm_network_pair_snapshot(
            "업비트", previous, partial, pending, count
        )
        self.assertEqual(accepted, previous)
        self.assertEqual(pending, partial)
        self.assertEqual(count, 2)

        accepted, pending, count, notice = app.confirm_network_pair_snapshot(
            "업비트", previous, partial, pending, count
        )
        self.assertEqual(accepted, partial)
        self.assertIsNone(pending)
        self.assertEqual(count, 0)
        self.assertIn("3회 연속", notice)

    def test_network_pair_addition_is_accepted_without_waiting(self):
        previous = {("USDT", "Ethereum")}
        current = {("USDT", "Ethereum"), ("USDT", "Tron")}
        accepted, pending, count, notice = app.confirm_network_pair_snapshot(
            "업비트", previous, current
        )
        self.assertEqual(accepted, current)
        self.assertIsNone(pending)
        self.assertEqual(count, 0)
        self.assertIsNone(notice)

    def test_real_catalog_iost_uses_exchange_specific_networks(self):
        import json
        catalog_path = Path(__file__).resolve().parents[1] / "chains.json"
        chains = json.loads(catalog_path.read_text(encoding="utf-8"))["chains"]

        # Upbit's public wallet page reports IOST; Bithumb's official
        # asset-network API reports BSC for the same ticker.
        upbit_result = app.apply_upbit_public_wallet_status(
            [{"currency": "IOST", "network_name": "IOST"}],
            {"IOST"},
            chains,
        )
        bithumb_result = app.apply_bithumb_asset_networks(
            {"status": "0000", "data": [{"currency": "IOST", "net_type": "BSC"}]},
            chains,
            {"IOST"},
        )

        by_id = {chain["chain_id"]: chain for chain in chains}
        self.assertEqual(upbit_result["mapped_pair_count"], 1)
        self.assertEqual(bithumb_result["mapped_pair_count"], 1)
        self.assertEqual(by_id["iost"]["upbit_assets"], {"IOST"})
        self.assertEqual(by_id["bnb_smart_chain"]["bithumb_assets"], {"IOST"})
        self.assertEqual(
            app.format_exchange_ticker_display(by_id["iost"], chains),
            "IOST · 업비트",
        )
        self.assertEqual(
            app.format_exchange_ticker_display(by_id["bnb_smart_chain"], chains),
            "IOST · 빗썸",
        )



if __name__ == "__main__":
    unittest.main()
