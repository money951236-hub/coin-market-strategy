import concurrent.futures
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app


def probe(chain):
    results = []
    with httpx.Client(timeout=8.0, headers={"User-Agent": "ChainPulse-Live-Smoke/1.0"}) as client:
        endpoint_types = chain.get("rpc_type_by_endpoint", {})
        for endpoint in chain.get("rpc_endpoints", []):
            started = time.perf_counter()
            try:
                rpc_type = endpoint_types.get(endpoint, chain["rpc_type"])
                height = app.rpc_height(client, rpc_type, endpoint)
                results.append({
                    "endpoint": endpoint, "ok": True, "height": str(height),
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                    "error": None,
                })
            except Exception as exc:
                results.append({
                    "endpoint": endpoint, "ok": False, "height": None,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                    "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                })
    return chain, results


def main():
    config = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))
    chains = config["chains"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(probe, chains))

    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "meaning": "Endpoint reachability snapshot only; not proof of chain health or halt.",
        "network_count": len(chains),
        "networks": [],
    }
    lines = [
        "## ChainPulse live RPC smoke test", "",
        "A successful result means the configured endpoint returned a parseable height. "
        "It does not prove chain liveness; a failure does not prove a chain halt.", "",
        "| Network | Ticker | RPC result | Details |",
        "|---|---:|---:|---|",
    ]
    passed = failed = 0
    for chain, endpoints in results:
        good = [r for r in endpoints if r["ok"]]
        bad = [r for r in endpoints if not r["ok"]]
        status = "PASS" if good else "UNAVAILABLE"
        passed += bool(good)
        failed += not bool(good)
        details = "; ".join(
            f"height {r['height']} ({r['latency_ms']} ms)" if r["ok"] else
            f"{r['error']} ({r['latency_ms']} ms)" for r in endpoints
        ) or "No RPC endpoint configured"
        lines.append(f"| {chain['name']} | {chain['ticker']} | {status} | {details.replace('|', '/')} |")
        report["networks"].append({
            "chain_id": chain["chain_id"], "name": chain["name"],
            "ticker": chain["ticker"], "rpc_type": chain["rpc_type"],
            "status": status, "endpoints": endpoints,
        })

    report["responding_networks"] = int(passed)
    report["unavailable_networks"] = int(failed)
    report_path = ROOT / "live_rpc_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    lines += ["", f"Summary: {passed}/{len(chains)} networks had at least one responding endpoint; "
              f"{failed} unavailable at test time.", "",
              "Detailed endpoint report: live_rpc_report.json"]
    summary = "\n".join(lines) + "\n"
    print(summary)
    summary_path = os.getenv("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as stream:
            stream.write(summary)
    # Diagnostic only: public RPC downtime must not prevent packaging.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
