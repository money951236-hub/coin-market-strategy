from __future__ import annotations

"""Bounded, read-only Initia progression diagnostic; never changes production RPCs."""

import concurrent.futures
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import (
    chain_polling_suppressed_by_official_incident,
    halt_confirmation_verified,
    summarize_rpc_endpoint_heights,
)
from live_rpc_smoke import probe


def parse_initia_rest_block(payload: dict) -> tuple[str | None, str | None]:
    block = payload.get("block", {}) if isinstance(payload, dict) else {}
    header = block.get("header", {}) if isinstance(block, dict) else {}
    height, timestamp = header.get("height"), header.get("time")
    return (str(height) if height is not None else None,
            str(timestamp) if timestamp is not None else None)


def probe_initia_rest_endpoint(provider: str, endpoint: str) -> dict:
    url = endpoint.rstrip("/") + "/cosmos/base/tendermint/v1beta1/blocks/latest"
    started = time.perf_counter()
    try:
        import httpx
        timeout = httpx.Timeout(3.0, connect=2.0, read=3.0, write=2.0, pool=2.0)
        with httpx.Client(timeout=timeout, headers={"User-Agent": "ChainPulse-Initia-REST-Probe/1.1"}) as client:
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
            "meaning": "REST diagnostic only; not production RPC quorum.",
            "error": None if height is not None else "Missing block.header.height",
        }
    except Exception as exc:
        return {
            "provider": provider, "endpoint": url, "ok": False, "height": None,
            "tip_timestamp_utc": None, "tip_age_seconds": None,
            "sampled_at_utc": datetime.now(timezone.utc).isoformat(),
            "latency_ms": round((time.perf_counter() - started) * 1000, 1),
            "configured_for_monitoring": False, "production_quorum": False,
            "meaning": "REST diagnostic only; not production RPC quorum.",
            "error": f"{type(exc).__name__}: {str(exc)[:200]}",
        }


def should_run_initia_diagnostic(chain: dict) -> bool:
    """Never run even a read-only diagnostic while an official halt incident is active."""
    return not chain_polling_suppressed_by_official_incident(chain)


def production_quorum_for_observation(chain: dict, endpoints: list[dict]) -> bool:
    """Report quorum only when every configured endpoint responds via independent providers."""
    consensus = summarize_rpc_endpoint_heights(endpoints)
    return halt_confirmation_verified(
        chain, consensus.get("responding", 0), consensus.get("agreeing", 0)
    )


def main() -> int:
    config = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))
    configured = next((c for c in config["chains"] if c.get("chain_id") == "initia"), None)
    if configured is None:
        raise RuntimeError("Initia mainnet is missing from chains.json")

    output = ROOT / "initia_progression_probe.json"
    if not should_run_initia_diagnostic(configured):
        report = {
            "checked_at_utc": datetime.now(timezone.utc).isoformat(),
            "observation_window_seconds": 0,
            "sample_count": 0,
            "completed_samples": 0,
            "chain_id": "initia",
            "status": "SKIPPED_OFFICIAL_INCIDENT",
            "meaning": (
                "No RPC or REST requests were sent because the official security "
                "incident remains active. Resume diagnostics only after official resolution."
            ),
            "observations": {},
        }
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print("Initia diagnostic skipped: official incident remains active.")
        return 0

    # Probe only the already-configured Initia RPC set here. Unconfigured public
    # candidates are tested separately by the broad smoke report, never in quorum.
    targets = [configured]
    observations = {configured["chain_id"]: []}
    observations["initia_rest_diagnostics"] = []
    rest_targets = [
        ("Initia Labs REST", "https://rest.initia.xyz"),
        ("Polkachu REST", "https://initia-api.polkachu.com"),
    ]
    sample_count, sample_interval_seconds = 6, 30
    started = time.monotonic()
    def save_report():
        report = {
            "checked_at_utc": datetime.now(timezone.utc).isoformat(),
            "observation_window_seconds": round(time.monotonic() - started, 1),
            "sample_count": sample_count,
            "completed_samples": len(observations["initia_rest_diagnostics"]),
            "sample_interval_seconds": sample_interval_seconds,
            "meaning": (
                "Up to six read-only snapshots approximately 30 seconds apart. "
                "Only observed height increase proves progression during this window. "
                "REST is diagnostic only; no candidate or REST endpoint is production quorum."
            ),
            "chain_id": "initia",
            "observations": observations,
        }
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report

    save_report()
    for sample_number in range(sample_count):
        sample_started = time.monotonic()
        try:
            # Each HTTP request is capped at 3 seconds. Height and tip
            # timestamp are captured for every responding configured endpoint.
            # This is a read-only diagnostic, not a change to app RPC settings.
            results = [probe(configured, timeout_seconds=3.0)]
            for chain, endpoints in results:
                sampled_at = max(
                    (item.get("sampled_at_utc") for item in endpoints if item.get("sampled_at_utc")),
                    default=datetime.now(timezone.utc).isoformat(),
                )
                observations[chain["chain_id"]].append({
                    "sample_number": sample_number,
                    "sampled_at_utc": sampled_at,
                    "provider": chain.get("provider", chain.get("provider_label", "Configured providers")),
                    "configured_for_monitoring": True,
                    "production_quorum": production_quorum_for_observation(chain, endpoints),
                    "height_consensus": summarize_rpc_endpoint_heights(endpoints),
                    "endpoints": endpoints,
                })
        except Exception as exc:
            observations[configured["chain_id"]].append({
                "sample_number": sample_number,
                "sampled_at_utc": datetime.now(timezone.utc).isoformat(),
                "provider": "Configured providers",
                "configured_for_monitoring": True,
                "production_quorum": False,
                "height_consensus": {"status": "probe_error", "responding": 0, "agreeing": 0, "latest_height": None},
                "endpoints": [],
                "error": f"{type(exc).__name__}: {str(exc)[:200]}",
            })

        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(probe_initia_rest_endpoint, *target) for target in rest_targets]
                rest_samples = [future.result(timeout=7) for future in futures]
        except Exception as exc:
            rest_samples = [{
                "provider": "REST sample group", "ok": False, "height": None,
                "configured_for_monitoring": False, "production_quorum": False,
                "error": f"{type(exc).__name__}: {str(exc)[:200]}",
            }]
        observations["initia_rest_diagnostics"].append({
            "sample_number": sample_number,
            "sampled_at_utc": datetime.now(timezone.utc).isoformat(),
            "configured_for_monitoring": False,
            "production_quorum": False,
            "endpoints": rest_samples,
        })
        report = save_report()
        print(json.dumps({
            "sample": sample_number + 1,
            "sample_count": sample_count,
            "elapsed_seconds": round(time.monotonic() - started, 1),
            "sample_duration_seconds": round(time.monotonic() - sample_started, 1),
            "report": str(output),
        }), flush=True)
        if sample_number < sample_count - 1:
            time.sleep(max(0, sample_interval_seconds - (time.monotonic() - sample_started)))

    report = save_report()
    print(json.dumps({
        "checked_at_utc": report["checked_at_utc"],
        "observation_window_seconds": report["observation_window_seconds"],
        "completed_samples": report["completed_samples"],
        "output": str(output),
    }, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
