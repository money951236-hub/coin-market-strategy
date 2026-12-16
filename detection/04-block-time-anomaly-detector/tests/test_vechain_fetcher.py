"""Unit tests for VeChainThor's REST block fetcher."""
import unittest

from src.chain_monitor import _fetch_vechain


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
        self.requested_url = None

    def get(self, url, timeout):
        self.requested_url = url
        return FakeResponse(self.payload)


class VeChainFetcherTests(unittest.TestCase):
    def test_reads_best_block_height_and_utc_timestamp(self):
        client = FakeClient({
            "number": 123456,
            "timestamp": "2026-12-16T08:30:00.000Z",
        })
        block = _fetch_vechain(client, "https://mainnet.vechain.org/")
        self.assertEqual(client.requested_url, "https://mainnet.vechain.org/blocks/best")
        self.assertEqual(block.height, 123456)
        self.assertGreater(block.timestamp, 0)

    def test_rejects_incomplete_block_response(self):
        client = FakeClient({"number": 123456})
        with self.assertRaises(ValueError):
            _fetch_vechain(client, "https://mainnet.vechain.org")


if __name__ == "__main__":
    unittest.main()
