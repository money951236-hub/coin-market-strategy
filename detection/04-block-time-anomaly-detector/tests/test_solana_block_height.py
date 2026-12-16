"""Regression tests for Solana's produced-block-height monitoring."""
from unittest.mock import Mock

from src.chain_monitor import _fetch_solana


def test_solana_fetches_finalized_block_height_not_slot():
    client = Mock()
    response = Mock()
    response.json.return_value = {"jsonrpc": "2.0", "result": 123456}
    client.post.return_value = response

    block = _fetch_solana(client, "https://solana-rpc.example")

    client.post.assert_called_once_with(
        "https://solana-rpc.example",
        json={
            "jsonrpc": "2.0",
            "method": "getBlockHeight",
            "params": [{"commitment": "finalized"}],
            "id": 1,
        },
        timeout=10.0,
    )
    response.raise_for_status.assert_called_once_with()
    assert block.height == 123456
    # No RPC block timestamp is returned; ChainMonitor uses its local
    # height-change clock rather than treating skipped slots as blocks.
    assert block.timestamp == 0.0
