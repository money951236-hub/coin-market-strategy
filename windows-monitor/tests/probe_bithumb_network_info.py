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


def main() -> int:
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "purpose": (
            "Read-only verification of public network identifiers and current "
            "asset-to-network mapping. Deposit/withdrawal flags are ignored; "
            "this report is not evidence of blockchain block production."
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
            headers={"Accept": "application/json", "User-Agent": "ChainPulse-Bithumb-ReadOnly-Probe/1.0"},
        ) as client:
            network_response = client.get(NETWORK_INFO_URL)
            report["network_info_http_status"] = network_response.status_code
            network_response.raise_for_status()
            network_payload = network_response.json()
            network_data = network_payload.get("data") if isinstance(network_payload, dict) else network_payload
            identifiers = []
            if isinstance(network_data, list):
                for item in network_data:
                    if isinstance(item, dict):
                        net_type = item.get("net_type")
                        net_name = item.get("net_name")
                        if isinstance(net_type, str) and isinstance(net_name, str):
                            identifiers.append({
                                "net_type": net_type[:80],
                                "net_name": net_name[:180],
                            })
            report["network_identifiers"] = identifiers
            report["network_identifier_count"] = len(identifiers)

            market_response = client.get(
                MARKET_LIST_URL,
                params={"isDetails": "false"},
            )
            report["market_list_http_status"] = market_response.status_code
            market_response.raise_for_status()
            markets = market_response.json()
            if not isinstance(markets, list):
                raise ValueError("Bithumb current market response is not a list")
            tickers = {
                str(item.get("market", "")).split("-", 1)[-1].upper()
                for item in markets
                if isinstance(item, dict) and item.get("market")
            }
            tickers = app.validate_market_ticker_snapshot("빗썸", None, tickers)
            report["current_market_asset_count"] = len(tickers)

            mapping_response = client.get(ASSET_NETWORK_URL)
            report["asset_network_http_status"] = mapping_response.status_code
            mapping_response.raise_for_status()
            mapping_payload = mapping_response.json()
            chains = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))["chains"]
            summary = app.apply_bithumb_asset_networks(
                mapping_payload, chains, tickers
            )
            report["asset_network_mapping"] = {
                **summary,
                "meaning": (
                    "Only exact exchange net_type aliases and explicit network-family "
                    "aliases are mapped. Unmapped pairs remain excluded from monitoring."
                ),
                "deposit_withdrawal_flags_used": False,
                "block_production_health_inferred": False,
            }
            report["usable_asset_network_mapping"] = (
                summary["market_coverage_ratio"] >= 0.95
                and summary["mapped_pair_count"] > 0
            )
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        report["usable_asset_network_mapping"] = False

    output = ROOT / "bithumb_network_info_probe.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
