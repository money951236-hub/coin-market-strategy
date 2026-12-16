"""Tests for the Dogecoin JSON-RPC block fetcher."""

import unittest

from src.chain_monitor import _fetch_dogecoin


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeDogecoinClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, json, timeout):
        self.calls.append((url, json, timeout))
        return FakeResponse(self.responses.pop(0))


class DogecoinFetcherTests(unittest.TestCase):
    def test_fetches_height_hash_and_block_timestamp(self):
        client = FakeDogecoinClient([
            {"result": 6500000, "error": None},
            {"result": "best-block-hash", "error": None},
            {"result": {"time": 1797000000}, "error": None},
        ])

        block = _fetch_dogecoin(client, "https://dogecoin.drpc.org")

        self.assertEqual(block.height, 6500000)
        self.assertEqual(block.timestamp, 1797000000.0)
        self.assertEqual(block.chain_id, "")
        self.assertEqual(
            [call[1]["method"] for call in client.calls],
            ["getblockcount", "getblockhash", "getblock"],
        )
        self.assertEqual(client.calls[1][1]["params"], [6500000])
        self.assertEqual(client.calls[2][1]["params"], ["best-block-hash", 1])

    def test_rejects_json_rpc_error(self):
        client = FakeDogecoinClient([
            {"result": None, "error": {"code": -1, "message": "unavailable"}},
        ])
        with self.assertRaisesRegex(ValueError, "Dogecoin RPC error"):
            _fetch_dogecoin(client, "https://dogecoin.drpc.org")

    def test_rejects_missing_block_timestamp(self):
        client = FakeDogecoinClient([
            {"result": 6500000, "error": None},
            {"result": "best-block-hash", "error": None},
            {"result": {"hash": "best-block-hash"}, "error": None},
        ])
        with self.assertRaisesRegex(ValueError, "without timestamp"):
            _fetch_dogecoin(client, "https://dogecoin.drpc.org")


if __name__ == "__main__":
    unittest.main()
