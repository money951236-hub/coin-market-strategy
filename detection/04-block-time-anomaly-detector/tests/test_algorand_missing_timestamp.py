"""Regression tests for Algorand providers that omit block timestamps."""
from unittest.mock import Mock

from src.chain_monitor import _fetch_algorand


def test_algorand_missing_timestamp_uses_local_clock_sentinel():
    client = Mock()
    status_response = Mock()
    status_response.json.return_value = {"last-round": 123}
    block_response = Mock()
    block_response.json.return_value = {"block": {}}
    client.get.side_effect = [status_response, block_response]

    block = _fetch_algorand(client, "https://algorand.example")

    assert block.height == 123
    assert block.timestamp == 0.0


def test_algorand_present_timestamp_is_preserved():
    client = Mock()
    status_response = Mock()
    status_response.json.return_value = {"last-round": 124}
    block_response = Mock()
    block_response.json.return_value = {"block": {"ts": 1700000000}}
    client.get.side_effect = [status_response, block_response]

    block = _fetch_algorand(client, "https://algorand.example")

    assert block.height == 124
    assert block.timestamp == 1700000000.0
