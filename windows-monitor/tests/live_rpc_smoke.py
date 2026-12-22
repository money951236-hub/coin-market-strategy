import concurrent.futures
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app


def classify_probe_status(endpoints, height_consensus):
    """Describe RPC reachability without presenting one responding URL as healthy quorum."""
    good = [item for item in endpoints if item.get("ok")]
    failed = [item for item in endpoints if not item.get("ok") and not item.get("skipped")]
    skipped = [item for item in endpoints if item.get("skipped")]
    if not good:
        return "NEEDS_CREDENTIALS" if skipped and not failed else "UNAVAILABLE"
    if height_consensus.get("status") == "divergent":
        return "DIVERGENT_HEIGHTS"
    # SINGLE_ENDPOINT means only one URL is configured. If multiple URLs
    # are configured but just one responds, report partial availability.
    if len(endpoints) == 1 and height_consensus.get("status") == "single":
        return "SINGLE_ENDPOINT"
    if failed or skipped or len(good) != len(endpoints):
        return "PARTIAL_RESPONSE"
    if height_consensus.get("status") == "single":
        return "SINGLE_ENDPOINT"
    if height_consensus.get("status") == "quorum":
        return "HEIGHTS_AGREE"
    return "RESPONDING_UNCONFIRMED"


def redact_endpoint_url(value):
    """Keep only URL scheme and host; never publish RPC paths, queries, fragments, or userinfo."""
    if not isinstance(value, str):
        return value
    try:
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return "[REDACTED_ENDPOINT]"
        host = parsed.hostname
        if parsed.port:
            host = f"{host}:{parsed.port}"
        return f"{parsed.scheme}://{host}/[REDACTED]"
    except (TypeError, ValueError):
        return "[REDACTED_ENDPOINT]"


def sanitize_report_payload(value, key=None):
    """Recursively redact raw endpoint URLs and URLs echoed in error strings."""
    if isinstance(value, dict):
        return {
            item_key: sanitize_report_payload(item_value, item_key)
            for item_key, item_value in value.items()
        }
    if isinstance(value, list):
        return [sanitize_report_payload(item) for item in value]
    if isinstance(value, str):
        if key == "endpoint":
            return redact_endpoint_url(value)
        if key == "error":
            # Error messages may echo the full request URL, including credentials.
            import re
            return re.sub(
                r"https?://[^\s'\"<>]+",
                lambda match: redact_endpoint_url(match.group(0).rstrip(".,);")),
                value,
            )
    return value


def endpoint_provider_metadata(chain):
    """Expose configured provider labels without leaking URL paths or claiming verification."""
    configured = chain.get("rpc_endpoint_providers", {})
    rows = []
    for endpoint in chain.get("rpc_endpoints", []):
        host = urlparse(endpoint).hostname or "invalid-or-local-endpoint"
        label = configured.get(endpoint)
        operator_identity = app.rpc_endpoint_provider_identity(endpoint, label)
        if label == "drpc_gateway":
            identity_status = "gateway_excluded"
        elif operator_identity:
            identity_status = "verified_operator_domain"
        elif label:
            identity_status = "configured_label_unverified"
        else:
            identity_status = "unknown"
        rows.append({
            "endpoint_host": host,
            "provider_label": label,
            "operator_identity": operator_identity,
            "identity_status": identity_status,
        })
    return rows


def probe(chain, timeout_seconds=3.0):
    results = []
    with httpx.Client(timeout=timeout_seconds, headers={"User-Agent": "ChainPulse-Live-Smoke/1.0"}) as client:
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
                expected_chain_id = chain.get("expected_chain_id") if rpc_type == "evm" else None
                expected_network_id = chain.get("expected_network_id") if rpc_type == "tendermint" else None
                actual_chain_id = None
                chain_identity_status = "not_applicable"
                if rpc_type == "evm":
                    identity = client.post(endpoint, json={"jsonrpc":"2.0","id":1,"method":"eth_chainId","params":[]})
                    identity.raise_for_status()
                    identity_payload = identity.json()
                    if not isinstance(identity_payload, dict) or identity_payload.get("error") or not isinstance(identity_payload.get("result"), str):
                        raise ValueError(f"Invalid eth_chainId response: {str(identity_payload)[:160]}")
                    actual_chain_id = int(identity_payload["result"], 16)
                    if expected_chain_id is None:
                        chain_identity_status = "unverified_expected_id_missing"
                    elif actual_chain_id != int(expected_chain_id):
                        raise ValueError(f"Wrong chain ID: expected {expected_chain_id}, got {actual_chain_id}")
                    else:
                        chain_identity_status = "verified"
                elif rpc_type == "tendermint" and expected_network_id:
                    chain_identity_status = "verified_by_status_network_id"
                height = app.rpc_height(
                    client,
                    rpc_type,
                    endpoint,
                    expected_chain_id=expected_chain_id,
                    expected_network_id=expected_network_id,
                )
                sampled_at = datetime.now(timezone.utc)
                endpoint_result = {
                    "endpoint": endpoint, "ok": True, "skipped": False, "height": str(height),
                    "chain_identity_status": chain_identity_status,
                    "chain_id_verified": (actual_chain_id == int(expected_chain_id)) if expected_chain_id is not None else None,
                    "actual_chain_id": actual_chain_id,
                    "expected_chain_id": expected_chain_id,
                    "expected_network_id": expected_network_id,
                    "sampled_at_utc": sampled_at.isoformat(),
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                    "error": None,
                }
                # For eligible networks, capture the timestamp of the observed tip as
                # well as its height. Reachability and matching heights alone
                # cannot explain a persistent stall alert.
                if rpc_type in ("bitcoin_esplora", "bitcoin_jsonrpc", "bsv_chain_info", "tendermint", "sia_explorer_tip"):
                    timestamp_chain = {
                        "rpc_type": rpc_type,
                        "rpc_endpoints": [endpoint],
                    }
                    tip_timestamp = app.rpc_latest_block_timestamp(client, timestamp_chain, height)
                    if tip_timestamp is not None:
                        endpoint_result["tip_timestamp_utc"] = datetime.fromtimestamp(
                            tip_timestamp, timezone.utc
                        ).isoformat()
                        endpoint_result["tip_age_seconds"] = round(
                            max(0.0, sampled_at.timestamp() - tip_timestamp), 1
                        )
                    else:
                        endpoint_result["tip_timestamp_utc"] = None
                        endpoint_result["tip_age_seconds"] = None
                results.append(endpoint_result)
            except Exception as exc:
                results.append({
                    "endpoint": endpoint, "ok": False, "skipped": False, "height": None,
                    "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                    "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                })
    return chain, results




def probe_sia_api_surface_consistency(timeout_seconds=5.0):
    """Compare SiaScan consensus and explorer tips; same host, never independent quorum."""
    base = "https://api.siascan.com"
    result = {
        "provider": "SiaScan",
        "base_host": "api.siascan.com",
        "independent_provider": False,
        "production_quorum": False,
        "meaning": "Two API surfaces on the same provider. A mismatch can reveal explorer indexing lag, not independent network consensus.",
        "surfaces": {},
    }
    try:
        with httpx.Client(timeout=timeout_seconds, headers={"User-Agent": "ChainPulse-Live-Smoke/1.0"}) as client:
            for surface, path in (("consensus_tip", "/consensus/tip"), ("explorer_tip", "/explorer/tip")):
                try:
                    response = client.get(base + path)
                    response.raise_for_status()
                    payload = response.json()
                    index = payload.get("index", payload) if isinstance(payload, dict) else {}
                    height = index.get("height") if isinstance(index, dict) else None
                    if height is None and isinstance(payload, dict):
                        tip = payload.get("tip")
                        height = tip.get("height") if isinstance(tip, dict) else None
                    if height is None:
                        raise ValueError("response missing tip height")
                    result["surfaces"][surface] = {"ok": True, "height": str(app.require_nonnegative_integer(height, field="Sia tip height"))}
                except Exception as exc:
                    result["surfaces"][surface] = {"ok": False, "height": None, "error": f"{type(exc).__name__}: {str(exc)[:160]}"}
        heights = [item["height"] for item in result["surfaces"].values() if item.get("ok")]
        result["status"] = (
            "MATCH" if len(heights) == 2 and heights[0] == heights[1] else
            "MISMATCH" if len(heights) == 2 else
            "PARTIAL" if len(heights) == 1 else "UNAVAILABLE"
        )
        result["height_difference"] = abs(int(heights[0]) - int(heights[1])) if len(heights) == 2 else None
    except Exception as exc:
        result["status"] = "UNAVAILABLE"
        result["error"] = f"{type(exc).__name__}: {str(exc)[:160]}"
    return result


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

def map_bithumb_network_catalog(catalog, configured_chains):
    """Map exchange network identifiers against the full catalogue, not a diagnostic subset."""
    rows = []
    for item in catalog:
        net_type = item.get("net_type")
        resolved = app.resolve_exchange_networks({"net_type": net_type}, configured_chains) if net_type else []
        rows.append({
            "net_type": net_type,
            "net_name": item.get("net_name"),
            "mapping_status": (
                "unmapped" if not resolved else
                "mapped_single" if len(resolved) == 1 else
                "mapped_network_family"
            ),
            "chain_id": resolved[0]["chain_id"] if len(resolved) == 1 else None,
            "chain_name": resolved[0]["name"] if len(resolved) == 1 else None,
            "chain_ids": [chain["chain_id"] for chain in resolved],
            "chain_names": [chain["name"] for chain in resolved],
        })
    return rows



def sia_hub_rpc_candidates():
    """SiaHub public consensus endpoint; diagnostic-only candidate, independence unverified."""
    return [{
        "chain_id": "siacoin_siahub_candidate",
        "name": "Sia Mainnet · SiaHub consensus API candidate",
        "ticker": "SC",
        "rpc_type": "sia_hub_consensus",
        "rpc_endpoints": ["https://explorer.siahub.info"],
        "provider": "SiaHub",
        "rpc_endpoint_providers": {
            "https://explorer.siahub.info": "siahub",
        },
        "configured_for_monitoring": False,
        "production_quorum": False,
        "meaning": "Public read-only consensus height endpoint. Diagnostic candidate only until repeated progression and independent operation are verified.",
    }]


def bsv_rpc_candidates():
    """Kallubi's documented read-only BSV mainnet node; diagnostic only until validated."""
    return [{
        "chain_id": "bsv_kallubi_candidate",
        "name": "Bitcoin SV Mainnet · Kallubi independent-node candidate",
        "ticker": "BSV",
        "rpc_type": "bsv_chain_info",
        "rpc_endpoints": ["https://node.kallubi-bsv-explorer.de/v1/bsv/main"],
        "provider": "Kallubi",
        "rpc_endpoint_providers": {
            "https://node.kallubi-bsv-explorer.de/v1/bsv/main": "kallubi",
        },
        "configured_for_monitoring": False,
        "production_quorum": False,
        "meaning": "Documented read-only BSV mainnet node API. Candidate only; must show repeated height progression and operator independence before production use.",
    }]


def is_progression_target(chain_id):
    """Networks receiving repeated live progression samples in CI."""
    return chain_id in {"ecash", "siacoin", "siacoin_siahub_candidate", "bsv", "bsv_kallubi_candidate"} or chain_id.startswith(("qkc_", "worldchain_"))

def select_progression_targets(chains, candidate_chains=None):
    """Select slow PoW chains plus explicitly supported fast diagnostic candidates."""
    candidates = list(candidate_chains or [])
    selected = [
        chain for chain in chains
        if chain.get("chain_id") in {"ecash", "siacoin", "bsv"}
        or str(chain.get("chain_id", "")).startswith("qkc_")
    ]
    return selected + candidates


def select_probe_chains(all_chains, audit_mode=None, targeted_only=None, github_actions=None):
    """Select the diagnostic scope explicitly; full mode overrides CI's safe default."""
    mode = str(audit_mode or "").strip().lower()
    if mode == "full":
        eligible = [chain for chain in all_chains if not (isinstance(chain.get("official_incident"), dict) and chain["official_incident"].get("status") == "active")]
        return eligible, "full_catalogue_without_active_official_incidents"
    in_ci = (os.getenv("GITHUB_ACTIONS") == "true") if github_actions is None else bool(github_actions)
    targeted = (os.getenv("CHAINPULSE_TARGETED_ONLY") == "1") if targeted_only is None else bool(targeted_only)
    if targeted or in_ci:
        selected = [
            chain for chain in all_chains
            if chain.get("chain_id") in {"ecash", "siacoin", "bsv"}
            or str(chain.get("chain_id", "")).startswith("qkc_")
        ]
        return selected, "targeted_progression_subset"
    eligible = [chain for chain in all_chains if not (isinstance(chain.get("official_incident"), dict) and chain["official_incident"].get("status") == "active")]
    return eligible, "full_catalogue_without_active_official_incidents"


def worldchain_rpc_candidates():
    """Public World Chain RPC candidates; verify chain ID 480 and repeated progress before use."""
    candidates = [
        {
            "chain_id": "worldchain_thirdweb_candidate",
            "name": "World Chain Mainnet · thirdweb candidate",
            "provider": "thirdweb",
            "rpc_endpoints": ["https://480.rpc.thirdweb.com"],
        },
        {
            "chain_id": "worldchain_drpc_candidate",
            "name": "World Chain Mainnet · dRPC candidate",
            "provider": "dRPC",
            "rpc_endpoints": ["https://worldchain.drpc.org"],
        },
        {
            "chain_id": "worldchain_tenderly_candidate",
            "name": "World Chain Mainnet · Tenderly candidate",
            "provider": "Tenderly",
            "rpc_endpoints": ["https://worldchain-mainnet.gateway.tenderly.co"],
        },
    ]
    return [{
        **candidate,
        "ticker": "WLD",
        "rpc_type": "evm",
        "avg_block_time": 2,
        "progress_label": "높이",
        "expected_chain_id": 480,
        "configured_for_monitoring": False,
        "production_quorum": False,
        "meaning": "Diagnostic-only public endpoint. Must return EVM chain ID 480 and show repeated height progression; not production quorum.",
    } for candidate in candidates]

def qkc_rpc_candidates():
    """Documented official alternate shard RPCs; diagnostic only, not independent-provider quorum."""
    return [{
        "chain_id": f"qkc_shard_{shard}_official_http_candidate",
        "name": f"QuarkChain Shard {shard} · official alternate HTTP RPC candidate",
        "ticker": "QKC",
        "rpc_type": "evm",
        "rpc_endpoints": [f"http://eth-jrpc.mainnet.quarkchain.io:{39000 + shard}"],
        "provider": "QuarkChain official alternate HTTP RPC",
        "configured_for_monitoring": False,
        "production_quorum": False,
        "meaning": "Officially documented alternate URL; same operator, so not counted as an independent provider or production quorum.",
    } for shard in range(8)]



def summarize_progression_samples(samples):
    """Separate majority-consensus progress from a single endpoint's movement."""
    ordered = sorted(samples, key=lambda sample: sample.get("sample_number", 0))
    if not ordered:
        return {
            "sample_count": 0, "observed_window_seconds": 0.0,
            "initial_height": None, "final_height": None,
            "consensus_initial_height": None, "consensus_final_height": None,
            "consensus_height_progressed": None, "any_endpoint_progressed": None,
            "height_progressed": None, "height_progression_status": "insufficient_data",
            "rpc_failures": 0, "credential_skips": 0, "endpoints": {},
        }

    def as_height(value):
        try:
            return int(str(value))
        except (TypeError, ValueError):
            return None

    times = [
        datetime.fromisoformat(sample["sampled_at_utc"])
        for sample in ordered if sample.get("sampled_at_utc")
    ]
    window = (max(times) - min(times)).total_seconds() if len(times) >= 2 else 0.0
    endpoint_samples = {}
    for sample in ordered:
        for endpoint in sample.get("endpoints", []):
            host = urlparse(endpoint.get("endpoint", "")).hostname or "unknown-endpoint"
            endpoint_samples.setdefault(host, []).append(endpoint)

    endpoint_summary = {}
    for host, observations in endpoint_samples.items():
        valid = [as_height(item.get("height")) for item in observations if item.get("ok")]
        valid = [height for height in valid if height is not None]
        progressed = (valid[-1] > valid[0]) if len(valid) >= 2 else None
        timestamp_observations = [
            item for item in observations
            if item.get("ok") and item.get("tip_timestamp_utc")
        ]
        timestamp_values = []
        for item in timestamp_observations:
            try:
                parsed = datetime.fromisoformat(
                    str(item["tip_timestamp_utc"]).replace("Z", "+00:00")
                )
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                timestamp_values.append(parsed.astimezone(timezone.utc))
            except (TypeError, ValueError, OverflowError):
                continue
        timestamp_progressed = (
            timestamp_values[-1] > timestamp_values[0]
            if len(timestamp_values) >= 2 else None
        )
        valid_ages = [
            float(item["tip_age_seconds"])
            for item in observations
            if item.get("ok") and isinstance(item.get("tip_age_seconds"), (int, float))
            and item.get("tip_age_seconds") >= 0
        ]
        endpoint_summary[host] = {
            "initial_height": valid[0] if valid else None,
            "final_height": valid[-1] if valid else None,
            "height_progressed": progressed,
            "initial_tip_timestamp_utc": timestamp_values[0].isoformat() if timestamp_values else None,
            "final_tip_timestamp_utc": timestamp_values[-1].isoformat() if timestamp_values else None,
            "tip_timestamp_progressed": timestamp_progressed,
            "latest_tip_age_seconds": valid_ages[-1] if valid_ages else None,
            "rpc_failures": sum(
                1 for item in observations
                if not item.get("ok") and not item.get("skipped")
            ),
            "credential_skips": sum(1 for item in observations if item.get("skipped")),
            "last_errors": [
                item.get("error", "")
                for item in observations
                if not item.get("ok") and not item.get("skipped") and item.get("error")
            ][-3:],
        }

    def consensus_height(sample):
        heights = [
            as_height(endpoint.get("height"))
            for endpoint in sample.get("endpoints", [])
            if endpoint.get("ok")
        ]
        heights = [height for height in heights if height is not None]
        consensus, agreeing = app.rpc_consensus(heights)
        has_majority = bool(heights) and agreeing * 2 > len(sample.get("endpoints", []))
        return consensus if has_majority else None

    first_height = ordered[0].get("height_consensus", {}).get("latest_height")
    last_height = ordered[-1].get("height_consensus", {}).get("latest_height")
    consensus_first = consensus_height(ordered[0])
    consensus_last = consensus_height(ordered[-1])
    consensus_progress = (
        consensus_last > consensus_first
        if consensus_first is not None and consensus_last is not None else None
    )
    progressed_values = [
        item["height_progressed"] for item in endpoint_summary.values()
        if item["height_progressed"] is not None
    ]
    any_endpoint_progress = any(progressed_values) if progressed_values else None
    if consensus_progress is True:
        progression_status = "consensus_progressed"
    elif consensus_progress is False:
        progression_status = "consensus_stable"
    elif any_endpoint_progress:
        progression_status = "endpoint_only_progression"
    else:
        progression_status = "insufficient_consensus"

    return {
        "sample_count": len(ordered),
        "observed_window_seconds": round(window, 1),
        "initial_height": first_height,
        "final_height": last_height,
        "consensus_initial_height": consensus_first,
        "consensus_final_height": consensus_last,
        "consensus_height_progressed": consensus_progress,
        "any_endpoint_progressed": any_endpoint_progress,
        # Compatibility field now means majority-supported progression only.
        "height_progressed": consensus_progress,
        "height_progression_status": progression_status,
        "tip_timestamp_summary": {
            "available_endpoint_count": sum(
                item["final_tip_timestamp_utc"] is not None
                for item in endpoint_summary.values()
            ),
            "freshest_tip_age_seconds": min(
                (item["latest_tip_age_seconds"] for item in endpoint_summary.values()
                 if item["latest_tip_age_seconds"] is not None),
                default=None,
            ),
            "meaning": "Block-header timestamps help distinguish an old tip from a stale RPC response. Timestamp age is diagnostic context only and never independently triggers a halt alert.",
        },
        "rpc_failures": sum(item["rpc_failures"] for item in endpoint_summary.values()),
        "credential_skips": sum(item["credential_skips"] for item in endpoint_summary.values()),
        "endpoints": endpoint_summary,
    }

def main():
    config = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))
    all_chains = config["chains"]
    chains, probe_scope = select_probe_chains(
        all_chains,
        audit_mode=os.getenv("CHAINPULSE_RPC_AUDIT_MODE"),
    )
    # Full-catalogue mode is an explicit, read-only audit override. Normal CI
    # remains focused unless the workflow opts in; exchange mapping always uses
    # the complete catalogue regardless of probe scope.
    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        results = list(pool.map(probe, chains))

    candidate_chains = qkc_rpc_candidates() + worldchain_rpc_candidates() + bsv_rpc_candidates() + sia_hub_rpc_candidates()
    # These are independent, read-only diagnostic probes. Run them concurrently
    # so one slow public endpoint cannot delay the remaining candidates.
    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(candidate_chains))) as pool:
        candidate_initial_results = list(pool.map(probe, candidate_chains))

    # A single RPC snapshot cannot establish whether blocks are progressing.
    # Re-sample slow proof-of-work networks twice, five minutes apart, and
    # compare endpoint heights across a roughly ten-minute observation window.
    progression = {}
    target_chains = select_progression_targets(chains, candidate_chains)
    # Reuse the initial snapshot above as sample 0. eCash, Siacoin, and BSV
    # target roughly ten-minute PoW blocks; 30-second rechecks are too short.
    # Take two five-minute rechecks concurrently (about ten minutes total).
    # Faster QKC / diagnostic candidate networks retain 30-second rechecks.
    for chain, endpoints in results + candidate_initial_results:
        if not is_progression_target(chain.get("chain_id", "")):
            continue
        observed_at = max(
            (r.get("sampled_at_utc") for r in endpoints if r.get("sampled_at_utc")),
            default=datetime.now(timezone.utc).isoformat(),
        )
        sample = {
            "sample_number": 0,
            "sampled_at_utc": observed_at,
            "height_consensus": app.summarize_rpc_endpoint_heights(endpoints),
            "endpoints": endpoints,
        }
        if chain.get("chain_id") == "siacoin":
            sample["sia_api_surface_consistency"] = probe_sia_api_surface_consistency()
        progression.setdefault(chain["chain_id"], []).append(sample)

    slow_targets = [c for c in target_chains if c.get("chain_id") in {"ecash", "siacoin", "siacoin_siahub_candidate", "bsv", "bsv_kallubi_candidate"}]
    fast_targets = [c for c in target_chains if c.get("chain_id") not in {"ecash", "siacoin", "siacoin_siahub_candidate", "bsv", "bsv_kallubi_candidate"}]
    for sample_number in (1, 2):
        if slow_targets:
            time.sleep(300)
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(slow_targets)) as pool:
                sampled = list(pool.map(probe, slow_targets))
            for chain, endpoints in sampled:
                observed_at = max(
                    (r.get("sampled_at_utc") for r in endpoints if r.get("sampled_at_utc")),
                    default=datetime.now(timezone.utc).isoformat(),
                )
                sample = {
                    "sample_number": sample_number,
                    "sampled_at_utc": observed_at,
                    "height_consensus": app.summarize_rpc_endpoint_heights(endpoints),
                    "endpoints": endpoints,
                }
                if chain.get("chain_id") == "siacoin":
                    sample["sia_api_surface_consistency"] = probe_sia_api_surface_consistency()
                progression.setdefault(chain["chain_id"], []).append(sample)
        if fast_targets:
            time.sleep(30)
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(fast_targets)) as pool:
                sampled = list(pool.map(probe, fast_targets))
            for chain, endpoints in sampled:
                observed_at = max(
                    (r.get("sampled_at_utc") for r in endpoints if r.get("sampled_at_utc")),
                    default=datetime.now(timezone.utc).isoformat(),
                )
                progression.setdefault(chain["chain_id"], []).append({
                    "sample_number": sample_number,
                    "sampled_at_utc": observed_at,
                    "height_consensus": app.summarize_rpc_endpoint_heights(endpoints),
                    "endpoints": endpoints,
                })

    all_sample_times = [
        datetime.fromisoformat(sample["sampled_at_utc"])
        for samples in progression.values() for sample in samples
    ]
    actual_observation_window = (
        max(all_sample_times) - min(all_sample_times)
    ).total_seconds() if len(all_sample_times) >= 2 else 0
    for samples in progression.values():
        times = [datetime.fromisoformat(s["sampled_at_utc"]) for s in samples]
        samples[-1]["observed_window_seconds"] = (
            max(times) - min(times)
        ).total_seconds() if len(times) >= 2 else 0
    progression_summaries = {
        chain_id: summarize_progression_samples(samples)
        for chain_id, samples in progression.items()
    }

    sia_api_surface_consistency = probe_sia_api_surface_consistency()
    sia_surface_samples = progression.get("siacoin", [])
    sia_surface_heights = {
        surface: [
            int(sample["sia_api_surface_consistency"]["surfaces"][surface]["height"])
            for sample in sia_surface_samples
            if sample.get("sia_api_surface_consistency", {}).get("surfaces", {}).get(surface, {}).get("ok")
        ]
        for surface in ("consensus_tip", "explorer_tip")
    }
    sia_surface_progression = {
        "provider": "SiaScan",
        "independent_provider": False,
        "production_quorum": False,
        "sample_count": len(sia_surface_samples),
        "surfaces": {
            surface: {
                "heights": heights,
                "height_progressed": (heights[-1] > heights[0]) if len(heights) >= 2 else None,
                "initial_height": heights[0] if heights else None,
                "final_height": heights[-1] if heights else None,
            }
            for surface, heights in sia_surface_heights.items()
        },
        "meaning": "Repeated observations of two API surfaces on the same SiaScan provider. Progress proves observed tip movement at that provider, not independent-provider quorum."
    }
    bithumb_network_info = probe_bithumb_network_info()
    bithumb_catalog = bithumb_network_info.get("network_catalog", [])
    bithumb_mapping = map_bithumb_network_catalog(bithumb_catalog, all_chains)
    bithumb_mapped = [item for item in bithumb_mapping if item["mapping_status"] != "unmapped"]
    bithumb_single_mapped = [item for item in bithumb_mapping if item["mapping_status"] == "mapped_single"]
    bithumb_family_mapped = [item for item in bithumb_mapping if item["mapping_status"] == "mapped_network_family"]
    bithumb_unmapped = [item for item in bithumb_mapping if item["mapping_status"] == "unmapped"]
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "meaning": "Endpoint reachability snapshot only; not proof of chain health or halt.",
        "network_count": len(chains),
        "configured_chain_count": len(all_chains),
        "probe_scope": probe_scope,
        "configured_endpoint_count": sum(len(c.get("rpc_endpoints", [])) for c in chains),
        "networks": [],
        "targeted_progression_observations": {
            "observation_window_seconds": round(actual_observation_window, 1),
            "meaning": "Three snapshots per chain. eCash, Siacoin, and Bitcoin SV use two five-minute rechecks (about ten minutes total) because their average block intervals are about ten minutes; faster QKC and diagnostic candidates use two 30-second rechecks. observation_window_seconds is measured from actual sample timestamps. Stable heights alone do not prove a halt; height increases prove observed progression.",
            "chains": progression,
            "per_network_summary": progression_summaries,
        },
        "unconfigured_provider_candidates": [{
            "chain_id": candidate["chain_id"],
            "provider": candidate.get("provider", "LavenderFive"),
            "endpoint": candidate["rpc_endpoints"][0],
            "configured_for_monitoring": candidate.get("configured_for_monitoring", False),
            "production_quorum": candidate.get("production_quorum", False),
            "meaning": candidate.get(
                "meaning",
                "Diagnostic candidate only; no API key is supplied. Not included in production RPC quorum or exchange network mapping.",
            ),
            "observations": progression.get(candidate["chain_id"], []),
        } for candidate in candidate_chains],
        "siacoin_api_surface_consistency": sia_api_surface_consistency,
        "siacoin_api_surface_progression": sia_surface_progression,
        "bithumb_public_network_info": bithumb_network_info,
        "bithumb_network_mapping": {
            "total_network_types": len(bithumb_mapping),
            "mapped_count": len(bithumb_mapped),
            "single_chain_count": len(bithumb_single_mapped),
            "multi_chain_family_count": len(bithumb_family_mapped),
            "unmapped_count": len(bithumb_unmapped),
            "mapped": bithumb_mapped,
            "unmapped": bithumb_unmapped,
        },
    }
    lines = [
        "## ChainPulse live RPC smoke test", "",
        "Statuses distinguish endpoint reachability, partial responses, and height agreement. "
        "HEIGHTS_AGREE is not proof of chain liveness or independent-provider quorum; "
        "a failure does not prove a chain halt.", "",
        "| Network | Ticker | RPC result | Details |",
        "|---|---:|---:|---|",
    ]
    passed = failed = 0
    for chain, endpoints in results:
        good = [r for r in endpoints if r["ok"]]
        bad = [r for r in endpoints if not r["ok"] and not r.get("skipped")]
        skipped = [r for r in endpoints if r.get("skipped")]
        height_consensus = app.summarize_rpc_endpoint_heights(endpoints)
        status = classify_probe_status(endpoints, height_consensus)
        passed += bool(good)
        failed += not bool(good)
        details = "; ".join(
            f"height {r['height']} ({r['latency_ms']} ms)" if r["ok"] else
            f"{('SKIPPED' if r.get('skipped') else r['error'])} ({r['latency_ms']} ms)" for r in endpoints
        ) or "No RPC endpoint configured"
        details += f"; height agreement {height_consensus['status']} ({height_consensus['agreeing']}/{height_consensus['responding']}, spread {height_consensus['height_spread']})"
        timestamp_details = [
            f"{urlparse(item.get('endpoint', '')).hostname or 'RPC'} tip age {int(item['tip_age_seconds'])}s"
            for item in endpoints
            if item.get("ok") and isinstance(item.get("tip_age_seconds"), (int, float))
        ]
        if timestamp_details:
            details += "; block timestamp " + ", ".join(timestamp_details)
        lines.append(f"| {chain['name']} | {chain['ticker']} | {status} | {details.replace('|', '/')} |")
        height_consensus = app.summarize_rpc_endpoint_heights(endpoints)
        provider_audit = app.rpc_provider_audit(chain, responding=len(good))
        provider_metadata = endpoint_provider_metadata(chain)
        for endpoint_result, metadata in zip(endpoints, provider_metadata):
            endpoint_result["provider_identity"] = metadata
        report["networks"].append({
            "chain_id": chain["chain_id"], "name": chain["name"],
            "ticker": chain["ticker"], "rpc_type": chain["rpc_type"],
            "status": status, "height_consensus": height_consensus,
            "provider_audit": provider_audit,
            "endpoints": endpoints,
        })

    endpoint_results = [endpoint for _, endpoint_list in results for endpoint in endpoint_list]
    configured_provider_rows = [
        row for chain in chains for row in endpoint_provider_metadata(chain)
    ]
    report["provider_identity_summary"] = {
        "configured_endpoint_count": len(configured_provider_rows),
        "configured_label_unverified": sum(
            row["identity_status"] == "configured_label_unverified" for row in configured_provider_rows
        ),
        "unknown_provider_identity": sum(
            row["identity_status"] == "unknown" for row in configured_provider_rows
        ),
        "gateway_excluded": sum(
            row["identity_status"] == "gateway_excluded" for row in configured_provider_rows
        ),
        "meaning": "Configured labels are inventory metadata only; they are not independently verified operator identities. Gateway endpoints are excluded from independent-operator quorum.",
    }
    report["responding_networks"] = int(passed)
    report["unavailable_networks"] = int(failed)
    report["responding_endpoint_count"] = sum(1 for endpoint in endpoint_results if endpoint.get("ok"))
    report["failed_endpoint_count"] = sum(1 for endpoint in endpoint_results if not endpoint.get("ok") and not endpoint.get("skipped"))
    report["credential_skipped_endpoints"] = sum(1 for endpoint in endpoint_results if endpoint.get("skipped"))
    report["independent_provider_verified_networks"] = sum(
        1 for item in report["networks"] if item["provider_audit"]["independence_verified"]
    )
    report["networks_without_verified_provider_independence"] = sum(
        1 for item in report["networks"] if not item["provider_audit"]["independence_verified"]
    )
    report_path = ROOT / "live_rpc_report.json"
    safe_report = sanitize_report_payload(report)
    report_path.write_text(json.dumps(safe_report, ensure_ascii=False, indent=2), encoding="utf-8")
    lines += ["", f"Probe scope: {probe_scope} · {len(chains)}/{len(all_chains)} configured networks · "
              f"{report['responding_endpoint_count']}/{report['configured_endpoint_count']} responding RPC endpoints.", "",
              f"Summary: {passed}/{len(chains)} networks had at least one responding endpoint; "
              f"{failed} unavailable at test time · "
              f"{report['independent_provider_verified_networks']} networks have verified independent RPC operators.", "",
              f"Bithumb public network-info endpoint: {'PASS' if bithumb_network_info.get('ok') else 'CHECK'} · "
              f"HTTP {bithumb_network_info.get('http_status', 'n/a')} · data type {bithumb_network_info.get('data_type', 'n/a')} · "
              f"records {bithumb_network_info.get('data_count', 'n/a')}", "",
              f"Bithumb network mapping: {len(bithumb_mapped)}/{len(bithumb_mapping)} network identifiers mapped; "
              f"{len(bithumb_single_mapped)} single-chain + {len(bithumb_family_mapped)} network-family mappings; "
              f"{len(bithumb_unmapped)} truly unmapped.", "",
              f"Targeted slow-PoW (eCash/Siacoin/Bitcoin SV) and faster diagnostic progression snapshots: 3 samples; slow-PoW chains rechecked every 5 minutes; measured window {actual_observation_window:.1f} seconds.", "",
              f"Siacoin SiaScan API surface check: {sia_api_surface_consistency.get('status', 'UNAVAILABLE')} · consensus {sia_api_surface_consistency.get('surfaces', {}).get('consensus_tip', {}).get('height', 'n/a')} · explorer {sia_api_surface_consistency.get('surfaces', {}).get('explorer_tip', {}).get('height', 'n/a')} · same provider, not independent quorum.", "",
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
