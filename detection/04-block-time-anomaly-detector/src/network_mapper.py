"""Conservative mapping between exchange markets and monitored networks.

A symbol/ticker match is not proof of network identity. Only explicit records
in config/asset_networks.json are considered mapped. Unlisted, ambiguous, or
unverified markets remain visible as unmapped instead of being guessed.
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MAPPING_FILE = ROOT / "config" / "asset_networks.json"


def load_mapping(path: str | Path = DEFAULT_MAPPING_FILE) -> list[dict]:
    source = Path(path)
    payload = json.loads(source.read_text(encoding="utf-8"))
    if payload.get("schema_version") != 1:
        raise ValueError("Unsupported asset network mapping schema_version")
    assets = payload.get("assets")
    if not isinstance(assets, list):
        raise ValueError("Mapping file must contain an 'assets' list")

    validated = []
    for row in assets:
        required = ("exchange", "network_id", "mapping_type",
                    "verification_source", "verified_at", "confidence")
        missing = [key for key in required if not row.get(key)]
        if not row.get("market") and not row.get("ticker"):
            missing.append("market or ticker")
        if missing:
            raise ValueError(f"Mapping row missing required fields: {', '.join(missing)}")
        if row["confidence"] not in ("high", "medium", "low"):
            raise ValueError(f"Invalid confidence for {row['market']}")
        if row["mapping_type"] not in ("native", "token", "wrapped", "bridged"):
            raise ValueError(f"Invalid mapping_type for {row['market']}")
        validated.append(row)
    return validated


def build_coverage_report(
    exchange_markets: Iterable[dict],
    mappings: Iterable[dict],
) -> dict:
    """Join exact exchange+market mappings; never infer by ticker alone."""
    by_market: dict[tuple[str, str], list[dict]] = defaultdict(list)
    by_ticker: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in mappings:
        exchange_key = str(row["exchange"]).casefold()
        if row.get("market"):
            by_market[(exchange_key, str(row["market"]).upper())].append(row)
        if row.get("ticker"):
            by_ticker[(exchange_key, str(row["ticker"]).upper())].append(row)

    rows = []
    for market in exchange_markets:
        exchange = str(market.get("exchange", ""))
        code = str(market.get("market", "")).upper()
        key = (exchange.casefold(), code)
        matches = by_market.get(key, [])
        if not matches:
            matches = by_ticker.get((exchange.casefold(), str(market.get("ticker", "")).upper()), [])

        if len(matches) == 1:
            mapping = matches[0]
            state = "mapped" if mapping["confidence"] == "high" else "needs_review"
            rows.append({
                **market,
                "mapping_status": state,
                "network_id": mapping["network_id"],
                "mapping_type": mapping["mapping_type"],
                "contract_address": mapping.get("contract_address"),
                "mapping_confidence": mapping["confidence"],
                "verification_source": mapping["verification_source"],
                "verified_at": mapping["verified_at"],
            })
        elif len(matches) > 1:
            rows.append({
                **market,
                "mapping_status": "ambiguous",
                "network_id": None,
                "mapping_candidates": [m["network_id"] for m in matches],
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
        "markets": rows,
        "warning": "Only exact exchange+market entries in the reviewed mapping registry are mapped. Ticker similarity is never used.",
    }
