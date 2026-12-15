import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit_exchange_coverage import build_coverage_report, extract_asset_tickers


class ExchangeCoverageAuditTests(unittest.TestCase):
    def test_extracts_unique_base_assets_from_market_pairs(self):
        markets = [
            {"market": "KRW-BTC"},
            {"market": "BTC-BTC"},
            {"market": "KRW-ETH"},
        ]
        self.assertEqual(extract_asset_tickers(markets), ["BTC", "ETH"])

    def test_reports_candidates_without_claiming_verified_network_mapping(self):
        chains = [
            {"chain_id": "ethereum", "tickers_affected": ["ETH", "USDT"]},
            {"chain_id": "tron", "tickers_affected": ["TRX", "USDT"]},
        ]
        report = build_coverage_report(
            {"Upbit": [{"market": "KRW-ETH"}, {"market": "KRW-USDT"}, {"market": "KRW-XYZ"}]},
            chains,
        )
        data = report["exchanges"]["Upbit"]
        self.assertEqual(data["counts"], {"candidate": 1, "ambiguous": 1, "unmapped": 1})
        usdt = next(row for row in data["assets"] if row["ticker"] == "USDT")
        self.assertEqual(usdt["status"], "ambiguous")
        self.assertEqual(usdt["candidate_chain_ids"], ["ethereum", "tron"])
        self.assertIn("not verified network mappings", report["important_limitation"])

    def test_does_not_assign_any_chain_for_unmapped_ticker(self):
        report = build_coverage_report(
            {"Bithumb": [{"market": "KRW-NEWCOIN"}]},
            [{"chain_id": "ethereum", "tickers_affected": ["ETH"]}],
        )
        row = report["exchanges"]["Bithumb"]["assets"][0]
        self.assertEqual(row["status"], "unmapped")
        self.assertEqual(row["candidate_chain_ids"], [])


if __name__ == "__main__":
    unittest.main()
