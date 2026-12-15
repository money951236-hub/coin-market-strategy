import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class RetryAfterParsingTests(unittest.TestCase):
    def test_delta_seconds(self):
        self.assertEqual(app.parse_retry_after_seconds("120"), 120)

    def test_http_date(self):
        now = datetime(2026, 12, 15, 2, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(
            app.parse_retry_after_seconds("Tue, 15 Dec 2026 02:01:30 GMT", now=now),
            90,
        )

    def test_http_date_rounds_up_partial_seconds(self):
        now = datetime(2026, 12, 15, 2, 0, 0, 500000, tzinfo=timezone.utc)
        self.assertEqual(
            app.parse_retry_after_seconds("Tue, 15 Dec 2026 02:00:01 GMT", now=now),
            1,
        )

    def test_past_date_returns_zero(self):
        now = datetime(2026, 12, 15, 2, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(
            app.parse_retry_after_seconds("Tue, 15 Dec 2026 01:59:00 GMT", now=now),
            0,
        )

    def test_missing_or_invalid_value_returns_zero(self):
        self.assertEqual(app.parse_retry_after_seconds(None), 0)
        self.assertEqual(app.parse_retry_after_seconds("unknown"), 0)


if __name__ == "__main__":
    unittest.main()
