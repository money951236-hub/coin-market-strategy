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
        endpoint_auth = chain.get("endpoint_auth", {})
        for endpoint in chain.get("rpc_endpoints", []):
            started = time.perf_counter()
            if endpoint_auth.get(endpoint) in ("hgraph_api_key", "ankr_sui_graphql_key", "luniverse_environment_id"):
                auth_label = endpoint_auth[endpoint]
                results.append({
                    "endpoint": endpoint, "ok": False, "skipped": True,
                    "height": None, "latency_ms": 0,
                    "error": f"Skipped: {auth_label} credential is intentionally not available in CI",
                })
                continue
            try:
                rpc_type = endpoint_types.get(endpoint, chain["rpc_type"])
                height = app.rpc_height(client, rpc_type, endpoint)
                results.append({
                    "endpoint": endpoint, "ok": True, "skipped": False, "height": str(height),
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                    "error": None,
                })
            except Exception as exc:
                results.append({
                    "endpoint": endpoint, "ok": False, "skipped": False, "height": None,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                    "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                })
    return chain, results



def probe_bithumb_multichain_status():
    """Inspect Bithumb's unauthenticated legacy multichain status API shape.

    Keep only public field names and a few status values in the report. This
    diagnostic does not infer chain mappings or make trading/withdrawal calls.
    """
    url = "https://api.bithumb.com/public/assetsstatus/multichain/ALL"
    try:
        with httpx.Client(timeout=10.0, headers={"User-Agent": "ChainPulse-Live-Smoke/1.0"}) as client:
            response = client.get(url)
            response.raise_for_status()
            payload = response.json()
        data = payload.get("data") if isinstance(payload, dict) else None
        result = {
            "endpoint": url,
            "ok": isinstance(payload, dict) and str(payload.get("status", "")) in ("0000", "000", "0", "success"),
            "http_status": response.status_code,
            "api_status": payload.get("status") if isinstance(payload, dict) else None,
            "message": str(payload.get("message", ""))[:160] if isinstance(payload, dict) else None,
            "top_level_keys": sorted(payload.keys()) if isinstance(payload, dict) else [],
            "data_type": type(data).__name__,
            "data_count": len(data) if isinstance(data, (dict, list)) else None,
            "sample_keys": [],
            "sample_value_keys": [],
            "sample_values": [],
        }
        if isinstance(data, list):
            result["network_row_count"] = len(data)
            result["currency_count"] = len({str(item.get("currency", "")).upper() for item in data
                if isinstance(item, dict) and item.get("currency")})
            result["network_types"] = sorted({str(item.get("net_type", "")).upper() for item in data
                if isinstance(item, dict) and item.get("net_type")})
            result["status_pairs"] = sorted({
                f"{item.get('deposit_status')}:{item.get('withdrawal_status')}"
                for item in data if isinstance(item, dict)
            })
        if isinstance(data, dict):
            sample_items = list(data.items())[:5]
            result["sample_keys"] = [str(key) for key, _ in sample_items]
            for key, value in sample_items[:3]:
                if isinstance(value, dict):
                    result["sample_value_keys"] = sorted(value.keys())
                    result["sample_values"].append({"key": str(key), "value": {
                        k: value[k] for k in value.keys()
                        if k in ("deposit_status", "withdrawal_status", "net_type", "network", "network_name")
                    }})
                elif isinstance(value, list):
                    result["sample_value_keys"] = sorted(value[0].keys()) if value and isinstance(value[0], dict) else []
                    result["sample_values"].append({"key": str(key), "items": len(value),
                        "first_item": {k: value[0][k] for k in value[0].keys()
                            if k in ("deposit_status", "withdrawal_status", "net_type", "network", "network_name")}
                        if value and isinstance(value[0], dict) else None})
        elif isinstance(data, list):
            result["sample_keys"] = [str(i) for i in range(min(5, len(data)))]
            if data and isinstance(data[0], dict):
                result["sample_value_keys"] = sorted(data[0].keys())
                result["sample_values"] = [{k: item[k] for k in item.keys()
                    if k in ("currency", "deposit_status", "withdrawal_status", "net_type", "network", "network_name")}
                    for item in data[:3] if isinstance(item, dict)]
        return result
    except Exception as exc:
        return {"endpoint": url, "ok": False,
                "error": f"{type(exc).__name__}: {str(exc)[:200]}"}


def probe_bithumb_network_info():
    """Inspect Bithumb's public network metadata endpoint without guessing fields."""
    url = "https://api.bithumb.com/public/network-info"
    try:
        with httpx.Client(timeout=10.0, headers={"User-Agent": "ChainPulse-Live-Smoke/1.0"}) as client:
            response = client.get(url)
            response.raise_for_status()
            payload = response.json()
        data = payload.get("data") if isinstance(payload, dict) else None
        result = {
            "endpoint": url,
            "ok": response.status_code == 200 and isinstance(payload, dict),
            "http_status": response.status_code,
            "api_status": payload.get("status") if isinstance(payload, dict) else None,
            "message": str(payload.get("message", ""))[:160] if isinstance(payload, dict) else None,
            "top_level_keys": sorted(payload.keys()) if isinstance(payload, dict) else [],
            "data_type": type(data).__name__,
            "data_count": len(data) if isinstance(data, (dict, list)) else None,
            "sample_keys": [],
            "sample_values": [],
        }
        if isinstance(data, list):
            result["sample_keys"] = [str(i) for i in range(min(10, len(data)))]
            result["sample_values"] = data[:10]
            result["network_catalog"] = [
                {"net_type": str(item.get("net_type", "")), "net_name": str(item.get("net_name", ""))}
                for item in data if isinstance(item, dict) and item.get("net_type")
            ]
        elif isinstance(data, dict):
            result["sample_keys"] = [str(k) for k in list(data.keys())[:10]]
            for key, value in list(data.items())[:10]:
                result["sample_values"].append({"key": str(key), "value": value})
        return result
    except Exception as exc:
        return {"endpoint": url, "ok": False,
                "error": f"{type(exc).__name__}: {str(exc)[:200]}"}

def main():
    config = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))
    chains = config["chains"]
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(probe, chains))

    bithumb_public_status = probe_bithumb_multichain_status()
    bithumb_network_info = probe_bithumb_network_info()
    bithumb_catalog = bithumb_network_info.get("network_catalog", [])
    bithumb_mapping = []
    for item in bithumb_catalog:
        net_type = item.get("net_type")
        resolved = app.resolve_exchange_network({"net_type": net_type}, chains) if net_type else None
        bithumb_mapping.append({
            "net_type": net_type,
            "net_name": item.get("net_name"),
            "chain_id": resolved["chain_id"] if resolved else None,
            "chain_name": resolved["name"] if resolved else None,
        })
    bithumb_mapped = [item for item in bithumb_mapping if item["chain_id"]]
    bithumb_unmapped = [item for item in bithumb_mapping if not item["chain_id"]]
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "meaning": "Endpoint reachability snapshot only; not proof of chain health or halt.",
        "network_count": len(chains),
        "networks": [],
        "bithumb_public_multichain_status": bithumb_public_status,
        "bithumb_public_network_info": bithumb_network_info,
        "bithumb_network_mapping": {
            "total_network_types": len(bithumb_mapping),
            "mapped_count": len(bithumb_mapped),
            "unmapped_count": len(bithumb_unmapped),
            "mapped": bithumb_mapped,
            "unmapped": bithumb_unmapped,
        },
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
        bad = [r for r in endpoints if not r["ok"] and not r.get("skipped")]
        skipped = [r for r in endpoints if r.get("skipped")]
        status = "PASS" if good else ("NEEDS_CREDENTIALS" if skipped and not bad else "UNAVAILABLE")
        passed += bool(good)
        failed += not bool(good)
        height_consensus = app.summarize_rpc_endpoint_heights(endpoints)
        details = "; ".join(
            f"height {r['height']} ({r['latency_ms']} ms)" if r["ok"] else
            f"{('SKIPPED' if r.get('skipped') else r['error'])} ({r['latency_ms']} ms)" for r in endpoints
        ) or "No RPC endpoint configured"
        details += f"; height agreement {height_consensus['status']} ({height_consensus['agreeing']}/{height_consensus['responding']}, spread {height_consensus['height_spread']})"
        lines.append(f"| {chain['name']} | {chain['ticker']} | {status} | {details.replace('|', '/')} |")
        height_consensus = app.summarize_rpc_endpoint_heights(endpoints)
        report["networks"].append({
            "chain_id": chain["chain_id"], "name": chain["name"],
            "ticker": chain["ticker"], "rpc_type": chain["rpc_type"],
            "status": status, "height_consensus": height_consensus,
            "endpoints": endpoints,
        })

    report["responding_networks"] = int(passed)
    report["unavailable_networks"] = int(failed)
    report["credential_skipped_endpoints"] = sum(1 for _, endpoints in results for endpoint in endpoints if endpoint.get("skipped"))
    report_path = ROOT / "live_rpc_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    lines += ["", f"Summary: {passed}/{len(chains)} networks had at least one responding endpoint; "
              f"{failed} unavailable at test time.", "",
              f"Bithumb public multichain status endpoint: {'PASS' if bithumb_public_status.get('ok') else 'CHECK'} · "
              f"HTTP {bithumb_public_status.get('http_status', 'n/a')} · data type {bithumb_public_status.get('data_type', 'n/a')} · "
              f"records {bithumb_public_status.get('data_count', 'n/a')}", "",
              f"Bithumb public network-info endpoint: {'PASS' if bithumb_network_info.get('ok') else 'CHECK'} · "
              f"HTTP {bithumb_network_info.get('http_status', 'n/a')} · data type {bithumb_network_info.get('data_type', 'n/a')} · "
              f"records {bithumb_network_info.get('data_count', 'n/a')}", "",
              f"Bithumb network mapping: {len(bithumb_mapped)}/{len(bithumb_mapping)} network identifiers mapped; "
              f"{len(bithumb_unmapped)} remain unmapped.", "",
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
