import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import describe_market_listing_changes, describe_new_unmapped_networks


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


    def test_first_unmapped_snapshot_is_baseline(self):
        self.assertIsNone(describe_new_unmapped_networks("업비트", None, ["ABC / NewChain"]))

    def test_notifies_only_new_unmapped_pairs(self):
        message = describe_new_unmapped_networks(
            "빗썸",
            ["BTC / Ethereum"],
            ["BTC / Ethereum", "NEW / UnknownChain"],
        )
        self.assertIn("새 미연결 자산·네트워크 조합 1개 발견", message)
        self.assertIn("NEW / UnknownChain", message)
        self.assertIn("아직 블록 감시 대상에 포함되지 않았습니다.", message)

    def test_no_notice_when_unmapped_pairs_are_unchanged_or_removed(self):
        self.assertIsNone(describe_new_unmapped_networks(
            "빗썸", ["BTC / Ethereum", "OLD / Chain"], ["BTC / Ethereum"]
        ))

    def test_limits_popup_preview_but_reports_total(self):
        previous = []
        current = [f"COIN{i} / Chain{i}" for i in range(35)]
        message = describe_new_unmapped_networks("업비트", previous, current)
        self.assertIn("새 미연결 자산·네트워크 조합 35개 발견", message)
        self.assertIn("외 5개", message)


if __name__ == "__main__":
    unittest.main()
