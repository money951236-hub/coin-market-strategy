from __future__ import annotations

import json
import os
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import httpx

BASE = Path(__file__).resolve().parent
CHAINS_FILE = BASE / "chains.json"
REPORT_FILE = BASE / "exchange_coverage_report.json"
COINGECKO_ENDPOINT = "https://api.coingecko.com/api/v3/coins/list"
PLATFORM_TO_CHAIN_ID = {
    "ethereum": "ethereum", "polygon-pos": "polygon", "arbitrum-one": "arbitrum",
    "optimistic-ethereum": "optimism", "base": "base", "avalanche": "avalanche",
    "binance-smart-chain": "bnb_smart_chain", "solana": "solana", "tron": "tron",
    "cardano": "cardano", "polkadot": "polkadot", "cosmos": "cosmoshub",
    "near-protocol": "near", "celo": "celo", "cronos": "cronos_pos",
    "linea": "linea", "scroll": "scroll", "zksync": "zksync_era",
    "aptos": "aptos", "sui": "sui", "tezos": "tezos", "algorand": "algorand",
    "hedera-hashgraph": "hedera", "stellar": "stellar", "ripple": "xrpl",
    "bitcoin": "bitcoin", "dogecoin": "dogecoin", "bitcoin-cash": "bitcoincash",
    "vechain": "vechain", "waves": "waves", "qtum": "qtum", "neo": "neo",
    "multiversx": "multiversx", "filecoin": "filecoin", "arweave": "arweave",
    "stacks": "stacks", "the-open-network": "ton_mainnet", "iota": "iota_mainnet",
    "starknet": "starknet", "internet-computer": "icp_nns_subnet",
    "terra": "terra_phoenix", "osmosis": "osmosis", "injective": "injective",
    "sei": "sei", "kava": "kava", "celestia": "celestia", "axelar": "axelar",
    "akash": "akash", "xpla": "xpla", "dydx": "dydx", "bittensor": "bittensor",
}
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


def normalize_name(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def build_metadata_candidates(exchange_markets, coingecko_coins):
    """Match exchange assets to public asset metadata by symbol and exact normalized name."""
    result = {}
    for exchange, markets in exchange_markets.items():
        rows = []
        unique = {}
        for item in markets:
            market = str(item.get("market", "")).strip().upper()
            ticker = market.split("-", 1)[-1] if market else ""
            name = item.get("english_name") or item.get("korean_name") or ""
            if ticker:
                unique[ticker] = name
        for ticker, name in sorted(unique.items()):
            exact = [
                coin for coin in coingecko_coins
                if str(coin.get("symbol", "")).upper() == ticker
                and normalize_name(coin.get("name")) == normalize_name(name)
            ]
            platform_ids = sorted({
                PLATFORM_TO_CHAIN_ID[platform]
                for coin in exact
                for platform in (coin.get("platforms") or {})
                if platform in PLATFORM_TO_CHAIN_ID
            })
            rows.append({
                "ticker": ticker,
                "exchange_asset_name": name,
                "metadata_match_count": len(exact),
                "metadata_coin_ids": sorted(coin.get("id", "") for coin in exact),
                "platform_chain_candidates": platform_ids,
                "status": "metadata_candidate" if platform_ids else "no_exact_metadata_platform_match",
            })
        result[exchange] = rows
    return result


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
    coingecko_coins = []
    metadata_error = None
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
        try:
            headers = {}
            api_key = os.getenv("COINGECKO_DEMO_API_KEY")
            if api_key:
                headers["x-cg-demo-api-key"] = api_key
            response = client.get(COINGECKO_ENDPOINT, params={"include_platform": "true"}, headers=headers)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, list):
                raise ValueError("Unexpected CoinGecko coin-list response format")
            coingecko_coins = payload
        except Exception as exc:
            metadata_error = str(exc)[:300]

    report = build_coverage_report(fetched, chains)
    report["metadata_source"] = "CoinGecko /coins/list?include_platform=true"
    report["metadata_fetch_error"] = metadata_error
    report["metadata_candidates"] = build_metadata_candidates(fetched, coingecko_coins)
    report["fetch_errors"] = errors
    REPORT_FILE.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "report": str(REPORT_FILE),
        "fetch_errors": errors,
        "metadata_fetch_error": metadata_error,
        "metadata_candidate_counts": {name: sum(row["status"] == "metadata_candidate" for row in rows) for name, rows in report["metadata_candidates"].items()},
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
