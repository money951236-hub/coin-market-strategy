"""Read-only live progression check for Evrmore's two documented public sources."""
import concurrent.futures
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

SOURCES = [
    {
        "provider": "Evrmore public RPC proxy",
        "kind": "evrmore_rpc",
        "endpoint": "https://evr-rpc-mainnet.evrmorecoin.org/rpc",
    },
    {
        "provider": "KissMyHash explorer compatibility API",
        "kind": "kissmyhash_compat",
        "endpoint": "https://api.kissmyhash.com/api/v1/explorer/compat/evr-evrmore",
    },
]
SAMPLE_COUNT = 3
SAMPLE_INTERVAL_SECONDS = 30


def evrmore_rpc(client, endpoint, method, params):
    response = client.post(endpoint, json={"method": method, "params": params})
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("error"):
        raise RuntimeError(f"RPC error: {str(payload)[:180]}")
    if payload.get("result") is None:
        raise ValueError(f"RPC result missing: {str(payload)[:180]}")
    return payload["result"]


def kissmyhash(client, endpoint, query, height=None):
    params = {"q": query}
    if height is not None:
        params["a"] = str(int(height))
    response = client.get(endpoint, params=params)
    response.raise_for_status()
    value = response.text.strip()
    if not value.isdecimal():
        raise ValueError(f"Non-numeric API response: {value[:120]}")
    return int(value)


def sample(source, client):
    if source["kind"] == "evrmore_rpc":
        height = int(evrmore_rpc(client, source["endpoint"], "getblockcount", []))
        block_hash = evrmore_rpc(client, source["endpoint"], "getblockhash", [height])
        block = evrmore_rpc(client, source["endpoint"], "getblock", [block_hash])
        timestamp = int(block["time"])
    else:
        height = kissmyhash(client, source["endpoint"], "getblockcount")
        timestamp = kissmyhash(client, source["endpoint"], "getblocktime", height)
    return {"height": height, "tip_timestamp": timestamp}


def probe(source):
    result = {
        "provider": source["provider"],
        "endpoint": source["endpoint"],
        "samples": [],
        "response_verified": False,
        "progression_observed": False,
        "configured_for_monitoring": True,
        "provider_independence_verified": False,
    }
    with httpx.Client(timeout=10.0, headers={"User-Agent": "ChainPulse-Evrmore-Probe/1.0"}) as client:
        for index in range(SAMPLE_COUNT):
            row = {"sample_number": index, "sampled_at_utc": datetime.now(timezone.utc).isoformat()}
            try:
                row.update(sample(source, client))
                row["ok"] = True
                row["error"] = None
            except Exception as exc:
                row["ok"] = False
                row["error"] = f"{type(exc).__name__}: {str(exc)[:220]}"
            result["samples"].append(row)
            if index + 1 < SAMPLE_COUNT:
                time.sleep(SAMPLE_INTERVAL_SECONDS)
    good = [row for row in result["samples"] if row.get("ok")]
    heights = [row["height"] for row in good]
    result["successful_samples"] = len(good)
    result["response_verified"] = len(good) == SAMPLE_COUNT
    result["progression_observed"] = len(heights) == SAMPLE_COUNT and any(
        later > earlier for earlier, later in zip(heights, heights[1:])
    )
    result["decision"] = (
        "source_responded_and_progression_observed" if result["response_verified"] and result["progression_observed"]
        else "inconclusive_or_unavailable_do_not_claim_chain_halt"
    )
    return result


def main():
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(SOURCES)) as pool:
        results = list(pool.map(probe, SOURCES))
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "chain": "Evrmore Mainnet",
        "ticker": "EVR",
        "sample_count": SAMPLE_COUNT,
        "sample_interval_seconds": SAMPLE_INTERVAL_SECONDS,
        "meaning": (
            "Read-only diagnostic. The two sources are separately queried, but operator independence "
            "is not verified. Lack of progression in this short window is not proof of a chain-wide halt."
        ),
        "sources": results,
        "both_sources_responded": all(item["response_verified"] for item in results),
        "both_sources_progressed": all(item["progression_observed"] for item in results),
    }
    output = Path(__file__).resolve().parents[1] / "evrmore_rpc_probe.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
