import unittest

from src.chain_monitor import BlockInfo, ChainMonitor


class FakeResponse:
    def __init__(self, result):
        self._result = result

    def raise_for_status(self):
        return None

    def json(self):
        return {"result": self._result}


class FakeEvmClient:
    def __init__(self, chain_id):
        self.chain_id = chain_id

    def post(self, url, json, timeout):
        return FakeResponse(self.chain_id)


class RpcFallbackTests(unittest.TestCase):
    def make_monitor(self, endpoints):
        monitor = ChainMonitor({
            "chain_id": "test-chain",
            "name": "Test Chain",
            "ticker": "TST",
            "rpc_type": "evm",
            "rpc_endpoints": endpoints,
            "avg_block_time": 5,
        }, client=object())
        return monitor

    def test_prefers_highest_height_from_all_successful_endpoints(self):
        monitor = self.make_monitor(["stale", "fresh"])
        def fake_fetcher(_client, endpoint):
            height = 100 if endpoint == "stale" else 105
            return BlockInfo(height=height, timestamp=1000 + height, chain_id="")
        monitor._fetcher = fake_fetcher

        result = monitor._fetch_latest_block()
        self.assertEqual(result.height, 105)

    def test_uses_available_endpoint_when_another_fails(self):
        monitor = self.make_monitor(["offline", "online"])
        def fake_fetcher(_client, endpoint):
            if endpoint == "offline":
                raise RuntimeError("offline")
            return BlockInfo(height=42, timestamp=1042, chain_id="")
        monitor._fetcher = fake_fetcher

        result = monitor._fetch_latest_block()
        self.assertEqual(result.height, 42)

    def test_rejects_rpc_endpoint_on_wrong_evm_network(self):
        monitor = self.make_monitor(["wrong-network"])
        monitor.expected_chain_id = 1
        monitor._client = FakeEvmClient("0x89")  # Polygon, not Ethereum
        monitor._fetcher = lambda *_args: BlockInfo(height=999, timestamp=1999, chain_id="")

        self.assertIsNone(monitor._fetch_latest_block())

    def test_returns_none_when_all_endpoints_fail(self):
        monitor = self.make_monitor(["offline-a", "offline-b"])
        def fake_fetcher(_client, endpoint):
            raise RuntimeError("offline")
        monitor._fetcher = fake_fetcher

        self.assertIsNone(monitor._fetch_latest_block())


if __name__ == "__main__":
    unittest.main()
