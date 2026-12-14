import concurrent.futures
import json
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app


def probe(chain):
    results = []
    with httpx.Client(timeout=8.0, headers={"User-Agent": "ChainPulse-Live-Smoke/1.0"}) as client:
        for endpoint in chain.get("rpc_endpoints", []):
            try:
                height = app.rpc_height(client, chain["rpc_type"], endpoint)
                results.append((endpoint, True, str(height)))
            except Exception as exc:
                results.append((endpoint, False, f"{type(exc).__name__}: {str(exc)[:140]}"))
    return chain, results


def main():
    config = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))
    chains = config["chains"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(probe, chains))

    lines = [
        "## ChainPulse live RPC smoke test",
        "",
        "Informational only: a failed public RPC probe is not evidence of a chain halt.",
        "",
        "| Network | Ticker | RPC result | Details |",
        "|---|---:|---:|---|",
    ]
    passed = 0
    failed = 0
    for chain, endpoints in results:
        good = [r for r in endpoints if r[1]]
        bad = [r for r in endpoints if not r[1]]
        if good:
            passed += 1
            detail = "; ".join(f"height {r[2]}" for r in good)
            status = "PASS"
        else:
            failed += 1
            status = "UNAVAILABLE"
            detail = "; ".join(r[2] for r in bad) or "No RPC endpoint configured"
        lines.append(f"| {chain['name']} | {chain['ticker']} | {status} | {detail.replace('|', '/')} |")

    lines += ["", f"Summary: {passed}/{len(chains)} networks responded; {failed} unavailable at test time."]
    summary = "\n".join(lines) + "\n"
    print(summary)
    summary_path = os.getenv("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as stream:
            stream.write(summary)
    # Keep this diagnostic non-blocking: public RPC downtime must not prevent packaging.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
