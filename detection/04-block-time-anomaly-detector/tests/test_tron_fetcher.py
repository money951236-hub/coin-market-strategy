import unittest

from src.chain_monitor import _fetch_tron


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


class TronFetcherTests(unittest.TestCase):
    def setUp(self):
        self.payload = {
            "blockID": "block-hash",
            "block_header": {
                "raw_data": {
                    "number": 88904146,
                    "timestamp": 1797420000000,
                }
            },
        }

    def test_reads_fullnode_block_height_and_timestamp(self):
        client = FakeClient(self.payload)
        block = _fetch_tron(client, "https://tron-rpc.publicnode.com")
        self.assertEqual(block.height, 88904146)
        self.assertEqual(block.timestamp, 1797420000.0)
        self.assertEqual(
            client.calls[0][0],
            "https://tron-rpc.publicnode.com/wallet/getnowblock",
        )

    def test_uses_solidified_endpoint_for_solidified_host(self):
        client = FakeClient(self.payload)
        _fetch_tron(client, "https://tron-solidity-rpc.publicnode.com")
        self.assertEqual(
            client.calls[0][0],
            "https://tron-solidity-rpc.publicnode.com/walletsolidity/getnowblock",
        )

    def test_rejects_response_without_block_header(self):
        client = FakeClient({"blockID": "missing-header"})
        with self.assertRaisesRegex(ValueError, "valid block header"):
            _fetch_tron(client, "https://tron-rpc.publicnode.com")


if __name__ == "__main__":
    unittest.main()
