from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app

NETWORK_INFO_URL = "https://api.bithumb.com/public/network-info"
MARKET_LIST_URL = "https://api.bithumb.com/v1/market/all"
ASSET_NETWORK_URL = "https://api.bithumb.com/public/assetsstatus/multichain/ALL"


def request_json(client, url, params=None):
    """Return one endpoint's result without preventing independent probes."""
    try:
        response = client.get(url, params=params) if params is not None else client.get(url)
        response.raise_for_status()
        return {
            "http_status": response.status_code,
            "payload": response.json(),
            "error": None,
        }
    except Exception as exc:
        return {
            "http_status": getattr(locals().get("response"), "status_code", None),
            "payload": None,
            "error": f"{type(exc).__name__}: {str(exc)[:240]}",
        }


def parse_network_identifiers(payload):
    data = payload.get("data") if isinstance(payload, dict) else payload
    identifiers = []
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                net_type, net_name = item.get("net_type"), item.get("net_name")
                if isinstance(net_type, str) and isinstance(net_name, str):
                    identifiers.append({"net_type": net_type[:80], "net_name": net_name[:180]})
    return identifiers


def main() -> int:
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "purpose": (
            "Read-only verification of public network identifiers and current asset-to-network "
            "mapping. Each public endpoint is tested independently. Deposit/withdrawal flags "
            "are ignored; this report is not evidence of blockchain block production."
        ),
        "endpoints": {
            "network_identifiers": NETWORK_INFO_URL,
            "current_markets": MARKET_LIST_URL,
            "asset_network_mapping": ASSET_NETWORK_URL,
        },
    }

    timeout = httpx.Timeout(12.0, connect=5.0)
    try:
        with httpx.Client(
            timeout=timeout,
            headers={"Accept": "application/json", "User-Agent": "ChainPulse-Bithumb-ReadOnly-Probe/1.1"},
        ) as client:
            network = request_json(client, NETWORK_INFO_URL)
            report["network_info_http_status"] = network["http_status"]
            if network["error"]:
                report["network_info_error"] = network["error"]
                report["network_identifiers"] = []
                report["network_identifier_count"] = 0
            else:
                identifiers = parse_network_identifiers(network["payload"])
                report["network_identifiers"] = identifiers
                report["network_identifier_count"] = len(identifiers)

            markets_result = request_json(client, MARKET_LIST_URL, {"isDetails": "false"})
            report["market_list_http_status"] = markets_result["http_status"]
            if markets_result["error"]:
                report["market_list_error"] = markets_result["error"]
                markets = None
            else:
                markets = markets_result["payload"]

            mapping_result = request_json(client, ASSET_NETWORK_URL)
            report["asset_network_http_status"] = mapping_result["http_status"]
            if mapping_result["error"]:
                report["asset_network_error"] = mapping_result["error"]

            if not isinstance(markets, list):
                if markets is not None:
                    report["market_list_error"] = "Bithumb current market response is not a list"
                report["usable_asset_network_mapping"] = False
            elif mapping_result["error"]:
                report["usable_asset_network_mapping"] = False
            else:
                tickers = {
                    str(item.get("market", "")).split("-", 1)[-1].upper()
                    for item in markets
                    if isinstance(item, dict) and item.get("market")
                }
                tickers = app.validate_market_ticker_snapshot("빗썸", None, tickers)
                report["current_market_asset_count"] = len(tickers)
                chains = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))["chains"]
                summary = app.apply_bithumb_asset_networks(mapping_result["payload"], chains, tickers)
                report["asset_network_mapping"] = {
                    **summary,
                    "meaning": (
                        "Only exact exchange net_type aliases and explicit network-family aliases "
                        "are mapped. Unmapped pairs remain excluded from monitoring."
                    ),
                    "deposit_withdrawal_flags_used": False,
                    "block_production_health_inferred": False,
                }
                report["usable_asset_network_mapping"] = (
                    summary["market_coverage_ratio"] >= 0.95 and summary["mapped_pair_count"] > 0
                )
                # Preserve a small, focused sample for tickers whose exchange
                # network can differ from the other exchange (IOST is one such
                # case). The aggregate coverage counts alone cannot validate
                # which chain a ticker was attached to.
                raw_data = mapping_result["payload"].get("data")
                raw_rows = []
                if isinstance(raw_data, list):
                    raw_rows = [row for row in raw_data if isinstance(row, dict)]
                elif isinstance(raw_data, dict):
                    for currency, value in raw_data.items():
                        if isinstance(value, list):
                            raw_rows.extend(
                                {**row, "currency": row.get("currency") or currency}
                                for row in value if isinstance(row, dict)
                            )
                        elif isinstance(value, dict):
                            if value.get("net_type"):
                                raw_rows.append({**value, "currency": value.get("currency") or currency})
                            else:
                                raw_rows.extend(
                                    {**row, "currency": row.get("currency") or currency}
                                    for row in value.values() if isinstance(row, dict)
                                )
                iost_rows = []
                for row in raw_rows:
                    if str(row.get("currency") or "").strip().upper() != "IOST":
                        continue
                    net_type = str(row.get("net_type") or "").strip()
                    targets = app.resolve_exchange_networks({"net_type": net_type}, chains) if net_type else []
                    iost_rows.append({
                        "currency": "IOST",
                        "net_type": net_type,
                        "resolved_chain_ids": [chain["chain_id"] for chain in targets],
                        "resolved_chain_names": [chain.get("name") for chain in targets],
                    })
                report["ticker_network_checks"] = {
                    "IOST": iost_rows,
                    "iost_rows_found": len(iost_rows),
                    "iost_all_resolved_to_bnb_smart_chain": bool(iost_rows) and all(
                        row["resolved_chain_ids"] == ["bnb_smart_chain"] for row in iost_rows
                    ),
                }
    except Exception as exc:
        report["probe_error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        report.setdefault("usable_asset_network_mapping", False)

    output = ROOT / "bithumb_network_info_probe.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
