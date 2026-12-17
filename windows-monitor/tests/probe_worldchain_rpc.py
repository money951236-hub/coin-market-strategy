import concurrent.futures
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

CANDIDATES = [
    {"provider": "thirdweb", "endpoint": "https://480.rpc.thirdweb.com"},
    {"provider": "dRPC", "endpoint": "https://worldchain.drpc.org"},
    {"provider": "Tenderly", "endpoint": "https://worldchain-mainnet.gateway.tenderly.co"},
]
EXPECTED_CHAIN_ID = 480
SAMPLE_COUNT = 3
SAMPLE_INTERVAL_SECONDS = 20


def rpc_call(client, endpoint, method):
    response = client.post(endpoint, json={
        "jsonrpc": "2.0", "id": 1, "method": method, "params": []
    })
    response.raise_for_status()
    payload = response.json()
    if payload.get("error"):
        raise RuntimeError(str(payload["error"])[:200])
    return payload.get("result")


def probe(candidate):
    result = {
        "provider": candidate["provider"],
        "endpoint": candidate["endpoint"],
        "expected_chain_id": EXPECTED_CHAIN_ID,
        "configured_for_monitoring": False,
        "production_quorum": False,
        "samples": [],
    }
    with httpx.Client(timeout=8.0, headers={"User-Agent": "ChainPulse-WorldChain-Probe/1.0"}) as client:
        for index in range(SAMPLE_COUNT):
            sampled_at = datetime.now(timezone.utc).isoformat()
            sample = {"sample_number": index, "sampled_at_utc": sampled_at}
            try:
                chain_id_hex = rpc_call(client, candidate["endpoint"], "eth_chainId")
                chain_id = int(chain_id_hex, 16)
                sample["chain_id"] = chain_id
                sample["chain_id_verified"] = chain_id == EXPECTED_CHAIN_ID
                if chain_id != EXPECTED_CHAIN_ID:
                    raise ValueError(f"Wrong chain ID: expected {EXPECTED_CHAIN_ID}, got {chain_id}")
                height_hex = rpc_call(client, candidate["endpoint"], "eth_blockNumber")
                sample["height"] = int(height_hex, 16)
                sample["ok"] = True
                sample["error"] = None
            except Exception as exc:
                sample["ok"] = False
                sample["error"] = f"{type(exc).__name__}: {str(exc)[:240]}"
            result["samples"].append(sample)
            if index + 1 < SAMPLE_COUNT:
                time.sleep(SAMPLE_INTERVAL_SECONDS)
    good = [sample for sample in result["samples"] if sample.get("ok")]
    heights = [sample["height"] for sample in good]
    result["successful_samples"] = len(good)
    result["height_increased"] = any(b > a for a, b in zip(heights, heights[1:]))
    result["progression_verified"] = len(good) == SAMPLE_COUNT and result["height_increased"]
    result["decision"] = (
        "progression_observed_candidate_only" if result["progression_verified"]
        else "not_verified_do_not_add_to_production"
    )
    return result


def main():
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(CANDIDATES)) as pool:
        results = list(pool.map(probe, CANDIDATES))
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "chain": "World Chain Mainnet",
        "expected_chain_id": EXPECTED_CHAIN_ID,
        "sample_count": SAMPLE_COUNT,
        "sample_interval_seconds": SAMPLE_INTERVAL_SECONDS,
        "meaning": "Diagnostic only. Chain ID 480 and a height increase across three samples are required. Candidates never enter production configuration or quorum automatically.",
        "candidates": results,
    }
    output = Path(__file__).resolve().parents[1] / "worldchain_rpc_probe.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
