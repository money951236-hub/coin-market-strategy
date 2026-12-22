"""Extended 60-minute public RPC progression check for eCash, Siacoin, BSV, and Validity.

This is diagnostic-only. A stable height over a limited window is not a halt
verdict; this report records actual sample timestamps and provider agreement.
"""
import concurrent.futures
import json
import os
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(ROOT))
import live_rpc_smoke
from live_rpc_smoke import probe

OUT = ROOT / "long_chain_progression_report.json"
TARGETS = {"ecash", "siacoin", "bsv", "validity"}
SAMPLE_INTERVAL_SECONDS = 60
RECHECKS = 60  # initial sample + 60 one-minute rechecks = approximately 60 minutes


def iso_now():
    return datetime.now(timezone.utc).isoformat()


def probe_chain_endpoints_parallel(chain):
    """Probe each RPC endpoint independently so a slow endpoint cannot serialize a chain round."""
    endpoints = list(chain.get("rpc_endpoints", []))
    if not endpoints:
        return chain, []
    endpoint_jobs = []
    for endpoint in endpoints:
        isolated_chain = dict(chain)
        isolated_chain["rpc_endpoints"] = [endpoint]
        endpoint_jobs.append(isolated_chain)
    # Each endpoint owns its own HTTP client and timeout budget. Results are
    # reassembled in configured endpoint order for deterministic reports.
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(endpoint_jobs)) as pool:
        results = list(pool.map(probe, endpoint_jobs))
    combined = []
    for _, endpoint_results in results:
        combined.extend(endpoint_results)
    # Attach a redacted, domain-based operator identity to every observation.
    # A configured provider label alone is never treated as verified evidence.
    provider_rows = live_rpc_smoke.endpoint_provider_metadata(chain)
    for endpoint_result, provider_row in zip(combined, provider_rows):
        endpoint_result["provider_identity"] = provider_row
    return chain, combined


def sample_chains(chains):
    """Run all endpoint probes concurrently across all target chains."""
    workers = max(1, sum(len(c.get("rpc_endpoints", [])) for c in chains))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(probe_chain_endpoints_parallel, chains))


def summarize_chain_samples(samples):
    """Summarize observed heights and tip ages without turning a flat window into a halt verdict."""
    ordered = sorted(samples, key=lambda item: item.get("sample_number", 0))
    heights = []
    for sample in ordered:
        value = (sample.get("height_consensus") or {}).get("latest_height")
        try:
            heights.append(int(str(value)) if value is not None else None)
        except (TypeError, ValueError):
            heights.append(None)
    valid_heights = [height for height in heights if height is not None]
    height_changed = len(set(valid_heights)) > 1 if len(valid_heights) >= 2 else None
    first_height = valid_heights[0] if valid_heights else None
    last_height = valid_heights[-1] if valid_heights else None
    height_increased = last_height > first_height if len(valid_heights) >= 2 else None
    height_decreased = last_height < first_height if len(valid_heights) >= 2 else None
    if height_increased:
        progression_status = "height_increased"
    elif height_decreased:
        progression_status = "height_decreased_or_reorg"
    elif len(valid_heights) >= 2:
        progression_status = "height_stable_in_observed_window"
    else:
        progression_status = "insufficient_data"

    sample_times = [
        datetime.fromisoformat(item["sampled_at_utc"])
        for item in ordered if item.get("sampled_at_utc")
    ]

    height_advance_times = []
    previous_height = None
    for item, height in zip(ordered, heights):
        if height is not None and previous_height is not None and height > previous_height:
            if item.get("sampled_at_utc"):
                height_advance_times.append(datetime.fromisoformat(item["sampled_at_utc"]))
        if height is not None:
            previous_height = height
    height_advance_gaps = [
        (current - previous).total_seconds()
        for previous, current in zip(height_advance_times, height_advance_times[1:])
    ]
    last_height_advance_at = height_advance_times[-1].isoformat() if height_advance_times else None
    seconds_since_last_height_advance = (
        (max(sample_times) - height_advance_times[-1]).total_seconds()
        if sample_times and height_advance_times else None
    )
    tip_ages_by_sample = []
    endpoint_observations = {}
    rpc_failures = credential_skips = 0
    rpc_height_spreads = []
    rpc_multi_response_samples = 0
    rpc_divergent_samples = 0
    for sample in ordered:
        consensus = sample.get("height_consensus") or {}
        try:
            responding = int(consensus.get("responding", 0))
            spread = int(consensus.get("height_spread")) if consensus.get("height_spread") is not None else None
        except (TypeError, ValueError):
            responding, spread = 0, None
        if responding >= 2:
            rpc_multi_response_samples += 1
            if spread is not None:
                rpc_height_spreads.append(spread)
                if spread > 0:
                    rpc_divergent_samples += 1
    for sample in ordered:
        ages = []
        for endpoint in sample.get("endpoints", []):
            host = endpoint.get("provider_identity", {}).get("endpoint_host")
            if not host:
                from urllib.parse import urlparse
                host = urlparse(endpoint.get("endpoint", "")).hostname or "unknown-endpoint"
            observations = endpoint_observations.setdefault(host, [])
            observations.append(endpoint)
            if endpoint.get("ok") and isinstance(endpoint.get("tip_age_seconds"), (int, float)):
                ages.append(float(endpoint["tip_age_seconds"]))
            if not endpoint.get("ok") and endpoint.get("skipped"):
                credential_skips += 1
            elif not endpoint.get("ok"):
                rpc_failures += 1
        tip_ages_by_sample.append(max(ages) if ages else None)

    endpoint_summaries = {}
    for host, observations in endpoint_observations.items():
        good = [item for item in observations if item.get("ok")]
        endpoint_heights = []
        for item in good:
            try:
                endpoint_heights.append(int(str(item.get("height"))))
            except (TypeError, ValueError):
                pass
        tip_ages = [
            float(item["tip_age_seconds"]) for item in good
            if isinstance(item.get("tip_age_seconds"), (int, float))
        ]
        identity = next((item.get("provider_identity") for item in observations if item.get("provider_identity")), {})
        endpoint_summaries[host] = {
            "provider_label": identity.get("provider_label"),
            "operator_identity": identity.get("operator_identity"),
            "identity_status": identity.get("identity_status", "unknown"),
            "successful_samples": len(good),
            "availability_percent": round(100.0 * len(good) / len(observations), 1) if observations else None,
            "failure_rate_percent": round(100.0 * sum(1 for item in observations if not item.get("ok") and not item.get("skipped")) / len(observations), 1) if observations else None,
            "initial_height": endpoint_heights[0] if endpoint_heights else None,
            "final_height": endpoint_heights[-1] if endpoint_heights else None,
            "height_changed": len(set(endpoint_heights)) > 1 if len(endpoint_heights) >= 2 else None,
            "height_increased": endpoint_heights[-1] > endpoint_heights[0] if len(endpoint_heights) >= 2 else None,
            "height_decreased": endpoint_heights[-1] < endpoint_heights[0] if len(endpoint_heights) >= 2 else None,
            "latest_tip_age_seconds": tip_ages[-1] if tip_ages else None,
            "maximum_tip_age_seconds": max(tip_ages) if tip_ages else None,
            "rpc_failures": sum(1 for item in observations if not item.get("ok") and not item.get("skipped")),
            "credential_skips": sum(1 for item in observations if item.get("skipped")),
        }

    valid_tip_ages = [age for age in tip_ages_by_sample if age is not None]
    provider_rows = list(endpoint_summaries.values())
    verified_operators = [row["operator_identity"] for row in provider_rows if row.get("identity_status") == "verified_operator_domain" and row.get("operator_identity")]
    unknown_provider_count = sum(1 for row in provider_rows if row.get("identity_status") in ("unknown", "configured_label_unverified"))
    gateway_provider_count = sum(1 for row in provider_rows if row.get("identity_status") == "gateway_excluded")
    operator_counts = {}
    for operator in verified_operators:
        operator_counts[operator] = operator_counts.get(operator, 0) + 1
    duplicate_operator_groups = {operator: count for operator, count in operator_counts.items() if count > 1}
    provider_independence_audit = {
        "configured_endpoint_count": len(provider_rows),
        "verified_operator_endpoint_count": len(verified_operators),
        "unique_verified_operator_count": len(set(verified_operators)),
        "unknown_or_unverified_endpoint_count": unknown_provider_count,
        "gateway_excluded_endpoint_count": gateway_provider_count,
        "duplicate_operator_groups": duplicate_operator_groups,
        "all_endpoints_have_distinct_verified_operators": bool(provider_rows) and len(verified_operators) == len(provider_rows) and len(set(verified_operators)) == len(provider_rows),
        "successful_endpoint_count": sum(1 for row in provider_rows if row.get("successful_samples", 0) > 0),
        "meaning": "Configured-domain identity audit only; not proof of infrastructure ownership, live quorum, or chain health.",
    }
    return {
        "sample_count": len(ordered),
        "samples_with_height": len(valid_heights),
        "first_height": first_height,
        "last_height": last_height,
        "height_changed": height_changed,
        "height_increased": height_increased,
        "height_decreased": height_decreased,
        "height_progression_status": progression_status,
        "height_advance_observations": len(height_advance_times),
        "maximum_seconds_between_height_advances": round(max(height_advance_gaps), 1) if height_advance_gaps else None,
        "median_seconds_between_height_advances": round(statistics.median(height_advance_gaps), 1) if height_advance_gaps else None,
        "last_height_advance_at_utc": last_height_advance_at,
        "seconds_since_last_height_advance_at_end": round(seconds_since_last_height_advance, 1) if seconds_since_last_height_advance is not None else None,
        "actual_window_seconds": round((max(sample_times) - min(sample_times)).total_seconds(), 1)
            if len(sample_times) >= 2 else 0,
        "first_observed_tip_age_seconds": valid_tip_ages[0] if valid_tip_ages else None,
        "last_observed_tip_age_seconds": valid_tip_ages[-1] if valid_tip_ages else None,
        "maximum_observed_tip_age_seconds": max(valid_tip_ages) if valid_tip_ages else None,
        "rpc_failures": rpc_failures,
        "credential_skips": credential_skips,
        "samples_with_multiple_rpc_responses": rpc_multi_response_samples,
        "samples_with_rpc_height_divergence": rpc_divergent_samples,
        "rpc_height_divergence_percent": round(100.0 * rpc_divergent_samples / rpc_multi_response_samples, 1) if rpc_multi_response_samples else None,
        "maximum_rpc_height_spread": max(rpc_height_spreads) if rpc_height_spreads else None,
        "median_rpc_height_spread": round(statistics.median(rpc_height_spreads), 1) if rpc_height_spreads else None,
        "endpoints": endpoint_summaries,
        "provider_independence_audit": provider_independence_audit,
        "interpretation": (
            "Block height increased during the observation window." if height_increased else
            "Block height decreased during the observation window; possible reorganization or endpoint inconsistency requires review."
            if height_decreased else
            "Height remained unchanged in this observation window; this alone does not prove a chain halt."
            if len(valid_heights) >= 2 else
            "Insufficient successful height samples to assess progression."
        ),
    }


def main():
    config = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))
    # Initia is intentionally excluded while its official security incident remains active.
    # Kallubi is already configured as a BSV endpoint in chains.json.
    # Probe the configured BSV chain once; do not add a duplicate candidate row.
    chains = [c for c in config["chains"] if c.get("chain_id") in TARGETS]
    report = {
        "started_at_utc": iso_now(),
        "sample_interval_seconds": SAMPLE_INTERVAL_SECONDS,
        "planned_samples_per_chain": RECHECKS + 1,
        "target_chain_ids": sorted(TARGETS),
        "target_duration_seconds": RECHECKS * SAMPLE_INTERVAL_SECONDS,
        "probe_strategy": "one worker per RPC endpoint; endpoint results are reassembled in configured order",
        "meaning": (
            "Long-window diagnostic only (approximately 60 minutes). RPC agreement and block timestamps "
            "are evidence, not a standalone consensus-level halt determination."
        ),
        "chains": {c["chain_id"]: [] for c in chains},
    }

    def save():
        report["updated_at_utc"] = iso_now()
        OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    schedule_started_monotonic = time.monotonic()
    for sample_number in range(RECHECKS + 1):
        # Keep samples aligned to a fixed start-to-start cadence. Sleeping a
        # full minute after each RPC round would add network latency 30 times
        # and could push this diagnostic beyond its Actions timeout.
        if sample_number:
            scheduled_elapsed = sample_number * SAMPLE_INTERVAL_SECONDS
            remaining = schedule_started_monotonic + scheduled_elapsed - time.monotonic()
            if remaining > 0:
                time.sleep(remaining)
        results = sample_chains(chains)
        for chain, endpoints in results:
            valid_times = [e.get("sampled_at_utc") for e in endpoints if e.get("sampled_at_utc")]
            sample_time = max(valid_times) if valid_times else iso_now()
            from app import summarize_rpc_endpoint_heights
            report["chains"][chain["chain_id"]].append({
                "sample_number": sample_number,
                "sampled_at_utc": sample_time,
                "height_consensus": summarize_rpc_endpoint_heights(endpoints),
                "endpoints": endpoints,
            })
        # Persist each round so a later interruption still leaves useful evidence.
        save()

        # Publish a compact live progress line in the GitHub Actions job summary.
        # This is additive: the JSON report remains the source of detailed evidence.
        # Emit one flushed console line per minute for live Actions log visibility.
        progress_parts = []
        for chain_id, samples in report["chains"].items():
            latest = samples[-1]
            consensus = latest.get("height_consensus") or {}
            progress_parts.append(
                f"{chain_id}: height={consensus.get('latest_height')} "
                f"rpc={consensus.get('status', 'unknown')} "
                f"agreeing={consensus.get('agreeing', 0)}/{consensus.get('responding', 0)}"
            )
        print(
            f"[{sample_number + 1}/{RECHECKS + 1}] {latest['sampled_at_utc']} "
            + " | ".join(progress_parts),
            flush=True,
        )

        summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary_path:
            rows = []
            for chain_id, samples in report["chains"].items():
                latest = samples[-1]
                consensus = latest.get("height_consensus") or {}
                height = consensus.get("latest_height")
                status = consensus.get("status", "unknown")
                responders = consensus.get("responding", 0)
                agreeing = consensus.get("agreeing", 0)
                rows.append(
                    f"| {chain_id} | {height if height is not None else '미확인'} "
                    f"| {status} ({agreeing}/{responders}) | {latest['sampled_at_utc']} |"
                )
            with open(summary_path, "a", encoding="utf-8") as summary:
                summary.write(
                    f"\n### 관측 진행: {sample_number + 1}/{RECHECKS + 1}회 "
                    f"({iso_now()})\n"
                    "| 네트워크 | 블록 높이 | RPC 판정(일치/응답) | 측정 시각(UTC) |\n"
                    "|---|---:|---|---|\n"
                    + "\n".join(rows)
                    + "\n"
                )

    all_times = [
        datetime.fromisoformat(s["sampled_at_utc"])
        for samples in report["chains"].values() for s in samples
    ]
    report["actual_observation_window_seconds"] = (
        round((max(all_times) - min(all_times)).total_seconds(), 1)
        if len(all_times) >= 2 else 0
    )
    report["chain_summaries"] = {
        chain_id: summarize_chain_samples(samples)
        for chain_id, samples in report["chains"].items()
    }
    report["completed_at_utc"] = iso_now()
    save()
    print(json.dumps(report.get("chain_summaries", {}), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
