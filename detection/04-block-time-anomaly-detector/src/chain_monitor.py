"""
Block time anomaly detector — chain monitor module.

Polls the latest block from a chain's RPC endpoint, calculates time since
the last block, and detects anomalies at 3 severity levels:
  Level 1 (Warning):  block_time > avg * 2
  Level 2 (Alert):    elapsed > avg * 5
  Level 3 (Critical): elapsed > avg * 10 OR elapsed > 60s absolute
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

import httpx

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
REQUEST_TIMEOUT = 10.0  # seconds


class AnomalyLevel(str, Enum):
    NONE = "none"
    WARNING = "warning"
    ALERT = "alert"
    CRITICAL = "critical"


@dataclass
class BlockInfo:
    height: int
    timestamp: float  # unix epoch seconds
    chain_id: str
    fetched_at: float = field(default_factory=time.time)


@dataclass
class ChainStatus:
    chain_id: str
    chain_name: str
    ticker: str
    rpc_type: str
    latest_block: BlockInfo | None = None
    previous_block: BlockInfo | None = None
    avg_block_time: float = 6.0
    anomaly_level: AnomalyLevel = AnomalyLevel.NONE
    seconds_since_last_block: float = 0.0
    error: str | None = None
    rpc_success_count: int = 0
    rpc_endpoint_count: int = 0
    rpc_heights_agree: bool = False


# ---------------------------------------------------------------------------
# RPC Fetchers — one per chain type
# ---------------------------------------------------------------------------

def _fetch_tendermint(client: httpx.Client, url: str) -> BlockInfo:
    """Fetch latest block from a Tendermint/CometBFT RPC node."""
    resp = client.get(f"{url}/status", timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()

    # Some chains (e.g. Sei v2) return data at top level without "result" wrapper
    if "result" in data:
        sync_info = data["result"]["sync_info"]
    else:
        sync_info = data["sync_info"]
    height = int(sync_info["latest_block_height"])
    ts_str = sync_info["latest_block_time"]

    # Parse ISO timestamp — Tendermint timestamps include nanoseconds
    # Truncate to microseconds for Python compatibility
    if "." in ts_str:
        parts = ts_str.split(".")
        frac = parts[1].rstrip("Z")
        frac = frac[:6]  # keep up to microseconds
        ts_str = f"{parts[0]}.{frac}Z"
    ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
    return BlockInfo(height=height, timestamp=ts.timestamp(), chain_id="")


def _fetch_evm_chain_id(client: httpx.Client, url: str) -> int:
    """Read the EVM chain ID so a misconfigured RPC cannot masquerade as another chain."""
    payload = {"jsonrpc": "2.0", "method": "eth_chainId", "params": [], "id": 1}
    response = client.post(url, json=payload, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    result = response.json().get("result")
    if not isinstance(result, str) or not result.startswith("0x"):
        raise ValueError(f"Invalid eth_chainId response from {url}")
    return int(result, 16)


def _fetch_evm(client: httpx.Client, url: str) -> BlockInfo:
    """Fetch latest block from an EVM-compatible JSON-RPC node."""
    # Get latest block number
    payload = {
        "jsonrpc": "2.0",
        "method": "eth_getBlockByNumber",
        "params": ["latest", False],
        "id": 1,
    }
    resp = client.post(url, json=payload, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    result = resp.json()["result"]

    height = int(result["number"], 16)
    timestamp = int(result["timestamp"], 16)
    return BlockInfo(height=height, timestamp=float(timestamp), chain_id="")


def _fetch_hive(client: httpx.Client, url: str) -> BlockInfo:
    """Fetch Hive's latest head block and UTC block timestamp over JSON-RPC."""
    payload = {
        "jsonrpc": "2.0",
        "method": "condenser_api.get_dynamic_global_properties",
        "params": [],
        "id": 1,
    }
    resp = client.post(url, json=payload, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    result = data.get("result")
    if not isinstance(result, dict):
        raise ValueError("Hive endpoint did not return dynamic global properties")
    if "head_block_number" not in result or "time" not in result:
        raise ValueError("Hive response is missing head block number or time")
    height = int(result["head_block_number"])
    block_time = datetime.fromisoformat(str(result["time"]).replace("Z", "+00:00"))
    if block_time.tzinfo is None:
        block_time = block_time.replace(tzinfo=timezone.utc)
    timestamp = block_time.timestamp()
    if height <= 0 or timestamp <= 0:
        raise ValueError("Hive block height and timestamp must be positive")
    return BlockInfo(height=height, timestamp=timestamp, chain_id="")


def _fetch_tron(client: httpx.Client, url: str) -> BlockInfo:
    """Fetch the latest TRON block from a public FullNode or SolidityNode.

    PublicNode exposes separate full-head and solidified HTTP hosts. The
    solidified view is expected to lag; endpoint cross-checking selects the
    higher head while retaining the returned block timestamp.
    """
    base = url.rstrip("/")
    if "tron-solidity-rpc" in base:
        endpoint = f"{base}/walletsolidity/getnowblock"
    else:
        endpoint = f"{base}/wallet/getnowblock"
    resp = client.post(endpoint, json={}, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    raw = data.get("block_header", {}).get("raw_data", {})
    if "number" not in raw or "timestamp" not in raw:
        raise ValueError("TRON endpoint did not return a valid block header")
    height = int(raw["number"])
    timestamp = int(raw["timestamp"]) / 1000.0
    if height <= 0 or timestamp <= 0:
        raise ValueError("TRON block height and timestamp must be positive")
    return BlockInfo(height=height, timestamp=timestamp, chain_id="")


def _fetch_xrpl(client: httpx.Client, url: str) -> BlockInfo:
    """Fetch the latest validated ledger sequence from an XRP Ledger server.

    The validated ledger index is the network's finalized progress marker.
    Its close time uses the Ripple epoch; timestamp=0 deliberately delegates
    elapsed-time tracking to ChainMonitor's local height-change clock.
    """
    payload = {
        "method": "server_info",
        "params": [{"api_version": 1}],
    }
    resp = client.post(url, json=payload, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    result = data.get("result", {})
    if result.get("status") not in (None, "success"):
        raise ValueError(f"XRPL server_info returned status {result.get('status')}")
    info = result.get("info", {})
    validated = info.get("validated_ledger")
    if not isinstance(validated, dict) or "seq" not in validated:
        raise ValueError("XRPL endpoint did not return a validated ledger")
    height = int(validated["seq"])
    if height <= 0:
        raise ValueError("XRPL validated ledger sequence must be positive")
    return BlockInfo(height=height, timestamp=0.0, chain_id="")


def _fetch_solana(client: httpx.Client, url: str) -> BlockInfo:
    """Fetch Solana's produced block height, not its slot counter.

    Slots may be skipped, so getSlot can advance even when no block was
    produced. getBlockHeight counts produced blocks at the selected
    commitment. We use finalized height and let ChainMonitor measure elapsed
    time locally, because the height endpoint does not include a block time.
    """
    payload = {
        "jsonrpc": "2.0",
        "method": "getBlockHeight",
        "params": [{"commitment": "finalized"}],
        "id": 1,
    }
    resp = client.post(url, json=payload, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    height = int(resp.json()["result"])
    return BlockInfo(height=height, timestamp=0.0, chain_id="")


def _fetch_sui(client: httpx.Client, url: str) -> BlockInfo:
    """Fetch latest checkpoint from Sui JSON-RPC."""
    payload = {
        "jsonrpc": "2.0",
        "method": "sui_getLatestCheckpointSequenceNumber",
        "id": 1,
    }
    resp = client.post(url, json=payload, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    seq = int(resp.json()["result"])

    # Get checkpoint details for the timestamp
    payload2 = {
        "jsonrpc": "2.0",
        "method": "sui_getCheckpoint",
        "params": [str(seq)],
        "id": 2,
    }
    resp2 = client.post(url, json=payload2, timeout=REQUEST_TIMEOUT)
    resp2.raise_for_status()
    cp = resp2.json()["result"]
    # timestampMs is milliseconds since epoch
    ts = int(cp["timestampMs"]) / 1000.0

    return BlockInfo(height=seq, timestamp=ts, chain_id="")


def _fetch_aptos(client: httpx.Client, url: str) -> BlockInfo:
    """Fetch latest ledger info from Aptos REST API."""
    # Use /v1 or /v1/ endpoint — try without /v1 suffix if url already has it
    base = url.rstrip("/")
    if not base.endswith("/v1"):
        base = f"{base}/v1"

    resp = client.get(base, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()

    height = int(data["block_height"])
    # ledger_timestamp is in microseconds
    ts = int(data["ledger_timestamp"]) / 1_000_000.0

    return BlockInfo(height=height, timestamp=ts, chain_id="")


def _fetch_algorand(client: httpx.Client, url: str) -> BlockInfo:
    """Fetch latest round from Algorand REST API (algonode)."""
    base = url.rstrip("/")
    resp = client.get(f"{base}/v2/status", timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()

    height = data["last-round"]

    # Get block header for timestamp
    resp2 = client.get(
        f"{base}/v2/blocks/{height}",
        params={"format": "json"},
        timeout=REQUEST_TIMEOUT,
    )
    resp2.raise_for_status()
    block = resp2.json()
    # Algorand block timestamps are seconds since epoch. If a provider omits
    # the timestamp, use the zero sentinel so ChainMonitor measures elapsed
    # time from observed round changes instead of silently masking a stall.
    ts = block.get("block", block).get("ts", block.get("timestamp"))
    timestamp = float(ts) if ts is not None else 0.0

    return BlockInfo(height=height, timestamp=timestamp, chain_id="")


def _fetch_cardano(client: httpx.Client, url: str) -> BlockInfo:
    """Fetch latest block from Cardano via Koios API."""
    base = url.rstrip("/")
    resp = client.get(
        f"{base}/tip",
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()
    tip = data[0] if isinstance(data, list) else data

    height = int(tip["block_no"])
    # Koios returns epoch_slot and block_time as unix timestamp
    ts = int(tip["block_time"])

    return BlockInfo(height=height, timestamp=float(ts), chain_id="")


def _fetch_substrate(client: httpx.Client, url: str) -> BlockInfo:
    """Fetch a Substrate chain head from JSON-RPC or a public Sidecar REST URL."""
    if url.rstrip("/").endswith("/blocks/head"):
        # Parity's public Sidecar exposes the latest finalized block over REST.
        resp = client.get(url, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        result = resp.json()
        if not isinstance(result, dict) or "number" not in result:
            raise ValueError("Substrate Sidecar response has no block number")
        raw_height = result["number"]
        height = int(raw_height, 16) if isinstance(raw_height, str) and raw_height.startswith("0x") else int(raw_height)
    else:
        # Standard Substrate JSON-RPC over HTTPS.
        payload = {
            "jsonrpc": "2.0",
            "method": "chain_getHeader",
            "params": [],
            "id": 1,
        }
        resp = client.post(url, json=payload, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        body = resp.json()
        result = body.get("result") if isinstance(body, dict) else None
        if not isinstance(result, dict) or "number" not in result:
            raise ValueError("Substrate JSON-RPC response has no block header")
        height = int(result["number"], 16)

    if height <= 0:
        raise ValueError("Substrate block height must be positive")
    # Substrate headers do not expose a portable timestamp in this light query.
    # ChainMonitor measures elapsed time locally from observed height changes.
    return BlockInfo(height=height, timestamp=0.0, chain_id="")


def _fetch_tezos(client: httpx.Client, url: str) -> BlockInfo:
    """Fetch latest block from Tezos RPC."""
    base = url.rstrip("/")
    resp = client.get(
        f"{base}/chains/main/blocks/head/header",
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()

    height = int(data["level"])
    ts = datetime.fromisoformat(data["timestamp"].replace("Z", "+00:00"))

    return BlockInfo(height=height, timestamp=ts.timestamp(), chain_id="")


def _fetch_bitcoin(client: httpx.Client, url: str) -> BlockInfo:
    """Fetch the Bitcoin mainnet tip from a public mempool-style explorer API."""
    base = url.rstrip("/")
    height_resp = client.get(f"{base}/blocks/tip/height", timeout=REQUEST_TIMEOUT)
    height_resp.raise_for_status()
    height = int(height_resp.text.strip())

    hash_resp = client.get(f"{base}/block-height/{height}", timeout=REQUEST_TIMEOUT)
    hash_resp.raise_for_status()
    block_hash = hash_resp.text.strip()

    block_resp = client.get(f"{base}/block/{block_hash}", timeout=REQUEST_TIMEOUT)
    block_resp.raise_for_status()
    block = block_resp.json()
    timestamp = float(block["timestamp"])
    return BlockInfo(height=height, timestamp=timestamp, chain_id="")


def _fetch_vechain(client: httpx.Client, url: str) -> BlockInfo:
    """Fetch VeChainThor's best mainnet block from its REST API."""
    base = url.rstrip("/")
    resp = client.get(f"{base}/blocks/best", timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict) or "number" not in data or "timestamp" not in data:
        raise ValueError("VeChain endpoint did not return a valid best block")
    height = int(data["number"])
    block_time = datetime.fromisoformat(str(data["timestamp"]).replace("Z", "+00:00"))
    if block_time.tzinfo is None:
        block_time = block_time.replace(tzinfo=timezone.utc)
    timestamp = block_time.timestamp()
    if height <= 0 or timestamp <= 0:
        raise ValueError("VeChain block height and timestamp must be positive")
    return BlockInfo(height=height, timestamp=timestamp, chain_id="")


def _fetch_hedera(client: httpx.Client, url: str) -> BlockInfo:
    """Fetch the newest Hedera mainnet block from a Mirror Node REST API."""
    base = url.rstrip("/")
    resp = client.get(
        f"{base}/api/v1/blocks",
        params={"limit": 1, "order": "desc"},
        timeout=REQUEST_TIMEOUT,
    )
    resp.raise_for_status()
    payload = resp.json()
    blocks = payload.get("blocks") if isinstance(payload, dict) else None
    if not isinstance(blocks, list) or not blocks or not isinstance(blocks[0], dict):
        raise ValueError("Hedera Mirror Node returned no latest block")
    block = blocks[0]
    if "number" not in block or not isinstance(block.get("timestamp"), dict):
        raise ValueError("Hedera block response is missing number or timestamp")
    height = int(block["number"])
    timestamp_range = block["timestamp"]
    timestamp_text = timestamp_range.get("to") or timestamp_range.get("from")
    if timestamp_text is None:
        raise ValueError("Hedera block response has no consensus timestamp")
    timestamp = float(timestamp_text)
    if height <= 0 or timestamp <= 0:
        raise ValueError("Hedera block height and timestamp must be positive")
    return BlockInfo(height=height, timestamp=timestamp, chain_id="")


def _fetch_dogecoin(client: httpx.Client, url: str) -> BlockInfo:
    """Fetch Dogecoin mainnet tip and its timestamp using Bitcoin-style JSON-RPC."""
    def rpc(method: str, params: list[Any]) -> Any:
        response = client.post(
            url,
            json={"jsonrpc": "2.0", "id": "chainpulse", "method": method, "params": params},
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Dogecoin RPC returned a non-object response")
        if payload.get("error"):
            raise ValueError(f"Dogecoin RPC error: {payload['error']}")
        if "result" not in payload or payload["result"] is None:
            raise ValueError(f"Dogecoin RPC has no result for {method}")
        return payload["result"]

    height = int(rpc("getblockcount", []))
    if height <= 0:
        raise ValueError("Dogecoin block height must be positive")
    block_hash = rpc("getblockhash", [height])
    if not isinstance(block_hash, str) or not block_hash:
        raise ValueError("Dogecoin RPC returned an invalid best block hash")
    block = rpc("getblock", [block_hash, 1])
    if not isinstance(block, dict) or "time" not in block:
        raise ValueError("Dogecoin RPC returned a block without timestamp")
    timestamp = float(block["time"])
    if timestamp <= 0:
        raise ValueError("Dogecoin block timestamp must be positive")
    return BlockInfo(height=height, timestamp=timestamp, chain_id="")


# Map rpc_type -> fetcher function
FETCHERS: dict[str, Any] = {
    "tendermint": _fetch_tendermint,
    "evm": _fetch_evm,
    "solana": _fetch_solana,
    "sui": _fetch_sui,
    "aptos": _fetch_aptos,
    "algorand": _fetch_algorand,
    "cardano": _fetch_cardano,
    "substrate": _fetch_substrate,
    "tezos": _fetch_tezos,
    "bitcoin_explorer": _fetch_bitcoin,
    "dogecoin": _fetch_dogecoin,
    "xrpl": _fetch_xrpl,
    "tron": _fetch_tron,
    "hive": _fetch_hive,
    "vechain": _fetch_vechain,
    "hedera": _fetch_hedera,
}


# ---------------------------------------------------------------------------
# ChainMonitor
# ---------------------------------------------------------------------------

class ChainMonitor:
    """Monitor a single chain's block production."""

    def __init__(self, chain_config: dict, client: httpx.Client | None = None):
        self.chain_id: str = chain_config["chain_id"]
        self.name: str = chain_config["name"]
        self.ticker: str = chain_config["ticker"]
        self.rpc_type: str = chain_config["rpc_type"]
        self.rpc_endpoints: list[str] = chain_config["rpc_endpoints"]
        self.avg_block_time: float = chain_config.get("avg_block_time", 6.0)
        self.expected_chain_id: int | None = chain_config.get("expected_chain_id")
        self.tickers_affected: list[str] = chain_config.get("tickers_affected", [self.ticker])

        self._client = client or httpx.Client()
        self._owns_client = client is None
        self._fetcher = FETCHERS.get(self.rpc_type)
        if not self._fetcher:
            raise ValueError(f"Unsupported rpc_type: {self.rpc_type}")

        # State
        self._latest_block: BlockInfo | None = None
        self._previous_block: BlockInfo | None = None
        # Used only when an RPC cannot provide a trustworthy block timestamp.
        self._last_height_change_at: float | None = None
        self._last_rpc_success_count = 0
        self._last_rpc_heights_agree = False

    def poll(self) -> ChainStatus:
        """Poll the chain and return current status with anomaly level."""
        status = ChainStatus(
            chain_id=self.chain_id,
            chain_name=self.name,
            ticker=self.ticker,
            rpc_type=self.rpc_type,
            avg_block_time=self.avg_block_time,
        )

        block = self._fetch_latest_block()
        status.rpc_success_count = self._last_rpc_success_count
        status.rpc_endpoint_count = len(self.rpc_endpoints)
        status.rpc_heights_agree = self._last_rpc_heights_agree
        if block is None:
            status.error = "All RPC endpoints failed"
            return status

        block.chain_id = self.chain_id

        # Update state and track height changes. Some chains (notably
        # Substrate) do not expose a block timestamp through the queried RPC.
        # For those chains, timestamp=0 is a sentinel and elapsed time is
        # measured from the last observed height change instead.
        now = time.time()
        height_changed = (
            self._latest_block is None
            or block.height != self._latest_block.height
        )
        if self._latest_block is not None and height_changed:
            self._previous_block = self._latest_block
        if block.timestamp <= 0:
            if height_changed or self._last_height_change_at is None:
                self._last_height_change_at = now
            elapsed = now - self._last_height_change_at
            # Store the local observation time for persistence/UI display,
            # while retaining the height-change clock separately.
            block.timestamp = self._last_height_change_at
        else:
            elapsed = now - block.timestamp
            self._last_height_change_at = block.timestamp
        self._latest_block = block

        status.latest_block = block
        status.previous_block = self._previous_block

        status.seconds_since_last_block = max(0, elapsed)

        # Determine anomaly level
        avg = self.avg_block_time
        if elapsed > max(avg * 10, 60):
            status.anomaly_level = AnomalyLevel.CRITICAL
        elif elapsed > avg * 5:
            status.anomaly_level = AnomalyLevel.ALERT
        elif elapsed > avg * 2:
            status.anomaly_level = AnomalyLevel.WARNING
        else:
            status.anomaly_level = AnomalyLevel.NONE

        return status

    def _fetch_latest_block(self) -> BlockInfo | None:
        """Query every configured endpoint and prefer the freshest reported height.

        This is endpoint cross-checking, not cryptographic quorum consensus.
        It prevents a stale first endpoint from masking a fresher fallback.
        """
        successful: list[tuple[str, BlockInfo]] = []
        errors: list[str] = []
        for endpoint in self.rpc_endpoints:
            try:
                if self.rpc_type == "evm" and self.expected_chain_id is not None:
                    actual_chain_id = _fetch_evm_chain_id(self._client, endpoint)
                    if actual_chain_id != int(self.expected_chain_id):
                        raise ValueError(
                            f"Wrong EVM network: expected chain ID {self.expected_chain_id}, "
                            f"received {actual_chain_id}"
                        )
                block = self._fetcher(self._client, endpoint)
                successful.append((endpoint, block))
            except Exception as exc:
                errors.append(f"{endpoint}: {exc}")
                logger.warning(
                    "[%s] RPC endpoint failed: %s — %s",
                    self.chain_id, endpoint, exc,
                )

        self._last_rpc_success_count = len(successful)
        self._last_rpc_heights_agree = (
            len(successful) >= 2
            and len({block.height for _, block in successful}) == 1
        )

        if not successful:
            logger.error(
                "[%s] All %d RPC endpoints failed: %s",
                self.chain_id, len(self.rpc_endpoints), "; ".join(errors[-3:]),
            )
            return None

        if len(successful) > 1:
            heights = [block.height for _, block in successful]
            if len(set(heights)) > 1:
                logger.warning(
                    "[%s] RPC endpoints disagree on height %s; selecting freshest response",
                    self.chain_id, heights,
                )

        _, freshest = max(successful, key=lambda item: item[1].height)
        return freshest

    @property
    def latest_block(self) -> BlockInfo | None:
        return self._latest_block

    def close(self):
        if self._owns_client:
            self._client.close()
