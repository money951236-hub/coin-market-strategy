import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class ExchangeWalletStatusTests(unittest.TestCase):
    def test_upbit_token_contains_readonly_auth_fields(self):
        token = app.build_exchange_readonly_token("Upbit", "access", "secret", nonce="fixed")
        payload = app.jwt.decode(token, "secret", algorithms=["HS512"])
        self.assertEqual(payload["access_key"], "access")
        self.assertEqual(payload["nonce"], "fixed")
        self.assertNotIn("query_hash", payload)

    def test_bithumb_token_contains_timestamp(self):
        token = app.build_exchange_readonly_token(
            "Bithumb", "access", "secret", nonce="fixed", timestamp_ms=123456
        )
        payload = app.jwt.decode(token, "secret", algorithms=["HS256"])
        self.assertEqual(payload["timestamp"], 123456)

    def test_unknown_exchange_and_missing_credentials_rejected(self):
        with self.assertRaises(ValueError):
            app.build_exchange_readonly_token("Other", "a", "b")
        with self.assertRaises(ValueError):
            app.build_exchange_readonly_token("Upbit", "", "secret")

    def test_validator_preserves_multiple_networks_for_same_asset(self):
        rows = app.validate_exchange_wallet_status([
            {"currency":"USDT","net_type":"ETH","network_name":"Ethereum",
             "block_state":"normal","block_height":"123","block_elapsed_minutes":"2"},
            {"currency":"USDT","net_type":"TRX","network_name":"Tron",
             "block_state":"delayed","block_height":456,"block_elapsed_minutes":12},
            {"currency":"BAD","net_type":"","block_height":1},
        ])
        self.assertEqual([(r["currency"],r["net_type"]) for r in rows],
                         [("USDT","ETH"),("USDT","TRX")])
        self.assertEqual(rows[1]["block_elapsed_minutes"], 12)

    def test_invalid_height_and_elapsed_are_not_trusted(self):
        rows = app.validate_exchange_wallet_status([
            {"currency":"ABC","net_type":"ABC","block_height":"bad",
             "block_elapsed_minutes":-3}
        ])
        self.assertIsNone(rows[0]["block_height"])
        self.assertIsNone(rows[0]["block_elapsed_minutes"])

    def test_fractional_negative_and_malformed_numeric_fields_are_rejected(self):
        rows = app.validate_exchange_wallet_status([
            {"currency":"DECIMAL","net_type":"ETH","block_height":"1.2",
             "block_elapsed_minutes":"2.5"},
            {"currency":"NEGATIVE","net_type":"ETH","block_height":-1,
             "block_elapsed_minutes":-2},
            {"currency":"FLOAT","net_type":"ETH","block_height":123.9,
             "block_elapsed_minutes":1.9},
            {"currency":"TEXT","net_type":"ETH","block_height":"height 123",
             "block_elapsed_minutes":"3 min"},
            {"currency":"BOOL","net_type":"ETH","block_height":True,
             "block_elapsed_minutes":False},
        ])
        self.assertEqual(len(rows), 5)
        for row in rows:
            with self.subTest(currency=row["currency"]):
                self.assertIsNone(row["block_height"])
                self.assertIsNone(row["block_elapsed_minutes"])

    def test_grouped_integer_height_is_parsed_without_changing_its_value(self):
        rows = app.validate_exchange_wallet_status([
            {"currency":"ABC","net_type":"ETH","block_height":"1,234",
             "block_elapsed_minutes":"12"}
        ])
        self.assertEqual(rows[0]["block_height"], 1234)
        self.assertEqual(rows[0]["block_elapsed_minutes"], 12)

    def test_non_list_response_rejected(self):
        with self.assertRaises(ValueError):
            app.validate_exchange_wallet_status({"error":"bad response"})

    def test_network_summary_groups_assets_by_exact_net_type(self):
        chains = [
            {"chain_id":"ethereum","ticker":"ETH","name":"Ethereum",
             "avg_block_time":12,"stall_multiplier":3,"minimum_stall_seconds":600},
        ]
        rows = app.validate_exchange_wallet_status([
            {"currency":"ETH","net_type":"ETH","network_name":"Ethereum",
             "block_state":"normal","block_height":100,"block_elapsed_minutes":1},
            {"currency":"USDT","net_type":"ETH","network_name":"Ethereum",
             "block_state":"normal","block_height":100,"block_elapsed_minutes":1},
            {"currency":"USDT","net_type":"TRX","network_name":"Tron",
             "block_state":"delayed","block_height":200,"block_elapsed_minutes":12},
        ])
        groups = app.summarize_exchange_network_status("Upbit", rows, chains)
        self.assertEqual(len(groups), 2)
        eth = next(g for g in groups if g["net_type"] == "ETH")
        trx = next(g for g in groups if g["net_type"] == "TRX")
        self.assertEqual(eth["currencies"], ["ETH", "USDT"])
        self.assertEqual(eth["chain_id"], "ethereum")
        self.assertFalse(eth["alert"])
        self.assertTrue(trx["alert"])
        self.assertIsNone(trx["chain_id"])

    def test_inactive_status_alerts_even_without_elapsed_time(self):
        group = app.summarize_exchange_network_status("Bithumb", [
            {"currency":"ABC","net_type":"ABC","network_name":"ABC",
             "block_state":"inactive","block_height":None,"block_elapsed_minutes":None}
        ], [])
        self.assertTrue(group[0]["alert"])


if __name__ == "__main__":
    unittest.main()
