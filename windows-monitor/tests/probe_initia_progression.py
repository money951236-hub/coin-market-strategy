from __future__ import annotations

"""Repeated, read-only Initia RPC diagnostics; candidates are never auto-enabled."""

import concurrent.futures
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import summarize_rpc_endpoint_heights
from live_rpc_smoke import initia_rpc_candidates, probe


def parse_initia_rest_block(payload: dict) -> tuple[str | None, str | None]:
    """Extract CometBFT block height/time from the Cosmos REST latest-block response."""
    block = payload.get("block", {}) if isinstance(payload, dict) else {}
    header = block.get("header", {}) if isinstance(block, dict) else {}
    height = header.get("height")
    timestamp = header.get("time")
    return (str(height) if height is not None else None,
            str(timestamp) if timestamp is not None else None)


def probe_initia_rest_endpoint(provider: str, endpoint: str) -> dict:
    """Read-only REST diagnostic; provider is not added to production RPC quorum."""
    url = endpoint.rstrip("/") + "/cosmos/base/tendermint/v1beta1/blocks/latest"
    started = time.perf_counter()
    try:
        import httpx
        with httpx.Client(timeout=8.0, headers={"User-Agent": "ChainPulse-Initia-REST-Probe/1.0"}) as client:
            response = client.get(url)
            response.raise_for_status()
            height, timestamp = parse_initia_rest_block(response.json())
        sampled_at = datetime.now(timezone.utc)
        tip_age = None
        if timestamp:
            tip_dt = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            tip_age = round(max(0.0, sampled_at.timestamp() - tip_dt.timestamp()), 1)
        return {
            "provider": provider, "endpoint": url, "ok": height is not None,
            "height": height, "tip_timestamp_utc": timestamp,
            "tip_age_seconds": tip_age, "sampled_at_utc": sampled_at.isoformat(),
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "configured_for_monitoring": False, "production_quorum": False,
            "meaning": "REST diagnostic only; not an independent provider quorum unless provider independence is verified.",
            "error": None if height is not None else "REST response did not contain block.header.height",
        }
    except Exception as exc:
        return {
            "provider": provider, "endpoint": url, "ok": False, "height": None,
            "tip_timestamp_utc": None, "tip_age_seconds": None,
            "sampled_at_utc": datetime.now(timezone.utc).isoformat(),
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "configured_for_monitoring": False, "production_quorum": False,
            "meaning": "REST diagnostic only; not an independent provider quorum unless provider independence is verified.",
            "error": f"{type(exc).__name__}: {str(exc)[:200]}",
        }


def main() -> int:
    config = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))
    configured = next(
        (chain for chain in config["chains"] if chain.get("chain_id") == "initia"),
        None,
    )
    if configured is None:
        raise RuntimeError("Initia mainnet is missing from chains.json")

    targets = [configured] + initia_rpc_candidates()
    observations = {chain["chain_id"]: [] for chain in targets}
    rest_targets = [("Initia Labs REST", "https://rest.initia.xyz"), ("Polkachu REST", "https://initia-api.polkachu.com")]
    observations["initia_rest_diagnostics"] = []
    sample_count = 6
    sample_interval_seconds = 60
    started = time.monotonic()

    for sample_number in range(sample_count):
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(targets)) as pool:
            results = list(pool.map(probe, targets))
        for chain, endpoints in results:
            sampled_at = max(
                (item.get("sampled_at_utc") for item in endpoints if item.get("sampled_at_utc")),
                default=datetime.now(timezone.utc).isoformat(),
            )
            observations[chain["chain_id"]].append({
                "sample_number": sample_number,
                "sampled_at_utc": sampled_at,
                "provider": chain.get("provider", chain.get("provider_label", "Configured providers")),
                "configured_for_monitoring": chain.get("configured_for_monitoring", True),
                "production_quorum": chain.get("production_quorum", True),
                "height_consensus": summarize_rpc_endpoint_heights(endpoints),
                "endpoints": endpoints,
            })
        # Query both REST mirrors concurrently so six one-minute samples fit
        # comfortably inside the GitHub Actions step timeout.
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(rest_targets)) as pool:
            rest_samples = list(pool.map(
                lambda target: probe_initia_rest_endpoint(*target),
                rest_targets,
            ))
        observations["initia_rest_diagnostics"].append({
            "sample_number": sample_number,
            "sampled_at_utc": datetime.now(timezone.utc).isoformat(),
            "configured_for_monitoring": False,
            "production_quorum": False,
            "endpoints": rest_samples,
        })
        if sample_number < sample_count - 1:
            time.sleep(sample_interval_seconds)

    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "observation_window_seconds": round(time.monotonic() - started, 1),
        "sample_count": sample_count,
        "sample_interval_seconds": sample_interval_seconds,
        "meaning": (
            "Six read-only snapshots approximately 60 seconds apart. A responding RPC "
            "or a stable height is not proof of block production. Only an observed height "
            "increase proves progression during this window. Candidate endpoints and REST "
            "diagnostics are not enabled for production monitoring and are not counted as quorum."
        ),
        "chain_id": "initia",
        "observations": observations,
    }
    output = ROOT / "initia_progression_probe.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "checked_at_utc": report["checked_at_utc"],
        "observation_window_seconds": report["observation_window_seconds"],
        "providers": {
            chain_id: [
                {
                    "sample": item["sample_number"],
                    "status": item["height_consensus"]["status"],
                    "height": item["height_consensus"]["latest_height"],
                }
                for item in samples
            ]
            for chain_id, samples in observations.items()
            if chain_id != "initia_rest_diagnostics"
        },
        "output": str(output),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
