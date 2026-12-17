"""Read-only repeated progression probe for Klayr mainnet public service API.

The public service is a single operator/indexer source; its responses are not
independent consensus quorum and cannot alone prove a chain-wide halt.
"""
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

BASE = "https://service.klayr.xyz"
SAMPLE_COUNT = 3
SAMPLE_INTERVAL_SECONDS = 30


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def fetch_json(client, url):
    response = client.get(url)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("error"):
        raise ValueError(f"Unexpected API response: {str(payload)[:240]}")
    return payload


def sample(client):
    status = fetch_json(client, f"{BASE}/api/v3/network/status")
    blocks = fetch_json(client, f"{BASE}/api/v3/blocks?limit=1&sort=height:desc")
    status_data = status.get("data") or {}
    block_rows = blocks.get("data")
    if not isinstance(block_rows, list) or not block_rows:
        raise ValueError("Latest-block API returned no block rows")
    latest = block_rows[0]
    height = int(status_data["height"])
    block_height = int(latest["height"])
    if height != block_height:
        raise ValueError(
            f"Network status height {height} differs from latest indexed block {block_height}"
        )
    return {
        "sampled_at_utc": utc_now(),
        "chain_id": status_data.get("chainID"),
        "height": height,
        "last_block_id": status_data.get("lastBlockID"),
        "latest_block_id": latest.get("id"),
        "block_timestamp": latest.get("timestamp"),
        "finalized_height": status_data.get("finalizedHeight"),
        "syncing": status_data.get("syncing"),
        "response_verified": bool(status_data.get("chainID") and status_data.get("lastBlockID")),
    }


def main():
    results = []
    with httpx.Client(timeout=12.0, follow_redirects=True) as client:
        for index in range(SAMPLE_COUNT):
            try:
                results.append({"sample_number": index, "ok": True, **sample(client)})
            except Exception as exc:
                results.append({
                    "sample_number": index,
                    "sampled_at_utc": utc_now(),
                    "ok": False,
                    "error": f"{type(exc).__name__}: {exc}",
                })
            if index + 1 < SAMPLE_COUNT:
                time.sleep(SAMPLE_INTERVAL_SECONDS)

    good = [row for row in results if row.get("ok")]
    heights = [row["height"] for row in good]
    chain_ids = sorted({row.get("chain_id") for row in good if row.get("chain_id")})
    report = {
        "checked_at_utc": utc_now(),
        "chain": "Klayr Mainnet",
        "ticker": "KLY",
        "endpoint": BASE,
        "sample_count": SAMPLE_COUNT,
        "sample_interval_seconds": SAMPLE_INTERVAL_SECONDS,
        "meaning": (
            "Read-only diagnostic against one public Klayr Service/indexer operator. "
            "Repeated height increases prove that this source observed progression; "
            "a stable height or API outage is not proof of a chain-wide halt. "
            "This source is not an independent RPC quorum."
        ),
        "samples": results,
        "successful_samples": len(good),
        "observed_heights": heights,
        "observed_chain_ids": chain_ids,
        "progression_observed": len(heights) >= 2 and any(
            right > left for left, right in zip(heights, heights[1:])
        ),
        "provider_independence_verified": False,
        "decision": (
            "progression_seen_at_single_indexer"
            if len(heights) >= 2 and any(right > left for left, right in zip(heights, heights[1:]))
            else "inconclusive_or_unavailable_do_not_claim_chain_halt"
        ),
    }
    output = Path(__file__).with_name("klayr_rpc_probe.json")
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
