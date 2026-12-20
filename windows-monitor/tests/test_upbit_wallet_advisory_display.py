import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class UpbitWalletAdvisoryDisplayTests(unittest.TestCase):
    def test_inactive_exchange_wallet_state_is_explicitly_not_chain_health(self):
        text = app.format_upbit_public_status_advisory({
            "status": "inactive",
            "elapsed_minutes_max": 5628,
        })
        self.assertIn("업비트 입출금 페이지 참고", text)
        self.assertIn("체인 상태와 별개", text)
        self.assertIn("비활성", text)
        self.assertIn("5628분", text)

    def test_delayed_exchange_wallet_state_is_explicitly_advisory(self):
        text = app.format_upbit_public_status_advisory({"status": "delayed"})
        self.assertIn("체인 상태와 별개", text)
        self.assertIn("지연", text)

    def test_mixed_state_lists_only_affected_assets(self):
        text = app.format_upbit_public_status_advisory({
            "status": "mixed",
            "inactive_currencies": ["BBB", "AAA"],
            "delayed_currencies": ["CCC", "AAA"],
        })
        self.assertIn("코인별 상태 혼합", text)
        self.assertIn("(AAA, BBB, CCC)", text)
        self.assertIn("체인 상태와 별개", text)

    def test_normal_unknown_or_missing_status_adds_no_advisory(self):
        for status in (None, {}, {"status": "normal"}, {"status": "unknown"}):
            with self.subTest(status=status):
                self.assertEqual(app.format_upbit_public_status_advisory(status), "")


if __name__ == "__main__":
    unittest.main()
