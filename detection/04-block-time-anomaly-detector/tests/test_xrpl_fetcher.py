import unittest

from src.chain_monitor import _fetch_xrpl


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


class XrplFetcherTests(unittest.TestCase):
    def test_reads_latest_validated_ledger_sequence(self):
        client = FakeClient({
            "result": {
                "status": "success",
                "info": {"validated_ledger": {"seq": 98765432}}
            }
        })
        block = _fetch_xrpl(client, "https://xrplcluster.com/")
        self.assertEqual(block.height, 98765432)
        self.assertEqual(block.timestamp, 0.0)
        self.assertEqual(client.calls[0][1]["method"], "server_info")

    def test_rejects_response_without_validated_ledger(self):
        client = FakeClient({
            "result": {"status": "success", "info": {"closed_ledger": {"seq": 12}}}
        })
        with self.assertRaisesRegex(ValueError, "validated ledger"):
            _fetch_xrpl(client, "https://xrplcluster.com/")

    def test_rejects_nonpositive_ledger_sequence(self):
        client = FakeClient({
            "result": {
                "status": "success",
                "info": {"validated_ledger": {"seq": 0}}
            }
        })
        with self.assertRaisesRegex(ValueError, "positive"):
            _fetch_xrpl(client, "https://xrplcluster.com/")


if __name__ == "__main__":
    unittest.main()
