import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import describe_market_listing_changes


class MarketListingChangeTests(unittest.TestCase):
    def test_first_snapshot_is_baseline_without_notification(self):
        self.assertIsNone(describe_market_listing_changes("업비트", None, {"BTC", "ETH"}))

    def test_reports_new_listings(self):
        message = describe_market_listing_changes("업비트", {"BTC", "ETH"}, {"BTC", "ETH", "BNB"})
        self.assertIn("업비트 거래지원 목록 변경", message)
        self.assertIn("신규 상장: BNB", message)
        self.assertNotIn("거래지원 종료", message)

    def test_reports_delistings(self):
        message = describe_market_listing_changes("빗썸", {"BTC", "MANTRA", "RECALL"}, {"BTC"})
        self.assertIn("거래지원 종료: MANTRA, RECALL", message)
        self.assertNotIn("신규 상장", message)

    def test_reports_additions_and_removals_together(self):
        message = describe_market_listing_changes("업비트", {"BTC", "OLD"}, {"BTC", "NEW"})
        self.assertIn("신규 상장: NEW", message)
        self.assertIn("거래지원 종료: OLD", message)

    def test_ignores_unchanged_snapshot(self):
        self.assertIsNone(describe_market_listing_changes("빗썸", {"BTC", "ETH"}, {"ETH", "BTC"}))


if __name__ == "__main__":
    unittest.main()
