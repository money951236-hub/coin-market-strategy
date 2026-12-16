import unittest

from src.network_mapper import build_coverage_report


class NetworkMapperTests(unittest.TestCase):
    def test_exact_market_mapping(self):
        markets = [
            {"exchange": "Upbit", "market": "KRW-ABC", "ticker": "ABC"},
            {"exchange": "Bithumb", "market": "KRW-ABC", "ticker": "ABC"},
        ]
        mappings = [{
            "exchange": "Upbit",
            "market": "KRW-ABC",
            "network_id": "chain-a",
            "mapping_type": "native",
            "confidence": "high",
            "verification_source": "official docs",
            "verified_at": "2026-12-16",
        }]
        report = build_coverage_report(markets, mappings, {"chain-a"})
        self.assertEqual(report["mapped"], 1)
        self.assertEqual(report["unmapped"], 1)
        self.assertEqual(report["markets"][0]["network_id"], "chain-a")
        self.assertIsNone(report["markets"][1]["network_id"])

    def test_ticker_only_match_is_not_accepted(self):
        markets = [{"exchange": "Upbit", "market": "KRW-ABC", "ticker": "ABC"}]
        mapping = [{
            "exchange": "Upbit", "ticker": "ABC", "network_id": "chain-a",
            "mapping_type": "native", "confidence": "high",
            "verification_source": "official docs", "verified_at": "2026-12-16",
        }]
        report = build_coverage_report(markets, mapping, {"chain-a"})
        self.assertEqual(report["unmapped"], 1)

    def test_duplicate_mapping_is_ambiguous(self):
        markets = [{"exchange": "Upbit", "market": "KRW-ABC", "ticker": "ABC"}]
        base = {
            "exchange": "Upbit", "market": "KRW-ABC",
            "mapping_type": "token", "confidence": "high",
            "verification_source": "official docs", "verified_at": "2026-12-16",
        }
        report = build_coverage_report(
            markets,
            [{**base, "network_id": "chain-a"}, {**base, "network_id": "chain-b"}],
        )
        self.assertEqual(report["ambiguous"], 1)
        self.assertIsNone(report["markets"][0]["network_id"])

    def test_medium_confidence_requires_review(self):
        markets = [{"exchange": "Upbit", "market": "KRW-ABC", "ticker": "ABC"}]
        mapping = [{
            "exchange": "Upbit", "market": "KRW-ABC", "network_id": "chain-a",
            "mapping_type": "token", "confidence": "medium",
            "verification_source": "project docs", "verified_at": "2026-12-16",
        }]
        report = build_coverage_report(markets, mapping, {"chain-a"})
        self.assertEqual(report["needs_review"], 1)

    def test_mapping_to_unconfigured_network_is_not_counted(self):
        markets = [{"exchange": "Upbit", "market": "KRW-ABC", "ticker": "ABC"}]
        mapping = [{
            "exchange": "Upbit", "market": "KRW-ABC", "network_id": "chain-missing",
            "mapping_type": "native", "confidence": "high",
            "verification_source": "official docs", "verified_at": "2026-12-16",
        }]
        report = build_coverage_report(markets, mapping, {"chain-a"})
        self.assertEqual(report["network_not_monitored"], 1)
        self.assertEqual(report["mapped"], 0)
        self.assertIsNone(report["markets"][0]["network_id"])


if __name__ == "__main__":
    unittest.main()
