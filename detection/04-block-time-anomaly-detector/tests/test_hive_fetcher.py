import unittest
from datetime import datetime, timezone

from src.chain_monitor import _fetch_hive


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeClient:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def post(self, url, json, timeout):
        self.calls.append((url, json, timeout))
        return FakeResponse(self.payload)


class HiveFetcherTests(unittest.TestCase):
    def test_reads_head_block_and_utc_timestamp(self):
        client = FakeClient({
            "jsonrpc": "2.0",
            "result": {
                "head_block_number": 112555789,
                "time": "2026-12-16T09:00:00",
            },
            "id": 1,
        })
        block = _fetch_hive(client, "https://api.hive.blog")
        expected = datetime(2026, 12, 16, 9, 0, 0, tzinfo=timezone.utc).timestamp()
        self.assertEqual(block.height, 112555789)
        self.assertEqual(block.timestamp, expected)
        self.assertEqual(
            client.calls[0][1]["method"],
            "condenser_api.get_dynamic_global_properties",
        )

    def test_rejects_missing_dynamic_global_properties(self):
        client = FakeClient({"jsonrpc": "2.0", "result": None, "id": 1})
        with self.assertRaisesRegex(ValueError, "dynamic global properties"):
            _fetch_hive(client, "https://api.hive.blog")

    def test_rejects_missing_head_fields(self):
        client = FakeClient({"result": {"head_block_number": 10}})
        with self.assertRaisesRegex(ValueError, "head block number or time"):
            _fetch_hive(client, "https://api.hive.blog")


if __name__ == "__main__":
    unittest.main()
