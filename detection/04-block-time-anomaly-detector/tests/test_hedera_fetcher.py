"""Unit tests for Hedera Mirror Node block fetching."""
import unittest

from src.chain_monitor import _fetch_hedera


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
        self.requested_params = None

    def get(self, url, params, timeout):
        self.requested_url = url
        self.requested_params = params
        return FakeResponse(self.payload)


class HederaFetcherTests(unittest.TestCase):
    def test_reads_latest_block_and_consensus_timestamp(self):
        client = FakeClient({
            "blocks": [{
                "number": 103518200,
                "timestamp": {
                    "from": "1797261471.319303104",
                    "to": "1797261473.419974104",
                },
            }]
        })
        block = _fetch_hedera(client, "https://mainnet-public.mirrornode.hedera.com/")
        self.assertEqual(
            client.requested_url,
            "https://mainnet-public.mirrornode.hedera.com/api/v1/blocks",
        )
        self.assertEqual(client.requested_params, {"limit": 1, "order": "desc"})
        self.assertEqual(block.height, 103518200)
        self.assertEqual(block.timestamp, 1797261473.419974104)

    def test_rejects_empty_latest_block_response(self):
        client = FakeClient({"blocks": []})
        with self.assertRaises(ValueError):
            _fetch_hedera(client, "https://mainnet-public.mirrornode.hedera.com")


if __name__ == "__main__":
    unittest.main()
