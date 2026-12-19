import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class NewlyListedAssetCoverageTests(unittest.TestCase):
    def setUp(self):
        self.market = {f"COIN{i:02d}" for i in range(20)}
        self.market.add("NEW")
        self.chains = [
            {"chain_id": "ethereum", "ticker": "ETH", "upbit_assets": {"OLD_UPBIT"},
             "bithumb_assets": {"OLD_BITHUMB"}}
        ]

    def test_upbit_new_listing_without_public_network_row_is_not_guessed_or_attached(self):
        rows = [
            {"currency": ticker, "network_name": "Ethereum", "block_state": "normal"}
            for ticker in sorted(self.market - {"NEW"})
        ]
        result = app.apply_upbit_public_wallet_status(rows, self.market, self.chains)

        self.assertEqual(result["market_coverage_ratio"], 0.9524)
        self.assertEqual(self.chains[0]["upbit_assets"], self.market - {"NEW"})
        self.assertNotIn("NEW", self.chains[0]["upbit_assets"])
        self.assertEqual(self.chains[0]["bithumb_assets"], {"OLD_BITHUMB"})

    def test_bithumb_new_listing_without_network_row_is_not_guessed_or_attached(self):
        payload = {
            "status": "0000",
            "data": [
                {"currency": ticker, "net_type": "ETH"}
                for ticker in sorted(self.market - {"NEW"})
            ],
        }
        result = app.apply_bithumb_asset_networks(payload, self.chains, self.market)

        self.assertEqual(result["market_coverage_ratio"], 0.9524)
        self.assertEqual(self.chains[0]["bithumb_assets"], self.market - {"NEW"})
        self.assertNotIn("NEW", self.chains[0]["bithumb_assets"])
        self.assertEqual(self.chains[0]["upbit_assets"], {"OLD_UPBIT"})

    def test_thin_network_response_preserves_last_known_good_exchange_mapping(self):
        market = {f"COIN{i:02d}" for i in range(30)} | {"NEW"}
        rows = [
            {"currency": ticker, "network_name": "Ethereum"}
            for ticker in sorted(list(market)[:28])
        ]
        chain = {"chain_id": "ethereum", "upbit_assets": {"LAST_GOOD"}}
        with self.assertRaisesRegex(ValueError, "기존 감시 연결을 보존"):
            app.apply_upbit_public_wallet_status(rows, market, [chain])
        self.assertEqual(chain["upbit_assets"], {"LAST_GOOD"})

    def test_new_asset_is_not_added_to_any_chain_by_matching_its_ticker(self):
        chains = [
            {"chain_id": "ethereum", "ticker": "ETH"},
            {"chain_id": "bitcoin", "ticker": "BTC"},
        ]
        payload = {
            "status": "0000",
            "data": [{"currency": "NEW", "net_type": "NEW"}],
        }
        result = app.apply_bithumb_asset_networks(payload, chains, {"NEW"})
        self.assertEqual(result["mapped_pair_count"], 0)
        self.assertEqual(result["unmapped_pairs"], ["NEW / NEW"])
        self.assertTrue(all("bithumb_assets" not in chain for chain in chains))


    def test_new_unmapped_notice_does_not_refer_to_removed_list_button(self):
        notice = app.describe_new_unmapped_networks(
            "업비트", set(), {f"COIN{i:02d} / UNKNOWN" for i in range(35)}
        )
        self.assertIn("새 미연결 자산·네트워크 조합 35개 발견", notice)
        self.assertIn("그 외 5개도 미연결 상태", notice)
        self.assertNotIn("목록 버튼", notice)
        self.assertIn("감시 대상에 포함되지 않았습니다", notice)

    def test_first_unmapped_snapshot_does_not_trigger_new_item_popup(self):
        self.assertIsNone(
            app.describe_new_unmapped_networks("빗썸", None, {"IOST / BSC"})
        )


if __name__ == "__main__":
    unittest.main()
