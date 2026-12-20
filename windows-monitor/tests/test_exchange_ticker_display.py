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


if __name__ == "__main__":
    unittest.main()
