from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import httpx

BASE = Path(__file__).resolve().parent
CHAINS_FILE = BASE / "chains.json"
REPORT_FILE = BASE / "exchange_coverage_report.json"
MARKET_ENDPOINTS = {
    "Upbit": "https://api.upbit.com/v1/market/all",
    "Bithumb": "https://api.bithumb.com/v1/market/all",
}


def extract_asset_tickers(markets):
    """Return base-asset tickers from public market-pair data."""
    tickers = set()
    for item in markets:
        market = str(item.get("market", "")).strip().upper()
        if "-" in market:
            ticker = market.split("-", 1)[1]
        else:
            ticker = market
        if ticker:
            tickers.add(ticker)
    return sorted(tickers)


def build_coverage_report(exchange_markets, chains):
    """List ticker-based candidates only; never resolve a network from a ticker."""
    candidates = defaultdict(set)
    for chain in chains:
        chain_id = chain.get("chain_id")
        for ticker in chain.get("tickers_affected") or [chain.get("ticker")]:
            if ticker and chain_id:
                candidates[str(ticker).upper()].add(chain_id)

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "important_limitation": (
            "Ticker matches are candidate references only, not verified network mappings. "
            "No ticker is automatically assigned to a chain. Exchange network identifiers "
            "must be confirmed from authoritative network-specific information."
        ),
        "exchanges": {},
    }
    for exchange, markets in exchange_markets.items():
        assets = extract_asset_tickers(markets)
        rows = []
        for ticker in assets:
            ids = sorted(candidates.get(ticker, set()))
            status = "unmapped" if not ids else "candidate" if len(ids) == 1 else "ambiguous"
            rows.append({
                "ticker": ticker,
                "status": status,
                "candidate_chain_ids": ids,
            })
        counts = {key: sum(row["status"] == key for row in rows)
                  for key in ("candidate", "ambiguous", "unmapped")}
        report["exchanges"][exchange] = {
            "market_pair_count": len(markets),
            "unique_asset_count": len(assets),
            "counts": counts,
            "assets": rows,
        }
    return report


def main():
    chains = json.loads(CHAINS_FILE.read_text(encoding="utf-8"))["chains"]
    fetched = {}
    errors = {}
    with httpx.Client(timeout=20, headers={"User-Agent": "ChainPulse-Coverage-Audit/1.0"}) as client:
        for exchange, url in MARKET_ENDPOINTS.items():
            try:
                response = client.get(url)
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, list):
                    raise ValueError("Unexpected market-list response format")
                fetched[exchange] = payload
            except Exception as exc:
                errors[exchange] = str(exc)[:300]

    report = build_coverage_report(fetched, chains)
    report["fetch_errors"] = errors
    REPORT_FILE.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "report": str(REPORT_FILE),
        "fetch_errors": errors,
        "exchanges": {
            name: {
                "unique_assets": data["unique_asset_count"],
                "counts": data["counts"],
            }
            for name, data in report["exchanges"].items()
        },
    }, ensure_ascii=False, indent=2))
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
