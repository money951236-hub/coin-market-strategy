import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jwt
import app


class ExchangeWalletStatusTests(unittest.TestCase):
    def test_upbit_token_contains_readonly_auth_fields(self):
        token = app.build_exchange_readonly_token(
            "Upbit", "access", "secret", nonce="fixed-nonce"
        )
        payload = jwt.decode(token, "secret", algorithms=["HS256"])
        self.assertEqual(payload["access_key"], "access")
        self.assertEqual(payload["nonce"], "fixed-nonce")
        self.assertNotIn("query_hash", payload)

    def test_bithumb_token_contains_timestamp(self):
        token = app.build_exchange_readonly_token(
            "Bithumb", "access", "secret", nonce="fixed-nonce", timestamp_ms=123456
        )
        payload = jwt.decode(token, "secret", algorithms=["HS256"])
        self.assertEqual(payload["timestamp"], 123456)

    def test_unknown_exchange_rejected(self):
        with self.assertRaises(ValueError):
            app.build_exchange_readonly_token("Other", "a", "b")

    def test_missing_credentials_rejected(self):
        with self.assertRaises(ValueError):
            app.build_exchange_readonly_token("Upbit", "", "secret")

    def test_wallet_status_keeps_each_network_and_currency(self):
        rows = app.validate_exchange_wallet_status([
            {"currency":"USDT","net_type":"ETH","network_name":"Ethereum",
             "block_state":"normal","block_height":"123","block_elapsed_minutes":"2"},
            {"currency":"USDT","net_type":"TRX","network_name":"Tron",
             "block_state":"delayed","block_height":456,"block_elapsed_minutes":12},
            {"currency":"BAD","net_type":"","block_height":1},
        ])
        self.assertEqual(len(rows), 2)
        self.assertEqual([(r["currency"],r["net_type"]) for r in rows],
                         [("USDT","ETH"),("USDT","TRX")])
        self.assertEqual(rows[1]["block_elapsed_minutes"], 12)

    def test_invalid_height_and_elapsed_are_not_trusted(self):
        rows = app.validate_exchange_wallet_status([
            {"currency":"ABC","net_type":"ABC","block_height":"not-a-number",
             "block_elapsed_minutes":-3}
        ])
        self.assertIsNone(rows[0]["block_height"])
        self.assertIsNone(rows[0]["block_elapsed_minutes"])

    def test_non_list_response_rejected(self):
        with self.assertRaises(ValueError):
            app.validate_exchange_wallet_status({"error":"bad response"})


if __name__ == "__main__":
    unittest.main()
