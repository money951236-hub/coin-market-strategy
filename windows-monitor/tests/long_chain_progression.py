"""Extended 60-minute public RPC progression check for eCash, Siacoin, BSV, and Validity.

This is diagnostic-only. A stable height over a limited window is not a halt
verdict; this report records actual sample timestamps and provider agreement.
"""
import concurrent.futures
import json
import os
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
TARGETS = {"ecash", "siacoin", "bsv", "bsv_kallubi_candidate", "validity"}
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
    return chain, combined


def sample_chains(chains):
    """Run all endpoint probes concurrently across all target chains."""
    workers = max(1, sum(len(c.get("rpc_endpoints", [])) for c in chains))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(probe_chain_endpoints_parallel, chains))

def main():
    config = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))
    # Initia is intentionally excluded while its official security incident remains active.
    # Kallubi is a diagnostic-only BSV node candidate, not yet in production config.
    # Observe it for a full hour before considering it for production quorum.
    chains = [c for c in config["chains"] if c.get("chain_id") in TARGETS]
    chains.extend(live_rpc_smoke.bsv_rpc_candidates())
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
    for samples in report["chains"].values():
        times = [datetime.fromisoformat(s["sampled_at_utc"]) for s in samples]
        heights = [s["height_consensus"].get("latest_height") for s in samples]
        report["chain_summaries"] = report.get("chain_summaries", {})
        report["chain_summaries"][next(
            key for key, value in report["chains"].items() if value is samples
        )] = {
            "first_height": next((h for h in heights if h is not None), None),
            "last_height": next((h for h in reversed(heights) if h is not None), None),
            "height_changed": len({h for h in heights if h is not None}) > 1,
            "actual_window_seconds": round((max(times) - min(times)).total_seconds(), 1)
                if len(times) >= 2 else 0,
        }
    report["completed_at_utc"] = iso_now()
    save()
    print(json.dumps(report.get("chain_summaries", {}), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
