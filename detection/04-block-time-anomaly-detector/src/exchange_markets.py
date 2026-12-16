"""Discover exchange-listed trading assets through unauthenticated public APIs.

Important: exchange symbols are not network identifiers. This module only
reports which listed tickers have a matching entry in the current chain
registry. It deliberately does not guess a network for unknown or
multi-network assets.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Iterable

import httpx

UPBIT_MARKETS_URL = "https://api.upbit.com/v1/market/all?isDetails=true"
BITHUMB_MARKETS_URL = "https://api.bithumb.com/v1/market/all?isDetails=true"
DEFAULT_OUTPUT = Path(__file__).resolve().parent.parent / "data" / "exchange_markets.json"


@dataclass(frozen=True)
class ExchangeAsset:
    exchange: str
    market: str
    ticker: str
    korean_name: str
    english_name: str
    registry_match: bool


def _get_json(client: httpx.Client, url: str) -> list[dict]:
    response = client.get(url, headers={"accept": "application/json"})
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list):
        raise ValueError(f"Unexpected market-list response from {url}")
    return payload


def discover_exchange_assets(
    chains: Iterable[dict],
    client: httpx.Client | None = None,
) -> list[ExchangeAsset]:
    """Fetch all KRW and other listed markets from both exchanges.

    The registry match is intentionally ticker-level only. It is a coverage
    hint, not proof that an exchange asset uses that network.
    """
    owned = client is None
    session = client or httpx.Client(timeout=15.0)
    known_tickers = {
        str(ticker).upper()
        for chain in chains
        for ticker in chain.get("tickers_affected", [chain.get("ticker", "")])
        if ticker
    }
    results: list[ExchangeAsset] = []
    try:
        for exchange, url in (("Upbit", UPBIT_MARKETS_URL), ("Bithumb", BITHUMB_MARKETS_URL)):
            for item in _get_json(session, url):
                market = str(item.get("market", ""))
                if "-" not in market:
                    continue
                ticker = market.rsplit("-", 1)[-1].upper()
                results.append(ExchangeAsset(
                    exchange=exchange,
                    market=market,
                    ticker=ticker,
                    korean_name=str(item.get("korean_name", "")),
                    english_name=str(item.get("english_name", "")),
                    registry_match=ticker in known_tickers,
                ))
    finally:
        if owned:
            session.close()
    return results


def save_exchange_assets(assets: Iterable[ExchangeAsset], path: Path | str = DEFAULT_OUTPUT) -> Path:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    rows = [asdict(asset) for asset in assets]
    document = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "source": "Upbit/Bithumb public market-list APIs",
        "total_markets": len(rows),
        "matched_ticker_markets": sum(1 for row in rows if row["registry_match"]),
        "unmapped_markets": sum(1 for row in rows if not row["registry_match"]),
        "warning": (
            "Ticker matching is not chain verification. Multi-network assets and "
            "wrapped tokens require explicit network/contract mapping."
        ),
        "markets": rows,
    }
    temp = destination.with_suffix(destination.suffix + ".tmp")
    temp.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(destination)
    return destination
