import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class CantonGroftyStatusTests(unittest.TestCase):
    def test_reports_indexer_health_and_lag_as_supplementary_only(self):
        client = Mock()
        client.get.return_value = FakeResponse({
            "sourcesHealthy": 3,
            "sourcesTotal": 3,
            "coverage": {
                "complete": True,
                "liveRecordTime": "2026-12-15T02:07:38.790799Z",
                "lagSeconds": 16,
            },
        })
        detail = app.canton_grofty_status(client)
        self.assertIn("인덱서 3/3 정상", detail)
        self.assertIn("지연 16초", detail)
        self.assertIn("체인 중단 판정에는 사용하지 않음", detail)
        client.get.assert_called_once_with("https://ccscan.grofty.cc/api/v1/status")

    def test_rejects_missing_coverage(self):
        client = Mock()
        client.get.return_value = FakeResponse({"sourcesHealthy": 3, "sourcesTotal": 3})
        with self.assertRaisesRegex(ValueError, "coverage"):
            app.canton_grofty_status(client)

    def test_rejects_invalid_source_counts(self):
        client = Mock()
        client.get.return_value = FakeResponse({
            "sourcesHealthy": 4,
            "sourcesTotal": 3,
            "coverage": {"complete": True, "lagSeconds": 10},
        })
        with self.assertRaisesRegex(ValueError, "ranges"):
            app.canton_grofty_status(client)


if __name__ == "__main__":
    unittest.main()
