"""Conservative mapping between exchange markets and monitored networks.

A symbol/ticker match is not proof of network identity. Only explicit records
for the exact exchange+market pair are eligible. A network must also exist in
the active chain registry before it is counted as monitored.
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MAPPING_FILE = ROOT / "config" / "asset_networks.json"
MAPPING_TYPES = {"native", "token", "wrapped", "bridged"}
CONFIDENCE_LEVELS = {"high", "medium", "low"}
TOKEN_MAPPING_TYPES = {"token", "wrapped", "bridged"}


def load_mapping(path: str | Path = DEFAULT_MAPPING_FILE) -> list[dict]:
    """Load and validate reviewed exchange-market to network records.

    Token, wrapped, and bridged assets must include a contract address. This
    prevents a ticker-only token record from silently becoming a valid mapping.
    """
    source = Path(path)
    payload = json.loads(source.read_text(encoding="utf-8"))
    if payload.get("schema_version") != 1:
        raise ValueError("Unsupported asset network mapping schema_version")
    assets = payload.get("assets")
    if not isinstance(assets, list):
        raise ValueError("Mapping file must contain an 'assets' list")

    validated = []
    for index, row in enumerate(assets):
        if not isinstance(row, dict):
            raise ValueError(f"Mapping row {index + 1} must be an object")
        required = ("exchange", "network_id", "mapping_type",
                    "verification_source", "verified_at", "confidence")
        missing = [key for key in required if not row.get(key)]
        if not row.get("market"):
            missing.append("market")
        if missing:
            raise ValueError(f"Mapping row missing required fields: {', '.join(missing)}")
        if row["confidence"] not in CONFIDENCE_LEVELS:
            raise ValueError(f"Invalid confidence for {row['market']}")
        if row["mapping_type"] not in MAPPING_TYPES:
            raise ValueError(f"Invalid mapping_type for {row['market']}")
        if row["mapping_type"] in TOKEN_MAPPING_TYPES and not row.get("contract_address"):
            raise ValueError(
                f"Token mapping {row['market']} requires a verified contract_address"
            )
        validated.append(row)
    return validated


def build_coverage_report(
    exchange_markets: Iterable[dict],
    mappings: Iterable[dict],
    known_network_ids: Iterable[str] | None = None,
) -> dict:
    """Join exact exchange+market records; never infer a chain from a ticker."""
    by_market: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in mappings:
        # Ignore ticker-only legacy rows: they cannot prove which chain a
        # particular exchange market uses.
        if not row.get("market"):
            continue
        key = (str(row["exchange"]).casefold(), str(row["market"]).upper())
        by_market[key].append(row)

    known = set(known_network_ids) if known_network_ids is not None else None
    rows = []
    for market in exchange_markets:
        exchange = str(market.get("exchange", ""))
        code = str(market.get("market", "")).upper()
        matches = by_market.get((exchange.casefold(), code), [])

        if len(matches) == 1:
            mapping = matches[0]
            network_id = mapping["network_id"]
            if known is not None and network_id not in known:
                state = "network_not_monitored"
            else:
                state = "mapped" if mapping["confidence"] == "high" else "needs_review"
            rows.append({
                **market,
                "mapping_status": state,
                "network_id": network_id if state != "network_not_monitored" else None,
                "mapping_type": mapping["mapping_type"],
                "contract_address": mapping.get("contract_address"),
                "mapping_confidence": mapping["confidence"],
                "verification_source": mapping["verification_source"],
                "verified_at": mapping["verified_at"],
                "configured_network_id": network_id,
            })
        elif len(matches) > 1:
            rows.append({
                **market,
                "mapping_status": "ambiguous",
                "network_id": None,
                "mapping_candidates": sorted({m["network_id"] for m in matches}),
            })
        else:
            rows.append({
                **market,
                "mapping_status": "unmapped",
                "network_id": None,
                "mapping_candidates": [],
            })

    counts = defaultdict(int)
    for row in rows:
        counts[row["mapping_status"]] += 1
    return {
        "total_markets": len(rows),
        "mapped": counts["mapped"],
        "needs_review": counts["needs_review"],
        "ambiguous": counts["ambiguous"],
        "unmapped": counts["unmapped"],
        "network_not_monitored": counts["network_not_monitored"],
        "markets": rows,
        "warning": (
            "Only exact exchange+market entries are considered. A ticker match "
            "does not establish chain identity; token mappings require a contract "
            "address; unconfigured networks are not monitored."
        ),
    }
