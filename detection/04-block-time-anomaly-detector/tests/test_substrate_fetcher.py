"""Tests for Substrate JSON-RPC and public Sidecar REST block fetchers."""

import unittest

from src.chain_monitor import _fetch_substrate


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


class FakeSubstrateClient:
    def __init__(self, get_payload=None, post_payload=None):
        self.get_payload = get_payload
        self.post_payload = post_payload
        self.get_calls = []
        self.post_calls = []

    def get(self, url, timeout):
        self.get_calls.append((url, timeout))
        return FakeResponse(self.get_payload)

    def post(self, url, json, timeout):
        self.post_calls.append((url, json, timeout))
        return FakeResponse(self.post_payload)


class SubstrateFetcherTests(unittest.TestCase):
    def test_reads_public_sidecar_rest_head(self):
        client = FakeSubstrateClient(get_payload={"number": "123456", "hash": "0xabc"})
        block = _fetch_substrate(
            client,
            "https://polkadot-asset-hub-public-sidecar.parity-chains.parity.io/blocks/head",
        )
        self.assertEqual(block.height, 123456)
        self.assertEqual(block.timestamp, 0.0)
        self.assertEqual(len(client.get_calls), 1)
        self.assertEqual(client.post_calls, [])

    def test_reads_standard_substrate_json_rpc_header(self):
        client = FakeSubstrateClient(
            post_payload={"jsonrpc": "2.0", "result": {"number": "0x1e240"}}
        )
        block = _fetch_substrate(client, "https://asset-hub.selvagelabs.io")
        self.assertEqual(block.height, 123456)
        self.assertEqual(block.timestamp, 0.0)
        self.assertEqual(client.get_calls, [])
        self.assertEqual(client.post_calls[0][1]["method"], "chain_getHeader")

    def test_rejects_malformed_sidecar_response(self):
        client = FakeSubstrateClient(get_payload={"hash": "0xabc"})
        with self.assertRaisesRegex(ValueError, "no block number"):
            _fetch_substrate(client, "https://example.test/blocks/head")

    def test_rejects_malformed_json_rpc_response(self):
        client = FakeSubstrateClient(post_payload={"result": None})
        with self.assertRaisesRegex(ValueError, "no block header"):
            _fetch_substrate(client, "https://example.test")


if __name__ == "__main__":
    unittest.main()
