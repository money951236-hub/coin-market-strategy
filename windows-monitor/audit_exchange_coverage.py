from __future__ import annotations

import csv
import json
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

import httpx

BASE = Path(__file__).resolve().parent
CHAINS_FILE = BASE / "chains.json"
REPORT_FILE = BASE / "exchange_coverage_report.json"
COINPAPRIKA_BASE = "https://api.coinpaprika.com/v1"
MARKET_ENDPOINTS = {
    "Upbit": "https://api.upbit.com/v1/market/all",
    "Bithumb": "https://api.bithumb.com/v1/market/all",
}
# Exact CoinPaprika contract-platform IDs only. Unknown platforms are never guessed.
PLATFORM_ID_TO_CHAIN_ID = {
    # Only platform IDs verified in CoinPaprika's live /contracts list.
    "eth-ethereum": "ethereum",
    "etc-ethereum-classic": "ethereum_classic",
    "matic-polygon": "polygon",
    "arb-arbitrum": "arbitrum",
    "op-optimism": "optimism",
    "base-base": "base",
    "avax-avalanche": "avalanche",
    "sol-solana": "solana",
    "trx-tron": "tron",
    "near-near-protocol": "near",
    "ada-cardano": "cardano",
    "atom-cosmos": "cosmoshub",
    "osmo-osmosis": "osmosis",
    "inj-injective-protocol": "injective",
    "sei-sei": "sei",
    "kava-kava": "kava",
    "sui-sui": "sui",
    "apt-aptos": "aptos",
    "toncoin-the-open-network": "ton_mainnet",
    "xtz-tezos": "tezos",
    "algo-algorand": "algorand",
    "hbar-hedera-hashgraph": "hedera",
    "xlm-stellar": "stellar",
    "xrp-xrp": "xrpl",
    "btc-bitcoin": "bitcoin",
    "doge-dogecoin": "dogecoin",
    "bch-bitcoin-cash": "bitcoincash",
    "xec-ecash": "ecash",
    "vet-vechain": "vechain",
    "waves-waves": "waves",
    "qtum-qtum": "qtum",
    "neo-neo": "neo",
    "egld-elrond": "multiversx",
    "fil-filecoin": "filecoin",
    "stx-stacks": "stacks",
    "strk-starknet": "starknet",
    "icp-internet-computer": "icp_nns_subnet",
    "luna-terra-v2": "terra_phoenix",
    "tao-bittensor": "bittensor",
    "xpr-proton": "xpr",
    "wax-wax": "wax",
    "theta-theta-token": "theta",
    "ont-ontology": "ontology",
    "ardr-ardor": "ardor",
    "flr-flare-network": "flare",
    "sgb-songbird": "songbird",
    "klay-klaytn": "kaia",
    "core-core-dao": "core_dao",
    "chz-chiliz": "chiliz",
    "astr-astar": "astar",
    "kusama-kusama": "kusama",
    "polyx-polymesh": "polymesh",
    "ron-ronin-token": "ronin",
    "bera-berachain": "berachain",
    "s-sonic": "sonic",
    "scr-scroll": "scroll",
    "zksync-zksync": "zksync_era",
    "taiko-taiko": "taiko",
}
USER_AGENT = "ChainPulse-Coverage-Audit/1.0"

# CoinGecko platform IDs are explicit network identifiers, not exchange wallet data.
COINGECKO_PLATFORM_ID_TO_CHAIN_ID = {
    "ethereum":"ethereum", "polygon-pos":"polygon", "arbitrum-one":"arbitrum",
    "optimistic-ethereum":"optimism", "base":"base", "avalanche":"avalanche",
    "solana":"solana", "tron":"tron", "near-protocol":"near", "cardano":"cardano",
    "cosmos":"cosmoshub", "osmosis":"osmosis", "injective":"injective",
    "sei-network":"sei", "kava":"kava", "sui":"sui", "aptos":"aptos",
    "the-open-network":"ton_mainnet", "tezos":"tezos", "algorand":"algorand",
    "hedera-hashgraph":"hedera", "stellar":"stellar", "ripple":"xrpl",
    "bitcoin":"bitcoin", "dogecoin":"dogecoin", "bitcoincash":"bitcoincash",
    "ecash":"ecash", "vechain":"vechain", "waves":"waves", "qtum":"qtum",
    "neo":"neo", "multiversx":"multiversx", "filecoin":"filecoin",
    "stacks":"stacks", "starknet":"starknet", "internet-computer":"icp_nns_subnet",
    "terra-2":"terra_phoenix", "bittensor":"bittensor", "proton":"xpr",
    "wax":"wax", "theta":"theta", "ontology":"ontology",
    "ardor":"ardor", "flare-networks":"flare", "songbird":"songbird",
    "klay-token":"kaia", "core":"core_dao", "chiliz":"chiliz", "astar":"astar",
    "kusama":"kusama", "polymesh":"polymesh", "ronin":"ronin",
    "berachain":"berachain", "sonic":"sonic", "scroll":"scroll",
    "zksync":"zksync_era", "taiko":"taiko"
}


def build_coingecko_metadata_candidates(exchange_markets, coingecko_coins, allowed_chain_ids):
    """Build exact name+symbol candidates; conflicting exchange names remain unresolved."""
    result = {}
    for exchange, markets in exchange_markets.items():
        names_by_ticker = defaultdict(dict)
        for item in markets:
            market = str(item.get("market", "")).strip().upper()
            ticker = market.split("-", 1)[-1] if market else ""
            name = str(item.get("english_name") or "").strip()
            if ticker and name:
                names_by_ticker[ticker][normalize_name(name)] = name
        rows = []
        for ticker, named in sorted(names_by_ticker.items()):
            names = sorted(named.values())
            if len(names) != 1:
                rows.append({
                    "ticker": ticker,
                    "exchange_asset_name": "",
                    "exchange_asset_names": names,
                    "coingecko_coin_ids": [],
                    "coingecko_platform_chain_candidates": [],
                    "status": "exchange_asset_name_conflict_unresolved",
                })
                continue
            name = names[0]
            matches = [
                coin for coin in coingecko_coins
                if str(coin.get("symbol", "")).upper() == ticker
                and normalize_name(coin.get("name")) == normalize_name(name)
            ]
            ids = sorted(str(coin.get("id")) for coin in matches if coin.get("id"))
            platforms = set()
            for coin in matches:
                for platform_id, address in (coin.get("platforms") or {}).items():
                    chain_id = COINGECKO_PLATFORM_ID_TO_CHAIN_ID.get(platform_id)
                    if chain_id in allowed_chain_ids and address:
                        platforms.add(chain_id)
            rows.append({
                "ticker": ticker,
                "exchange_asset_name": name,
                "coingecko_coin_ids": ids,
                "coingecko_platform_chain_candidates": sorted(platforms),
                "status": "metadata_candidate" if platforms else "no_exact_contract_platform_match",
            })
        result[exchange] = rows
    return result



def build_coingecko_manual_review_queue(coingecko_candidates):
    """Separate single-platform and multi-platform metadata candidates for human review."""
    queue = {}
    for exchange, rows in coingecko_candidates.items():
        single, multiple = [], []
        for row in rows:
            chains = row.get("coingecko_platform_chain_candidates", [])
            if not chains:
                continue
            item = {
                "ticker": row["ticker"],
                "exchange_asset_name": row.get("exchange_asset_name", ""),
                "coingecko_coin_ids": row.get("coingecko_coin_ids", []),
                "candidate_chain_ids": chains,
                "review_status": "unverified_manual_review_required",
                "warning": "CoinGecko contract platform does not prove the exchange-supported deposit network.",
            }
            (single if len(chains) == 1 else multiple).append(item)
        queue[exchange] = {
            "single_platform_candidates": single,
            "multi_platform_candidates": multiple,
            "single_platform_count": len(single),
            "multi_platform_count": len(multiple),
            "verified_exchange_mappings": 0,
        }
    return queue


def build_manual_review_csv_rows(coingecko_candidates):
    """Flatten metadata candidates into an Excel-friendly, explicitly unverified review sheet."""
    rows = []
    for exchange, candidates in coingecko_candidates.items():
        for item in candidates:
            chains = item.get("coingecko_platform_chain_candidates", [])
            if not chains:
                continue
            rows.append({
                "exchange": exchange,
                "ticker": item.get("ticker", ""),
                "asset_name": item.get("exchange_asset_name", ""),
                "candidate_chain_ids": "; ".join(chains),
                "candidate_count": len(chains),
                "candidate_type": "single_platform" if len(chains) == 1 else "multi_platform",
                "coingecko_coin_ids": "; ".join(item.get("coingecko_coin_ids", [])),
                "review_status": "unverified_manual_review_required",
                "confirmed_chain_id": "",
                "review_notes": "",
                "warning": "Metadata candidate only; not proof of exchange-supported network.",
            })
    return rows

def extract_asset_tickers(markets):
    """Return unique base-asset tickers from public exchange market-pair data."""
    tickers = set()
    for item in markets:
        market = str(item.get("market", "")).strip().upper()
        ticker = market.split("-", 1)[-1] if market else ""
        if ticker:
            tickers.add(ticker)
    return sorted(tickers)


def build_exchange_asset_name_conflicts(exchange_markets):
    """Flag a ticker reused for distinct exchange asset names; never silently overwrite it."""
    result = {}
    for exchange, markets in exchange_markets.items():
        names_by_ticker = defaultdict(dict)
        for item in markets:
            market = str(item.get("market", "")).strip().upper()
            ticker = market.split("-", 1)[-1] if market else ""
            name = str(item.get("english_name") or "").strip()
            if ticker and name:
                names_by_ticker[ticker][normalize_name(name)] = name
        result[exchange] = {
            ticker: sorted(names.values())
            for ticker, names in names_by_ticker.items()
            if len(names) > 1
        }
    return result


def normalize_name(value):
    return "".join(ch.lower() for ch in str(value or "") if ch.isalnum())


def build_metadata_candidates(exchange_markets, coinpaprika_coins, contracts_by_coin):
    """Match exact asset name+symbol; conflicting exchange names remain unresolved."""
    result = {}
    # Index once: scanning the full CoinPaprika catalog for every exchange ticker
    # made this audit quadratic and could stall before the RPC diagnostics began.
    coins_by_symbol_and_name = defaultdict(list)
    for coin in coinpaprika_coins:
        symbol = str(coin.get("symbol", "")).strip().upper()
        normalized_coin_name = normalize_name(coin.get("name"))
        if symbol and normalized_coin_name:
            coins_by_symbol_and_name[(symbol, normalized_coin_name)].append(coin)
    for exchange, markets in exchange_markets.items():
        names_by_ticker = defaultdict(dict)
        for item in markets:
            market = str(item.get("market", "")).strip().upper()
            ticker = market.split("-", 1)[-1] if market else ""
            name = str(item.get("english_name") or "").strip()
            if ticker and name:
                names_by_ticker[ticker][normalize_name(name)] = name
        rows = []
        for ticker, named in sorted(names_by_ticker.items()):
            names = sorted(named.values())
            if len(names) != 1:
                rows.append({
                    "ticker": ticker,
                    "exchange_asset_name": "",
                    "exchange_asset_names": names,
                    "metadata_coin_ids": [],
                    "platform_chain_candidates": [],
                    "status": "exchange_asset_name_conflict_unresolved",
                })
                continue
            name = names[0]
            exact = coins_by_symbol_and_name.get((ticker, normalize_name(name)), [])
            coin_ids = sorted(coin.get("id", "") for coin in exact if coin.get("id"))
            platform_ids = sorted({
                chain_id
                for coin_id in coin_ids
                for chain_id in contracts_by_coin.get(coin_id, set())
            })
            rows.append({
                "ticker": ticker,
                "exchange_asset_name": name,
                "metadata_coin_ids": coin_ids,
                "platform_chain_candidates": platform_ids,
                "status": "metadata_candidate" if platform_ids else "no_exact_contract_platform_match",
            })
        result[exchange] = rows
    return result


def fetch_contract_catalog(client, allowed_chain_ids):
    """Fetch CoinPaprika platform contracts only for explicitly mapped platforms."""
    platforms_response = client.get(f"{COINPAPRIKA_BASE}/contracts")
    platforms_response.raise_for_status()
    platforms = platforms_response.json()
    if not isinstance(platforms, list):
        raise ValueError("Unexpected CoinPaprika platform-list response")
    selected = sorted(platform_id for platform_id in set(platforms).intersection(PLATFORM_ID_TO_CHAIN_ID)
                      if PLATFORM_ID_TO_CHAIN_ID[platform_id] in allowed_chain_ids)
    contracts_by_coin = defaultdict(set)
    errors = {}
    def fetch_one(platform_id):
        response = client.get(f"{COINPAPRIKA_BASE}/contracts/{platform_id}")
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, list):
            raise ValueError("Unexpected platform-contract response")
        return platform_id, payload
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = {pool.submit(fetch_one, platform_id): platform_id for platform_id in selected}
        for future in as_completed(futures):
            platform_id = futures[future]
            try:
                _, contracts = future.result()
                chain_id = PLATFORM_ID_TO_CHAIN_ID[platform_id]
                for contract in contracts:
                    coin_id = contract.get("id")
                    if coin_id:
                        contracts_by_coin[coin_id].add(chain_id)
            except Exception as exc:
                errors[platform_id] = str(exc)[:200]
    return dict(contracts_by_coin), {
        "platforms_available": len(platforms),
        "platforms_checked": len(selected),
        "platforms_with_errors": errors,
        "contract_coin_ids": len(contracts_by_coin),
    }


def build_coverage_report(exchange_markets, chains, metadata_candidates=None):
    """List exchange assets with separate ticker and metadata candidates; never auto-resolve."""
    metadata_candidates = metadata_candidates or {}
    metadata_by_exchange = {
        exchange: {row["ticker"]: row for row in rows}
        for exchange, rows in metadata_candidates.items()
    }
    name_conflicts = build_exchange_asset_name_conflicts(exchange_markets)
    candidates = defaultdict(set)
    for chain in chains:
        chain_id = chain.get("chain_id")
        for ticker in chain.get("tickers_affected") or [chain.get("ticker")]:
            if ticker and chain_id:
                candidates[str(ticker).upper()].add(chain_id)
    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "important_limitation": (
            "Ticker matches and third-party contract-platform matches are candidates only, "
            "not verified exchange deposit-network mappings. No asset is automatically "
            "assigned to a chain. Exchange network identifiers require authoritative confirmation."
        ),
        "exchange_network_mapping_sources": {
            "Upbit": {
                "status": "public_page_runtime_parser_available",
                "source": "GET /v1/market/all; public page https://www.upbit.com/service_center/wallet_status",
                "reason": (
                    "The public market-list API provides market and asset name, not the supported "
                    "blockchain network. ChainPulse now renders Upbit's public wallet-status webpage "
                    "with the installed Windows Edge browser and parses its visible currency and "
                    "network display-name rows every five minutes. The desktop runtime maps only exact "
                    "curated display-name aliases to configured chains; ambiguous or unsupported labels "
                    "remain unresolved. The page's network_name is a human-readable display label, not "
                    "the API net_type identifier. The authenticated GET /v1/status/wallet endpoint is "
                    "not called and no exchange API credentials are requested. This audit script itself "
                    "does not run the browser parser; see the separate Upbit public-page probe artifact."
                ),
                "authenticated_wallet_status_queried": False,
                "public_wallet_status_page_found": True,
                "public_wallet_status_page_machine_parsed": True,
                "public_wallet_status_page_parsed_by_audit_script": False,
                "public_wallet_status_page_runtime_parser_available": True,
                "public_wallet_status_page_refresh_seconds": 300,
                "network_display_name_used_for_monitor_mapping": True,
                "network_mapping_verified_from_exchange": False,
            },
            "Bithumb": {
                "status": "public_asset_network_mapping_available",
                "source": "GET /public/assetsstatus/multichain/ALL",
                "reason": (
                    "The unauthenticated public endpoint returns currency, net_type, and deposit/withdrawal "
                    "availability for asset/network pairs. ChainPulse uses currency+net_type only to identify "
                    "the exchange-supported network; availability flags are recorded but are not treated as "
                    "block-production health."
                ),
                "authenticated_wallet_status_queried": False,
                "network_mapping_verified_from_exchange": True,
            },
        },
        "exchanges": {},
    }
    for exchange, markets in exchange_markets.items():
        assets = extract_asset_tickers(markets)
        rows = []
        for ticker in assets:
            ids = sorted(candidates.get(ticker, set()))
            status = "unmapped" if not ids else "candidate" if len(ids) == 1 else "ambiguous"
            metadata = metadata_by_exchange.get(exchange, {}).get(ticker, {})
            conflicting_names = name_conflicts.get(exchange, {}).get(ticker, [])
            # Fail closed even if a stale or externally supplied metadata row
            # still contains candidates from before the exchange-name conflict
            # was detected. Conflicting ticker names invalidate all metadata
            # joins for that ticker; never leak a candidate into review queues.
            metadata_ids = [] if conflicting_names else metadata.get("platform_chain_candidates", [])
            metadata_coin_ids = [] if conflicting_names else metadata.get("metadata_coin_ids", [])
            metadata_status = (
                "exchange_asset_name_conflict_unresolved"
                if conflicting_names else metadata.get("status", "not_checked")
            )
            rows.append({
                "ticker": ticker,
                "exchange_asset_names": conflicting_names,
                "exchange_asset_name_conflict": bool(conflicting_names),
                "status": "requires_manual_review_due_to_ticker_name_conflict" if conflicting_names else status,
                "candidate_chain_ids": ids,
                "metadata_candidate_status": metadata_status,
                "metadata_coin_ids": metadata_coin_ids,
                "metadata_candidate_chain_ids": metadata_ids,
                "verified_chain_id": None,
            })
        counts = {key: sum(row["status"] == key for row in rows)
                  for key in ("candidate", "ambiguous", "unmapped")}
        report["exchanges"][exchange] = {
            "market_pair_count": len(markets),
            "unique_asset_count": len(assets),
            "counts": counts,
            "ticker_name_conflicts": name_conflicts.get(exchange, {}),
            "ticker_name_conflict_count": len(name_conflicts.get(exchange, {})),
            "assets": rows,
        }
    return report



def build_exchange_network_review_queue(coverage_report):
    """Collect current exchange assets needing an authoritative network mapping review."""
    queue = {}
    for exchange, data in (coverage_report.get("exchanges") or {}).items():
        items = []
        for asset in data.get("assets", []):
            status = asset.get("status")
            metadata_ids = asset.get("metadata_candidate_chain_ids") or []
            if status == "candidate" and not metadata_ids:
                continue
            if status not in {
                "unmapped", "ambiguous",
                "requires_manual_review_due_to_ticker_name_conflict",
            } and not metadata_ids:
                continue
            if status == "unmapped":
                reason = "no_chain_catalog_ticker_candidate"
            elif status == "ambiguous":
                reason = "ticker_matches_multiple_chains"
            elif status == "requires_manual_review_due_to_ticker_name_conflict":
                reason = "exchange_ticker_has_conflicting_asset_names"
            else:
                reason = "third_party_metadata_candidate_requires_exchange_confirmation"
            items.append({
                "ticker": asset.get("ticker", ""),
                "exchange_asset_names": asset.get("exchange_asset_names", []),
                "coverage_status": status,
                "review_reason": reason,
                "ticker_candidate_chain_ids": asset.get("candidate_chain_ids", []),
                "metadata_candidate_chain_ids": metadata_ids,
                "metadata_coin_ids": asset.get("metadata_coin_ids", []),
                "verified_chain_id": None,
                "review_status": "unverified_manual_review_required",
            })
        queue[exchange] = {
            "review_required_count": len(items),
            "unmapped_count": sum(x["coverage_status"] == "unmapped" for x in items),
            "ambiguous_count": sum(x["coverage_status"] == "ambiguous" for x in items),
            "name_conflict_count": sum(
                x["coverage_status"] == "requires_manual_review_due_to_ticker_name_conflict"
                for x in items
            ),
            "metadata_only_count": sum(
                x["coverage_status"] == "candidate" for x in items
            ),
            "items": items,
        }
    return queue


def build_exchange_network_review_csv_rows(review_queue):
    """Flatten all unresolved/ambiguous exchange assets for spreadsheet review."""
    rows = []
    for exchange, data in review_queue.items():
        for item in data.get("items", []):
            rows.append({
                "exchange": exchange,
                "ticker": item.get("ticker", ""),
                "asset_names": "; ".join(item.get("exchange_asset_names", [])),
                "coverage_status": item.get("coverage_status", ""),
                "review_reason": item.get("review_reason", ""),
                "ticker_candidate_chain_ids": "; ".join(item.get("ticker_candidate_chain_ids", [])),
                "metadata_candidate_chain_ids": "; ".join(item.get("metadata_candidate_chain_ids", [])),
                "metadata_coin_ids": "; ".join(item.get("metadata_coin_ids", [])),
                "verified_chain_id": "",
                "review_status": "unverified_manual_review_required",
            })
    return rows



BITHUMB_NETWORK_TYPES_REQUIRING_REVIEW = {"QKC"}
BITHUMB_NETWORK_GROUP_ALIASES = {
    "QKC": ("qkc_root", *(f"qkc_shard_{i}" for i in range(8))),
}

BITHUMB_NETWORK_TYPE_ALIASES = {
    "BTC": "bitcoin",
    "BITCOIN": "bitcoin",
    "ETH": "ethereum",
    "ETHEREUM": "ethereum",
    "ETHEREUMERC20": "ethereum",
    "BSC": "bnb_smart_chain",
    "BASEETH": "base",
    "KAIA": "kaia",
    "ETC": "ethereum_classic",
    "FLR": "flare",
    "SGB": "songbird",
    "CFX": "conflux_espace",
    "CORE": "core_dao",
    "LINEA": "linea",
    "SCROLLETH": "scroll",
    "ZKETH": "zksync_era",
    "TAIKOETH": "taiko",
    "MANTAETH": "manta_pacific",
    "BERA": "berachain",
    "S": "sonic",
    "HYPE": "hyperevm",
    "FRAX": "fraxtal",
    "RON": "ronin",
    "REI": "rei",
    "ETHW": "ethereum_pow",
    "META": "metadium",
    "MTLETH": "metal_l2",
    "OSMO": "osmosis",
    "CTK": "shentu",
    "IOTX": "iotex",
    "ZRCETH": "zircuit",
    "MEGAETH": "megaeth",
    "SEIEVM": "sei_evm",
    "WLDETH": "world_chain",
    "BOB": "bob",
    "CHZ": "chiliz",
    "MANTRA": "mantra",
    "ALLO": "allora",
    "BABY": "babylon",
    "ASTR": "astar",
    "KSM": "kusama",
    "AVAIL": "avail",
    "POLYX": "polymesh",
    "MEV": "meverse",
    "XEC": "ecash",
    "VET": "vechain",
    "DYDX": "dydx",
    "POKT": "pocket",
    "XPLA": "xpla",
    "DOGE": "dogecoin",
    "BCH": "bitcoincash",
    "BSV": "bsv",
    "FCT2": "firmachain",
    "XPR": "xpr",
    "VAULTA": "vaulta",
    "QTUM": "qtum",
    "WAXP": "wax",
    "THETA": "theta",
    "STEEM": "steem",
    "WAVES": "waves",
    "IOST": "iost",
    "ELF": "aelf",
    "CKB": "ckb",
    "HIVE": "hive",
    "ONT": "ontology",
    "NEO": "neo",
    "EGLD": "multiversx",
    "AR": "arweave",
    "FIL": "filecoin",
    "STX": "stacks",
    "TAO": "bittensor",
    "LUNA2": "terra_phoenix",
    "IOTA": "iota_mainnet",
    "STRK": "starknet",
    "TON": "ton_mainnet",
    "CSPR": "casper",
    "MINA": "mina",
    "BFC": "bifrost_network",
    "MON": "monad",
    "PCI": "payprotocol",
    "LUK": "luniverse",
    "SOMI": "somnia",
    "XPL": "plasma",
    "0G": "zero_g",
    "MERLBTC": "merlin",
    "INIT": "initia",
    "VANA": "vana",
    "MAPO": "map_protocol",
    "VERONA": "verona",
    "ENJ": "enjin_relaychain",
    "ARK": "ark",
    "SC": "siacoin",
    "ROBINHOOD": "robinhood",
    "HPP": "hpp",
    "LWP": "lumiwave",
    "KAT": "katana",
    "STABLEUSDT": "stable",
    "RITUAL": "ritual",
    "PROS": "pharos",
    "PEAQ": "peaq",
    "DATA": "data_network",
    "HP": "hippo",
    "GENSYN": "gensyn",
    "ICP": "icp_nns_subnet",
    "STRAX": "stratis_evm",
    "ARC": "arc",
    "ARDR": "ardor",
    "CC": "canton",
    "TRX": "tron",
    "TRON": "tron",
    "TRC20": "tron",
    "XRP": "xrpl",
    "XRPL": "xrpl",
    "XRPLEDGER": "xrpl",
    "SOL": "solana",
    "SOLANA": "solana",
    "ATOM": "cosmoshub",
    "COSMOSHUB": "cosmoshub",
    "COSMOS": "cosmoshub",
    "POL": "polygon",
    "MATIC": "polygon",
    "POLYGON": "polygon",
    "POLYGONPOS": "polygon",
    "ARB": "arbitrum",
    "ARBETH": "arbitrum",
    "ARBITRUM": "arbitrum",
    "ARBITRUMONE": "arbitrum",
    "OP": "optimism",
    "OPETH": "optimism",
    "OPTIMISM": "optimism",
    "OPTIMISMMAINNET": "optimism",
    "AVAX": "avalanche",
    "AVAXC": "avalanche",
    "AVALANCHECCHAIN": "avalanche",
    "AVALANCHE": "avalanche",
    "DOT": "polkadot_asset_hub",
    "POLKADOT": "polkadot",
    "XTZ": "tezos",
    "TEZOS": "tezos",
    "ADA": "cardano",
    "CARDANO": "cardano",
    "ALGO": "algorand",
    "ALGORAND": "algorand",
    "XLM": "stellar",
    "STELLAR": "stellar",
    "STELLARHORIZON": "stellar",
    "NEAR": "near",
    "NEARPROTOCOL": "near",
    "SUI": "sui",
    "APT": "aptos",
    "APTOS": "aptos",
    "HBAR": "hedera",
    "HEDERA": "hedera",
    "SEI": "sei",
    "SEINETWORK": "sei",
    "INJ": "injective",
    "INJECTIVE": "injective",
    "KAVA": "kava",
    "AKT": "akash",
    "AKASH": "akash",
    "AXL": "axelar",
    "AXELAR": "axelar",
    "TIA": "celestia",
    "CELESTIA": "celestia",
    "CELO": "celo",
    "CELOMAINNET": "celo",
    "CRO": "cronos_pos",
    "CRONOS": "cronos_pos",
    "CRONOSPOS": "cronos_pos",
    "MED": "medibloc",
    "MEDIBLOC": "medibloc",
    "PANACEA": "medibloc",
}

def map_bithumb_network_identifiers(identifiers, chains):
    """Map network identifiers to local chains; this does not map exchange assets."""
    by_id = {c.get('chain_id'): c for c in chains}
    rows = []
    for item in identifiers if isinstance(identifiers, list) else []:
        code = str(item.get('net_type', '')).strip().upper()
        name = str(item.get('net_name', '')).strip()
        group_targets = [chain_id for chain_id in BITHUMB_NETWORK_GROUP_ALIASES.get(code, ()) if chain_id in by_id]
        normalized_code = ''.join(ch for ch in code if ch.isalnum())
        target = BITHUMB_NETWORK_TYPE_ALIASES.get(code) or BITHUMB_NETWORK_TYPE_ALIASES.get(normalized_code)
        if group_targets:
            chain_ids, chain_id = group_targets, None
            status = 'matched_explicit_network_family'
        elif code in BITHUMB_NETWORK_TYPES_REQUIRING_REVIEW:
            chain_ids, chain_id, status = [], None, 'requires_manual_network_review'
        elif target in by_id:
            chain_ids, chain_id, status = [target], target, 'matched_explicit_network_type'
        else:
            # The exchange's network identifier must have an explicit curated
            # mapping. Catalog ticker/name coincidence is not authoritative.
            chain_id, chain_ids, status = None, [], 'unresolved'
        rows.append({'net_type': code, 'net_name': name, 'chain_id': chain_id,
                     'chain_ids': chain_ids, 'mapping_status': status})
    return rows


def parse_bithumb_asset_networks(payload):
    """Parse Bithumb's public multichain asset-status response (currency=ALL)."""
    if not isinstance(payload, dict) or str(payload.get("status", "")) != "0000":
        raise ValueError("Bithumb multichain API returned an unsuccessful or invalid response")
    data = payload.get("data")
    rows = []
    def add_row(item, currency_hint=None):
        if not isinstance(item, dict):
            return
        currency = str(item.get("currency") or currency_hint or "").strip().upper()
        net_type = str(item.get("net_type") or "").strip().upper()
        if not currency or not net_type:
            return
        def flag(value):
            try:
                return int(value) if value is not None else None
            except (TypeError, ValueError):
                return None
        rows.append({"currency": currency, "net_type": net_type,
                     "deposit_status": flag(item.get("deposit_status")),
                     "withdrawal_status": flag(item.get("withdrawal_status"))})
    if isinstance(data, list):
        for item in data:
            add_row(item)
    elif isinstance(data, dict):
        for currency, value in data.items():
            if isinstance(value, list):
                for item in value:
                    add_row(item, currency)
            elif isinstance(value, dict):
                if value.get("net_type"):
                    add_row(value, currency)
                else:
                    for item in value.values():
                        add_row(item, currency)
    else:
        raise ValueError("Bithumb multichain response has no data list/object")
    unique = {(r["currency"], r["net_type"]): r for r in rows}
    if not unique:
        raise ValueError("Bithumb multichain response contained no asset/network rows")
    return [unique[key] for key in sorted(unique)]


def map_bithumb_asset_networks(asset_network_rows, chains):
    """Attach exact Bithumb-returned currency/network pairs to local chain IDs."""
    network_map = {
        row["net_type"]: row
        for row in map_bithumb_network_identifiers(
            [{"net_type": item["net_type"], "net_name": ""} for item in asset_network_rows],
            chains,
        )
    }
    mapped = []
    for row in asset_network_rows:
        match = network_map.get(row["net_type"], {})
        chain_id = match.get("chain_id")
        mapped.append({**row, "chain_id": chain_id,
                       "chain_ids": match.get("chain_ids") or ([chain_id] if chain_id else []),
                       "mapping_status": match.get("mapping_status", "unresolved")})
    return mapped


def build_bithumb_asset_network_report(asset_network_rows, chains, current_market_tickers=None):
    """Report only Bithumb asset/network pairs that intersect the current trading list."""
    source_rows = list(asset_network_rows or [])
    source_assets = {row["currency"] for row in source_rows}
    source_pairs = {(row["currency"], row["net_type"]) for row in source_rows}
    current_market = None
    if current_market_tickers is not None:
        current_market = {
            str(ticker).strip().upper()
            for ticker in current_market_tickers
            if str(ticker).strip()
        }
        active_rows = [
            row for row in source_rows
            if str(row.get("currency") or "").strip().upper() in current_market
        ]
    else:
        # Backward-compatible helper mode for isolated mapping tests only.
        active_rows = source_rows
    mapped = map_bithumb_asset_networks(active_rows, chains)
    by_currency = defaultdict(list)
    for row in mapped:
        by_currency[row["currency"]].append(row)
    active_pairs = {(row["currency"], row["net_type"]) for row in active_rows}
    active_assets = {row["currency"] for row in active_rows}
    return {
        "source": "Bithumb public GET /public/assetsstatus/multichain/ALL",
        "source_type": "official_public_exchange_asset_network_mapping",
        "api_key_required": False,
        "current_market_intersection_applied": current_market is not None,
        "current_market_asset_count": len(current_market) if current_market is not None else None,
        "source_asset_count_before_market_filter": len(source_assets),
        "source_asset_network_pair_count_before_market_filter": len(source_pairs),
        "excluded_non_market_asset_count": len(source_assets - active_assets),
        "excluded_non_market_pair_count": len(source_pairs - active_pairs),
        "asset_network_pair_count": len(mapped),
        "asset_count": len(by_currency),
        "matched_pair_count": sum(bool(row.get("chain_ids") or row["chain_id"]) for row in mapped),
        "unresolved_pair_count": sum(not (row.get("chain_ids") or row["chain_id"]) for row in mapped),
        "assets": {currency: sorted(rows, key=lambda item: item["net_type"])
                   for currency, rows in sorted(by_currency.items())},
        "mappings": mapped,
        "important_limitation": (
            "Only asset/network pairs intersecting the current Bithumb trading-pair list are included. "
            "The exchange response confirms the asset/network pair and deposit/withdrawal availability; "
            "it does not prove that blocks are currently being produced. ChainPulse checks the mapped "
            "network's public RPC separately. Unrecognized network identifiers remain unresolved."
        ),
    }


def build_bithumb_network_identifier_report(probe_data, chains):
    """Map the exact network_identifiers payload written by the public probe."""
    identifiers = probe_data.get("network_identifiers")
    if not isinstance(identifiers, list):
        # Backward compatibility with older local probe exports.
        identifiers = probe_data.get("network_identifiers_only", [])
    network_rows = map_bithumb_network_identifiers(identifiers, chains)
    return {
        "source": "Bithumb public /public/network-info",
        "purpose": "network identifier to local chain catalog mapping only; not asset-to-network mapping",
        "probe_http_status": probe_data.get("network_info_http_status"),
        "probe_ok": (
            probe_data.get("network_info_http_status") == 200
            and bool(identifiers)
        ),
        "identifier_count": len(network_rows),
        "matched_count": sum(bool(row.get("chain_ids") or row["chain_id"]) for row in network_rows),
        "unresolved_count": sum(not (row.get("chain_ids") or row["chain_id"]) for row in network_rows),
        "mappings": network_rows,
        "coin_to_network_mapping_performed": False,
        "deposit_withdrawal_status_queried": False,
    }


def main():
    chains = json.loads(CHAINS_FILE.read_text(encoding="utf-8"))["chains"]
    fetched = {}
    errors = {}
    metadata_error = None
    coingecko_error = None
    contract_stats = {}
    contracts_by_coin = {}
    coinpaprika_coins = []
    coingecko_coins = []
    with httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT}) as client:
        for exchange, url in MARKET_ENDPOINTS.items():
            try:
                response = client.get(url)
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, list):
                    raise ValueError("Unexpected exchange market-list response")
                fetched[exchange] = payload
            except Exception as exc:
                errors[exchange] = str(exc)[:300]
        try:
            bithumb_network_response = client.get("https://api.bithumb.com/public/assetsstatus/multichain/ALL")
            bithumb_network_response.raise_for_status()
            bithumb_asset_network_rows = parse_bithumb_asset_networks(bithumb_network_response.json())
        except Exception as exc:
            bithumb_asset_network_rows = []
            errors["Bithumb asset-network mapping"] = str(exc)[:300]
        try:
            response = client.get(f"{COINPAPRIKA_BASE}/coins")
            response.raise_for_status()
            coinpaprika_coins = response.json()
            if not isinstance(coinpaprika_coins, list):
                raise ValueError("Unexpected CoinPaprika coin-list response")
            contracts_by_coin, contract_stats = fetch_contract_catalog(client, {c["chain_id"] for c in chains})
        except Exception as exc:
            metadata_error = str(exc)[:300]
        try:
            response = client.get("https://api.coingecko.com/api/v3/coins/list", params={"include_platform": "true"})
            response.raise_for_status()
            coingecko_coins = response.json()
            if not isinstance(coingecko_coins, list):
                raise ValueError("Unexpected CoinGecko coin-list response")
        except Exception as exc:
            coingecko_error = str(exc)[:300]

    metadata_candidates = build_metadata_candidates(fetched, coinpaprika_coins, contracts_by_coin)
    coingecko_candidates = build_coingecko_metadata_candidates(
        fetched, coingecko_coins, {c["chain_id"] for c in chains}
    )
    report = build_coverage_report(fetched, chains, metadata_candidates)
    bithumb_current_tickers = (
        set(extract_asset_tickers(fetched.get("Bithumb", [])))
        if "Bithumb" in fetched else None
    )
    report["bithumb_asset_networks"] = build_bithumb_asset_network_report(
        bithumb_asset_network_rows, chains, bithumb_current_tickers
    ) if bithumb_asset_network_rows and bithumb_current_tickers is not None else {
        "source": "Bithumb public GET /public/assetsstatus/multichain/ALL",
        "source_type": "official_public_exchange_asset_network_mapping",
        "api_key_required": False,
        "fetch_error": errors.get("Bithumb asset-network mapping"),
        "assets": {},
        "mappings": [],
    }
    probe_path = BASE / 'bithumb_network_info_probe.json'
    try:
        probe_data = json.loads(probe_path.read_text(encoding='utf-8')) if probe_path.exists() else {}
    except Exception:
        probe_data = {}
    report['bithumb_network_identifiers'] = build_bithumb_network_identifier_report(probe_data, chains)
    report["exchange_network_review_queue"] = build_exchange_network_review_queue(report)
    report["metadata_source"] = "CoinPaprika public coin list and mapped contract-platform directories"
    report["metadata_attribution"] = "Powered by CoinPaprika"
    report["metadata_source_url"] = "https://coinpaprika.com/api"
    report["metadata_fetch_error"] = metadata_error
    report["contract_catalog"] = contract_stats
    report["chain_catalog_validation"] = "Only contract platforms mapped to an existing chains.json chain_id are queried."
    report["metadata_candidates"] = metadata_candidates
    report["coingecko_metadata_source"] = "CoinGecko public /coins/list?include_platform=true"
    report["coingecko_metadata_fetch_error"] = coingecko_error
    report["coingecko_platform_mapping"] = {
        "purpose": "exact asset name+symbol and contract platform candidate discovery only",
        "platform_ids_mapped": len(COINGECKO_PLATFORM_ID_TO_CHAIN_ID),
        "candidates": coingecko_candidates,
        "manual_review_queue": build_coingecko_manual_review_queue(coingecko_candidates),
        "exchange_network_mapping_verified": False,
        "coin_to_network_mapping_performed_as_verified": False
    }
    report["fetch_errors"] = errors
    REPORT_FILE.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    exchange_review_csv = BASE / "exchange_network_manual_review.csv"
    exchange_review_rows = build_exchange_network_review_csv_rows(report["exchange_network_review_queue"])
    exchange_review_fields = [
        "exchange", "ticker", "asset_names", "coverage_status", "review_reason",
        "ticker_candidate_chain_ids", "metadata_candidate_chain_ids", "metadata_coin_ids",
        "verified_chain_id", "review_status",
    ]
    with exchange_review_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=exchange_review_fields)
        writer.writeheader()
        writer.writerows(exchange_review_rows)
    review_csv = BASE / "coingecko_manual_review.csv"
    review_rows = build_manual_review_csv_rows(coingecko_candidates)
    csv_fields = [
        "exchange", "ticker", "asset_name", "candidate_chain_ids", "candidate_count",
        "candidate_type", "coingecko_coin_ids", "review_status", "confirmed_chain_id",
        "review_notes", "warning",
    ]
    with review_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=csv_fields)
        writer.writeheader()
        writer.writerows(review_rows)
    print(json.dumps({
        "report": str(REPORT_FILE),
        "fetch_errors": errors,
        "metadata_fetch_error": metadata_error,
        "coingecko_metadata_fetch_error": coingecko_error,
        "coingecko_candidate_counts": {
            name: sum(row["status"] == "metadata_candidate" for row in rows)
            for name, rows in coingecko_candidates.items()
        },
        "contract_catalog": contract_stats,
        "metadata_candidate_counts": {
            name: sum(row["status"] == "metadata_candidate" for row in rows)
            for name, rows in report["metadata_candidates"].items()
        },
        "exchanges": {
            name: {"unique_assets": data["unique_asset_count"], "counts": data["counts"]}
            for name, data in report["exchanges"].items()
        },
        "bithumb_public_asset_networks": {
            "assets": report["bithumb_asset_networks"].get("asset_count", 0),
            "network_pairs": report["bithumb_asset_networks"].get("asset_network_pair_count", 0),
            "excluded_non_market_assets": report["bithumb_asset_networks"].get("excluded_non_market_asset_count", 0),
            "excluded_non_market_pairs": report["bithumb_asset_networks"].get("excluded_non_market_pair_count", 0),
            "mapped_pairs": report["bithumb_asset_networks"].get("matched_pair_count", 0),
            "unresolved_pairs": report["bithumb_asset_networks"].get("unresolved_pair_count", 0),
            "fetch_error": report["bithumb_asset_networks"].get("fetch_error"),
        },
    }, ensure_ascii=False, indent=2))
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
