from __future__ import annotations
import csv, json, os, queue, threading, time, logging, uuid, re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox
import httpx
import jwt
import keyring

APP_DIR = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "ChainPulse"
APP_DIR.mkdir(parents=True, exist_ok=True)
BASE = Path(getattr(__import__("sys"), "_MEIPASS", Path(__file__).parent))
CONFIG = BASE / "chains.json"
LOGFILE = APP_DIR / "events.csv"
POLL_SECONDS = 10
MARKET_REFRESH_SECONDS = 900
TIMEOUT = 4.5

def is_expected_terminal_state(chain, height):
    """True when a chain has reached its documented final block height."""
    terminal_height = chain.get("terminal_height")
    return terminal_height is not None and int(height) >= int(terminal_height)


def rpc_height(client, kind, url, headers=None):
    url = url.rstrip("/")
    if kind == "quarkchain_root":
        r = client.post(url, json={"jsonrpc":"2.0","method":"getRootBlockByHeight","params":[],"id":1})
        r.raise_for_status()
        payload = r.json()
        if not isinstance(payload, dict) or payload.get("error"):
            raise RuntimeError(f"QuarkChain root RPC error: {str(payload)[:180]}")
        result = payload.get("result")
        height = result.get("height") if isinstance(result, dict) else None
        if height is None:
            raise ValueError(f"QuarkChain root response missing result.height: {str(payload)[:180]}")
        return int(height, 16) if isinstance(height, str) and height.startswith("0x") else int(height)
    if kind == "evm":
        r = client.post(url, json={"jsonrpc":"2.0","method":"eth_blockNumber","params":[],"id":1})
        r.raise_for_status(); return int(r.json()["result"], 16)
    if kind == "tendermint":
        r = client.get(url + "/status"); r.raise_for_status()
        d = r.json(); d = d.get("result", d)
        return int(d["sync_info"]["latest_block_height"])
    if kind == "solana":
        r = client.post(url, json={"jsonrpc":"2.0","method":"getSlot","params":[{"commitment":"finalized"}],"id":1})
        r.raise_for_status(); return int(r.json()["result"])
    if kind == "sui_graphql":
        r = client.post(url, json={"query":"{ checkpoint { sequenceNumber } }"})
        r.raise_for_status()
        payload = r.json()
        if payload.get("errors"):
            raise RuntimeError(f"Sui GraphQL error: {str(payload['errors'])[:180]}")
        result = payload.get("data", {}).get("checkpoint", {}).get("sequenceNumber")
        if result is None:
            raise ValueError(f"Sui GraphQL response missing checkpoint: {str(payload)[:180]}")
        return int(result)
    if kind == "aptos":
        base = url if url.endswith("/v1") else url + "/v1"
        r = client.get(base); r.raise_for_status(); return int(r.json()["block_height"])
    if kind == "tezos":
        r = client.get(url + "/chains/main/blocks/head/header"); r.raise_for_status()
        return int(r.json()["level"])
    if kind == "algorand":
        r = client.get(url + "/v2/status"); r.raise_for_status()
        return int(r.json()["last-round"])
    if kind == "cardano":
        r = client.get(url + "/tip"); r.raise_for_status()
        d = r.json(); d = d[0] if isinstance(d, list) else d
        return int(d["block_no"])
    if kind == "substrate":
        r = client.post(url, json={"jsonrpc":"2.0","method":"chain_getHeader","params":[],"id":1})
        r.raise_for_status(); return int(r.json()["result"]["number"], 16)
    if kind == "iota_checkpoint":
        r = client.post(url, json={"jsonrpc":"2.0","method":"iota_getLatestCheckpointSequenceNumber","params":[],"id":1})
        r.raise_for_status()
        result = r.json().get("result")
        if result is None:
            raise ValueError("IOTA response missing latest checkpoint sequence number")
        return int(result)
    if kind == "starknet_block":
        r = client.post(url, json={"jsonrpc":"2.0","method":"starknet_blockNumber","params":[],"id":1})
        r.raise_for_status()
        result = r.json().get("result")
        if result is None:
            raise ValueError("Starknet response missing block number")
        return int(result)
    if kind == "ton_masterchain":
        r = client.post(url, json={"jsonrpc":"2.0","method":"getMasterchainInfo","params":{},"id":1})
        r.raise_for_status()
        payload = r.json()
        result = payload.get("result", payload) if isinstance(payload, dict) else None
        if isinstance(result, dict) and isinstance(result.get("result"), dict):
            result = result["result"]
        last = result.get("last") if isinstance(result, dict) else None
        seqno = last.get("seqno") if isinstance(last, dict) else None
        if seqno is None:
            raise ValueError(f"TON response missing masterchain seqno: {str(payload)[:180]}")
        return int(seqno)
    if kind == "vechain_rest":
        r = client.get(url + "/blocks/best"); r.raise_for_status()
        payload = r.json()
        number = payload.get("number") if isinstance(payload, dict) else None
        if number is None:
            raise ValueError(f"VeChain response missing block number: {str(payload)[:180]}")
        return int(number, 16) if isinstance(number, str) and number.startswith("0x") else int(number)
    if kind == "luniverse_evm":
        chain = client.post(url, json={"jsonrpc":"2.0","method":"eth_chainId","params":[],"id":1})
        chain.raise_for_status()
        payload = chain.json()
        chain_id = payload.get("result") if isinstance(payload, dict) else None
        if chain_id is None or int(chain_id, 16) != 256:
            raise ValueError(f"Luniverse RPC chain ID mismatch: {chain_id!r}; expected 0x100")
        r = client.post(url, json={"jsonrpc":"2.0","method":"eth_blockNumber","params":[],"id":2})
        r.raise_for_status()
        result = r.json().get("result")
        if not isinstance(result, str) or not result.startswith("0x"):
            raise ValueError("Luniverse RPC response missing hexadecimal block number")
        return int(result, 16)
    if kind == "payprotocol_blockheight":
        r = client.get(url)
        r.raise_for_status()
        body = r.text.strip()
        try:
            payload = r.json()
        except Exception:
            payload = None
        if isinstance(payload, dict):
            candidates = [payload.get(k) for k in ("blockHeight", "block_height", "height", "blockheight", "result", "data")]
            value = next((v for v in candidates if v is not None), None)
        elif isinstance(payload, (int, float, str)):
            value = payload
        else:
            value = body
        if isinstance(value, dict):
            value = next((value.get(k) for k in ("blockHeight", "block_height", "height", "blockheight") if value.get(k) is not None), None)
        if value is None:
            value = body
        if isinstance(value, str):
            value = value.strip().strip("\\\"")
        if value is None or not str(value).isdigit():
            raise ValueError(f"PayProtocol explorer response has no numeric block height: {body[:180]}")
        return int(value)
    if kind == "canton_latest_round":
        r = client.get(url.rstrip("/") + "/v0/round-of-latest-data")
        r.raise_for_status()
        payload = r.json()
        round_values = []
        def collect_rounds(node):
            if isinstance(node, dict):
                for key, value in node.items():
                    if key in {"round", "round_number", "roundNumber", "round_num"}:
                        try:
                            round_values.append(int(value))
                        except (TypeError, ValueError):
                            pass
                    else:
                        collect_rounds(value)
            elif isinstance(node, list):
                for item in node:
                    collect_rounds(item)
        collect_rounds(payload)
        if not round_values:
            raise ValueError(f"Canton Scan response missing latest data round: {str(payload)[:180]}")
        return max(round_values)
    if kind == "icp_subnet_blocks":
        r = client.get(url)
        r.raise_for_status()
        payload = r.json()
        heights = []
        def collect_heights(node):
            if isinstance(node, dict):
                for key, value in node.items():
                    if key in {"height", "block_height", "blockHeight"}:
                        if isinstance(value, list):
                            for point in value:
                                if isinstance(point, (list, tuple)) and len(point) >= 2:
                                    try:
                                        heights.append(int(point[1]))
                                    except (TypeError, ValueError):
                                        pass
                                elif isinstance(point, dict):
                                    collect_heights(point)
                        else:
                            try:
                                heights.append(int(value))
                            except (TypeError, ValueError):
                                pass
                    else:
                        collect_heights(value)
            elif isinstance(node, list):
                for item in node:
                    collect_heights(item)
        collect_heights(payload)
        if not heights:
            raise ValueError(f"ICP dashboard response contains no subnet block heights: {str(payload)[:180]}")
        return max(heights)
    if kind == "canton_latest_round":
        r = client.get(url.rstrip("/") + "/v0/round-of-latest-data")
        r.raise_for_status()
        payload = r.json()
        if not isinstance(payload, dict) or payload.get("round") is None:
            raise ValueError(f"Canton Scan response missing round: {str(payload)[:180]}")
        return int(payload["round"])
    if kind == "ardor_status":
        r = client.get(url.rstrip("/") + "/nxt", params={"requestType":"getBlockchainStatus"})
        r.raise_for_status()
        payload = r.json()
        if not isinstance(payload, dict) or payload.get("isTestnet") is True:
            raise ValueError(f"Ardor endpoint did not identify mainnet: {str(payload)[:180]}")
        number_of_blocks = payload.get("numberOfBlocks")
        if number_of_blocks is None:
            raise ValueError(f"Ardor response missing numberOfBlocks: {str(payload)[:180]}")
        return int(number_of_blocks) - 1
    if kind == "sia_explorer_tip":
        r = client.get(url.rstrip("/") + "/explorer/tip")
        r.raise_for_status()
        payload = r.json()
        height = payload.get("height") if isinstance(payload, dict) else None
        if height is None and isinstance(payload, dict):
            index = payload.get("index", payload.get("tip", {}))
            height = index.get("height") if isinstance(index, dict) else None
        if height is None:
            raise ValueError(f"Sia explorer tip response missing height: {str(payload)[:180]}")
        return int(height)
    if kind == "ark_public_api":
        r = client.get(url.rstrip("/") + "/blockchain", headers={"Content-Type":"application/json"})
        r.raise_for_status()
        payload = r.json()
        data = payload.get("data", {}) if isinstance(payload, dict) else {}
        block = data.get("block", {}) if isinstance(data, dict) else {}
        height = block.get("height") if isinstance(block, dict) else None
        if height is None:
            raise ValueError(f"ARK public API response missing data.block.height: {str(payload)[:180]}")
        return int(height)
    if kind == "casper_jsonrpc":
        r = client.post(url, json={"jsonrpc":"2.0","method":"chain_get_block","params":[],"id":1})
        r.raise_for_status()
        payload = r.json()
        result = payload.get("result", {}) if isinstance(payload, dict) else {}
        value = result.get("value", result) if isinstance(result, dict) else {}
        signed = value.get("block_with_signatures", {}) if isinstance(value, dict) else {}
        block = signed.get("block", {}) if isinstance(signed, dict) else {}
        if not block and isinstance(value, dict):
            block = value.get("block", {})
        header = None
        if isinstance(block, dict):
            for variant in ("Version2", "Version1"):
                candidate = block.get(variant)
                if isinstance(candidate, dict) and isinstance(candidate.get("header"), dict):
                    header = candidate["header"]
                    break
            if header is None and isinstance(block.get("header"), dict):
                header = block["header"]
        height = header.get("height") if isinstance(header, dict) else None
        if height is None or payload.get("error"):
            raise ValueError(f"Casper response missing latest block header height: {str(payload)[:180]}")
        return int(height)
    if kind == "mina_graphql":
        query = "query ChainPulseTip { networkID daemonStatus { blockchainLength chainId } }"
        r = client.post(url, json={"query":query})
        r.raise_for_status()
        payload = r.json()
        if payload.get("errors"):
            raise RuntimeError(f"Mina GraphQL error: {str(payload['errors'])[:180]}")
        data = payload.get("data", {}) if isinstance(payload, dict) else {}
        network_id = data.get("networkID") if isinstance(data, dict) else None
        status = data.get("daemonStatus") if isinstance(data, dict) else None
        height = status.get("blockchainLength") if isinstance(status, dict) else None
        if network_id != "mina:mainnet" or height is None:
            raise ValueError(f"Mina response is not a valid mainnet daemon status: {str(payload)[:180]}")
        return int(height)
    if kind == "antelope_info":
        r = client.get(url + "/v1/chain/get_info"); r.raise_for_status()
        payload = r.json()
        height = payload.get("head_block_num") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"Antelope response missing head_block_num: {str(payload)[:180]}")
        return int(height)
    if kind == "bitcoin_jsonrpc":
        r = client.post(url, json={"jsonrpc":"2.0","method":"getblockcount","params":[],"id":1})
        r.raise_for_status()
        payload = r.json()
        if payload.get("error") or payload.get("result") is None:
            raise ValueError(f"Bitcoin SV RPC response missing block count: {str(payload)[:180]}")
        return int(payload["result"])
    if kind == "bitcoin_esplora":
        r = client.get(url + "/blocks/tip/height"); r.raise_for_status()
        return int(r.text.strip())
    if kind == "dogecoin_jsonrpc":
        r = client.post(url, json={"jsonrpc":"2.0","method":"getblockcount","params":[],"id":1})
        r.raise_for_status()
        payload = r.json()
        if payload.get("error") or payload.get("result") is None:
            raise ValueError(f"Dogecoin RPC response missing block count: {str(payload)[:180]}")
        return int(payload["result"])
    if kind == "dogecoin_blockcypher":
        r = client.get(url); r.raise_for_status()
        payload = r.json()
        height = payload.get("height") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"Dogecoin BlockCypher response missing height: {str(payload)[:180]}")
        return int(height)
    if kind == "bch_bitcore":
        r = client.get(url); r.raise_for_status()
        payload = r.json()
        height = payload.get("height") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"Bitcoin Cash Bitcore response missing height: {str(payload)[:180]}")
        return int(height)
    if kind == "bch_biggestfan":
        r = client.get(url); r.raise_for_status()
        payload = r.json()
        height = payload.get("blocks") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"Bitcoin Cash node response missing blocks: {str(payload)[:180]}")
        return int(height)
    if kind == "wax_get_info":
        r = client.get(url.rstrip("/") + "/v1/chain/get_info"); r.raise_for_status()
        payload = r.json()
        height = payload.get("head_block_num") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"WAX get_info response missing head_block_num: {str(payload)[:180]}")
        return int(height)
    if kind == "neo_jsonrpc":
        r = client.post(url, json={"jsonrpc":"2.0","method":"getblockcount","params":[],"id":1})
        r.raise_for_status()
        payload = r.json()
        if not isinstance(payload, dict) or payload.get("error") not in (None, 0) or payload.get("result") is None:
            raise ValueError(f"NEO RPC response missing successful block count: {str(payload)[:180]}")
        return int(payload["result"])
    if kind == "arweave_info":
        r = client.get(url.rstrip("/") + "/info", headers=headers or {})
        r.raise_for_status()
        payload = r.json()
        height = payload.get("height") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"Arweave /info response missing height: {str(payload)[:180]}")
        return int(height)
    if kind == "filecoin_chain_head":
        r = client.post(url, json={"jsonrpc":"2.0","method":"Filecoin.ChainHead","params":[],"id":1}, headers=headers or {})
        r.raise_for_status()
        payload = r.json()
        result = payload.get("result") if isinstance(payload, dict) else None
        height = result.get("Height") if isinstance(result, dict) else None
        if height is None or (isinstance(payload, dict) and payload.get("error")):
            raise ValueError(f"Filecoin ChainHead response missing result.Height: {str(payload)[:180]}")
        return int(height)
    if kind == "stacks_info":
        r = client.get(url.rstrip("/") + "/v2/info", headers=headers or {})
        r.raise_for_status()
        payload = r.json()
        height = payload.get("stacks_tip_height") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"Stacks /v2/info response missing stacks_tip_height: {str(payload)[:180]}")
        return int(height)
    if kind == "multiversx_status":
        r = client.get(url); r.raise_for_status()
        payload = r.json()
        status = payload.get("data", {}).get("status", {}) if isinstance(payload, dict) else {}
        height = status.get("erd_highest_final_nonce")
        if height is None:
            raise ValueError(f"MultiversX response missing data.status.erd_highest_final_nonce: {str(payload)[:180]}")
        return int(height)
    if kind == "ckb_tip":
        r = client.post(url, json={"jsonrpc":"2.0","method":"get_tip_block_number","params":[],"id":1})
        r.raise_for_status()
        payload = r.json()
        result = payload.get("result") if isinstance(payload, dict) else None
        if result is None or (isinstance(payload, dict) and payload.get("error")):
            raise ValueError(f"CKB response missing result: {str(payload)[:180]}")
        return int(result, 16) if isinstance(result, str) and result.startswith("0x") else int(result)
    if kind == "hive_dynamic_properties":
        r = client.post(url, json={"jsonrpc":"2.0","method":"condenser_api.get_dynamic_global_properties","params":[],"id":1})
        r.raise_for_status()
        payload = r.json()
        result = payload.get("result", {}) if isinstance(payload, dict) else {}
        height = result.get("head_block_number") if isinstance(result, dict) else None
        if height is None:
            raise ValueError(f"Hive response missing result.head_block_number: {str(payload)[:180]}")
        return int(height)
    if kind == "ontology":
        r = client.post(url, json={"jsonrpc":"2.0","method":"getblockcount","params":[],"id":1})
        r.raise_for_status()
        payload = r.json()
        if not isinstance(payload, dict) or payload.get("error") not in (0, None) or payload.get("result") is None:
            raise ValueError(f"Ontology response missing successful block count: {str(payload)[:180]}")
        return int(payload["result"])
    if kind == "iost_chain_info":
        r = client.get(url.rstrip("/") + "/getChainInfo"); r.raise_for_status()
        payload = r.json()
        height = payload.get("head_block") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"IOST getChainInfo response missing head_block: {str(payload)[:180]}")
        return int(height)
    if kind == "aelf_block_height":
        r = client.get(url.rstrip("/") + "/api/blockChain/blockHeight"); r.raise_for_status()
        payload = r.json()
        if isinstance(payload, dict):
            payload = payload.get("BestChainHeight", payload.get("bestChainHeight", payload.get("height")))
        if payload is None:
            raise ValueError(f"aelf blockHeight response missing height: {str(r.text)[:180]}")
        return int(payload)
    if kind == "waves_height":
        r = client.get(url.rstrip("/") + "/blocks/height"); r.raise_for_status()
        payload = r.json()
        height = payload.get("height") if isinstance(payload, dict) else payload
        if height is None:
            raise ValueError(f"Waves /blocks/height response missing height: {str(payload)[:180]}")
        return int(height)
    if kind == "steem_dynamic_properties":
        r = client.post(url, json={"jsonrpc":"2.0","method":"condenser_api.get_dynamic_global_properties","params":[],"id":1})
        r.raise_for_status()
        payload = r.json()
        result = payload.get("result", {}) if isinstance(payload, dict) else {}
        height = result.get("head_block_number") if isinstance(result, dict) else None
        if height is None:
            raise ValueError(f"Steem response missing result.head_block_number: {str(payload)[:180]}")
        return int(height)
    if kind == "qtum_info":
        r = client.get(url); r.raise_for_status()
        payload = r.json()
        height = payload.get("height") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"Qtum info API response missing height: {str(payload)[:180]}")
        return int(height)
    if kind == "bch_blockchair":
        r = client.get(url); r.raise_for_status()
        payload = r.json()
        height = (payload.get("data") or {}).get("best_block_height") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"Bitcoin Cash Blockchair response missing best_block_height: {str(payload)[:180]}")
        return int(height)
    if kind == "tron":
        r = client.post(url + "/wallet/getnowblock", json={}); r.raise_for_status()
        return int(r.json()["block_header"]["raw_data"]["number"])
    if kind == "xrpl":
        r = client.post(url, json={"method":"ledger","params":[{"ledger_index":"validated","transactions":False}]})
        r.raise_for_status()
        return int(r.json()["result"]["ledger_index"])
    if kind == "near":
        r = client.post(url, json={"jsonrpc":"2.0","id":"chainpulse","method":"block","params":{"finality":"final"}})
        r.raise_for_status(); return int(r.json()["result"]["header"]["height"])
    if kind == "stellar_horizon":
        r = client.get(url.rstrip("/") + "/ledgers", params={"order":"desc","limit":1})
        r.raise_for_status(); return int(r.json()["_embedded"]["records"][0]["sequence"])
    if kind == "stellar_soroban":
        r = client.post(url, json={"jsonrpc":"2.0","id":1,"method":"getLatestLedger","params":{}})
        r.raise_for_status()
        payload = r.json()
        if payload.get("error"):
            raise RuntimeError(f"Stellar Soroban RPC error: {str(payload['error'])[:160]}")
        result = payload.get("result") or {}
        sequence = result.get("sequence")
        if sequence is None:
            raise ValueError(f"Stellar Soroban response missing ledger sequence: {str(payload)[:180]}")
        return int(sequence)
    if kind == "hedera_mirror":
        r = client.get(url + "/api/v1/blocks", params={"limit":1,"order":"desc"}, headers=headers)
        r.raise_for_status(); return int(r.json()["blocks"][0]["number"])
    raise ValueError("지원하지 않는 RPC 방식: " + kind)

def rpc_consensus(values, max_skew=1):
    """Find the largest group of RPC tips within a one-block provider lag."""
    if not values:
        return None, 0
    best = []
    for anchor in values:
        group = [value for value in values if abs(value - anchor) <= max_skew]
        if len(group) > len(best) or (len(group) == len(best) and group and (not best or max(group) > max(best))):
            best = group
    best.sort()
    return best[len(best)//2], len(best)


def summarize_rpc_endpoint_heights(endpoint_results):
    """Summarize independent endpoint tips without equating reachability with agreement."""
    heights = []
    for endpoint in endpoint_results:
        if not endpoint.get("ok") or endpoint.get("height") is None:
            continue
        try:
            heights.append(int(endpoint["height"]))
        except (TypeError, ValueError):
            continue
    if not heights:
        return {"status": "no_response", "responding": 0, "agreeing": 0,
                "latest_height": None, "height_spread": None}
    latest_height = max(heights)
    _, agreeing = rpc_consensus(heights)
    status = "quorum" if agreeing >= 2 else ("divergent" if len(heights) >= 2 else "single")
    return {"status": status, "responding": len(heights), "agreeing": agreeing,
            "latest_height": latest_height, "height_spread": latest_height - min(heights)}


def read_chain(client, chain):
    values=[]; errors=[]
    endpoint_types = chain.get("rpc_type_by_endpoint", {})
    endpoint_auth = chain.get("endpoint_auth", {})
    for endpoint in chain.get("rpc_endpoints", []):
        headers = None
        auth_kind = endpoint_auth.get(endpoint)
        api_key = None
        resolved_endpoint = endpoint
        if auth_kind == "hgraph_api_key":
            api_key = keyring.get_password("ChainPulse", "hgraph_api_key")
            if not api_key:
                errors.append("Hgraph API 키 미설정")
                continue
            headers = {"X-API-KEY": api_key}
        elif auth_kind == "luniverse_environment_id":
            environment_id = keyring.get_password("ChainPulse", "luniverse_environment_id")
            if not environment_id:
                errors.append("Luniverse Environment ID 미설정")
                continue
            resolved_endpoint = endpoint.replace("{environment_id}", environment_id)
        elif auth_kind == "ankr_sui_graphql_key":
            api_key = keyring.get_password("ChainPulse", "ankr_sui_graphql_key")
            if not api_key:
                errors.append("Ankr Sui API 키 미설정")
                continue
            resolved_endpoint = endpoint.replace("{api_key}", api_key)
        try:
            values.append(rpc_height(client, endpoint_types.get(endpoint, chain["rpc_type"]), resolved_endpoint, headers=headers))
        except Exception as exc:
            error_text = str(exc)
            if api_key:
                error_text = error_text.replace(api_key, "[API KEY REDACTED]")
            errors.append(error_text[:100])
    return chain, values, errors

def create_upbit_token(access_key, secret_key):
    payload = {"access_key": access_key, "nonce": str(uuid.uuid4())}
    return jwt.encode(payload, secret_key, algorithm="HS512")


def parse_upbit_wallet_status(payload):
    if not isinstance(payload, list):
        raise ValueError("업비트 지갑 상태 응답 형식이 예상과 다릅니다.")
    parsed = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        currency = item.get("currency")
        net_type = item.get("net_type")
        if not currency or not net_type:
            continue
        parsed.append({
            "currency": str(currency).upper(),
            "net_type": str(net_type),
            "network_name": item.get("network_name") or str(net_type),
            "wallet_state": item.get("wallet_state"),
            "block_state": item.get("block_state"),
            "block_height": item.get("block_height"),
            "block_updated_at": item.get("block_updated_at"),
            "block_elapsed_minutes": item.get("block_elapsed_minutes"),
        })
    return parsed


def parse_bithumb_public_network_catalog(payload):
    """Return exact Bithumb net_type -> net_name labels from its public catalog."""
    if not isinstance(payload, dict) or str(payload.get("status")) != "0000":
        raise ValueError("빗썸 공개 네트워크 정보 API 상태 코드가 정상이 아닙니다.")
    entries = payload.get("data")
    if not isinstance(entries, list):
        raise ValueError("빗썸 공개 네트워크 정보 API data가 배열이 아닙니다.")
    catalog = {}
    for item in entries:
        if not isinstance(item, dict):
            continue
        net_type = str(item.get("net_type") or "").strip()
        net_name = str(item.get("net_name") or "").strip()
        if net_type and net_name:
            catalog[net_type] = net_name
    return catalog


def parse_bithumb_public_multichain_status(payload, network_catalog=None):
    """Parse Bithumb's public network-by-network assetsstatus response.

    The live endpoint returns {"status":"0000","data":[{"currency":...,
    "net_type":...,"deposit_status":0|1,"withdrawal_status":0|1}, ...]}.
    """
    network_catalog = network_catalog or {}
    if not isinstance(payload, dict) or str(payload.get("status")) != "0000":
        raise ValueError("빗썸 공개 멀티체인 API 상태 코드가 정상이 아닙니다.")
    entries = payload.get("data")
    if not isinstance(entries, list):
        raise ValueError("빗썸 공개 멀티체인 API data가 배열이 아닙니다.")
    parsed = {}
    state_by_flags = {
        (1, 1): "working",
        (0, 1): "withdraw_only",
        (1, 0): "deposit_only",
        (0, 0): "paused",
    }
    for item in entries:
        if not isinstance(item, dict):
            continue
        currency = item.get("currency")
        net_type = item.get("net_type")
        if not currency or not net_type:
            continue
        def flag(value):
            try:
                value = int(value)
            except (TypeError, ValueError):
                return None
            return value if value in (0, 1) else None
        deposit = flag(item.get("deposit_status"))
        withdrawal = flag(item.get("withdrawal_status"))
        key = (str(currency).upper(), str(net_type).strip())
        parsed[key] = {
            "currency": key[0],
            "net_type": key[1],
            "network_name": network_catalog.get(key[1], key[1]),
            "deposit_status": deposit,
            "withdrawal_status": withdrawal,
            "wallet_state": state_by_flags.get((deposit, withdrawal)),
            "block_state": None,
            "block_height": None,
            "block_updated_at": None,
            "block_elapsed_minutes": None,
        }
    return list(parsed.values())


NETWORK_ALIASES = {
    # Explicit exchange network identifiers and display names only. Never infer
    # a chain from the asset ticker: the same asset can exist on many networks.
    "BTC": "bitcoin", "BITCOIN": "bitcoin",
    "ETH": "ethereum", "ETHEREUM": "ethereum", "ETHEREUMERC20": "ethereum",
    "BSC": "bnb_smart_chain", "BASEETH": "base",
    "KAIA": "kaia", "ETC": "ethereum_classic", "FLR": "flare",
    "SGB": "songbird", "CFX": "conflux_espace", "CORE": "core_dao",
    "LINEA": "linea", "SCROLLETH": "scroll", "ZKETH": "zksync_era",
    "TAIKOETH": "taiko", "MANTAETH": "manta_pacific",
    "BERA": "berachain", "S": "sonic", "HYPE": "hyperevm",
    "FRAX": "fraxtal", "RON": "ronin",
    "REI": "rei", "ETHW": "ethereum_pow", "META": "metadium",
    "MTLETH": "metal_l2", "OSMO": "osmosis", "CTK": "shentu", "IOTX": "iotex",
    "ZRCETH": "zircuit", "MEGAETH": "megaeth",
    "SEIEVM": "sei_evm", "WLDETH": "world_chain", "BOB": "bob",
    "CHZ": "chiliz", "MANTRA": "mantra", "ALLO": "allora", "BABY": "babylon",
    "ASTR": "astar", "KSM": "kusama", "AVAIL": "avail", "POLYX": "polymesh",
    "MEV": "meverse", "XEC": "ecash", "VET": "vechain",
    "DYDX": "dydx", "POKT": "pocket", "XPLA": "xpla",
    "DOGE": "dogecoin", "BCH": "bitcoincash", "BSV": "bsv", "FCT2": "firmachain", "XPR": "xpr", "VAULTA": "vaulta", "QTUM": "qtum", "WAXP": "wax", "THETA": "theta", "STEEM": "steem", "WAVES": "waves", "IOST": "iost", "ELF": "aelf", "CKB": "ckb", "HIVE": "hive", "ONT": "ontology", "ZIL": "zilliqa", "NEO": "neo", "EGLD": "multiversx", "AR": "arweave", "FIL": "filecoin", "STX": "stacks", "TAO": "bittensor", "LUNA2": "terra_phoenix", "IOTA": "iota_mainnet", "STRK": "starknet", "TON": "ton_mainnet", "CSPR": "casper", "MINA": "mina", "BFC": "bifrost_network", "MON": "monad", "PCI": "payprotocol", "LUK": "luniverse", "SOMI": "somnia", "XPL": "plasma", "0G": "zero_g", "MERLBTC": "merlin", "INIT": "initia", "VANA": "vana", "MAPO": "map_protocol", "VERONA": "verona", "ENJ": "enjin_relaychain", "ARK": "ark", "SC": "siacoin", "ROBINHOOD": "robinhood", "HPP": "hpp", "LWP": "lumiwave", "QKC": "qkc_root", "KAT": "katana", "STABLEUSDT": "stable", "RITUAL": "ritual", "PROS": "pharos", "PEAQ": "peaq", "DATA": "data_network", "HP": "hippo", "GENSYN": "gensyn", "ICP": "icp_nns_subnet", "STRAX": "stratis_evm", "ARC": "arc", "ARDR": "ardor", "CC": "canton",
    "TRX": "tron", "TRON": "tron", "TRC20": "tron",
    "XRP": "xrpl", "XRPL": "xrpl", "XRPLEDGER": "xrpl",
    "SOL": "solana", "SOLANA": "solana",
    "ATOM": "cosmoshub", "COSMOSHUB": "cosmoshub", "COSMOS": "cosmoshub",
    "POL": "polygon", "MATIC": "polygon", "POLYGON": "polygon", "POLYGONPOS": "polygon",
    "ARB": "arbitrum", "ARBETH": "arbitrum", "ARBITRUM": "arbitrum", "ARBITRUMONE": "arbitrum",
    "OP": "optimism", "OPETH": "optimism", "OPTIMISM": "optimism", "OPTIMISMMAINNET": "optimism",
    "AVAX": "avalanche", "AVAXC": "avalanche", "AVALANCHECCHAIN": "avalanche", "AVALANCHE": "avalanche",
    # Bithumb's DOT identifier is explicitly Polkadot Asset Hub, not the relay chain.
    "DOT": "polkadot_asset_hub", "POLKADOT": "polkadot",
    "XTZ": "tezos", "TEZOS": "tezos",
    "ADA": "cardano", "CARDANO": "cardano",
    "ALGO": "algorand", "ALGORAND": "algorand",
    "XLM": "stellar", "STELLAR": "stellar", "STELLARHORIZON": "stellar",
    "NEAR": "near", "NEARPROTOCOL": "near",
    "SUI": "sui", "APT": "aptos", "APTOS": "aptos",
    "HBAR": "hedera", "HEDERA": "hedera",
    "SEI": "sei", "SEINETWORK": "sei",
    "INJ": "injective", "INJECTIVE": "injective",
    "KAVA": "kava", "AKT": "akash", "AKASH": "akash",
    "AXL": "axelar", "AXELAR": "axelar",
    "TIA": "celestia", "CELESTIA": "celestia",
    "CELO": "celo", "CELOMAINNET": "celo",
    "CRO": "cronos_pos", "CRONOS": "cronos_pos", "CRONOSPOS": "cronos_pos",
    "MED": "medibloc", "MEDIBLOC": "medibloc", "PANACEA": "medibloc",
}


def normalize_network_label(value):
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def is_exchange_status_warning(item):
    """Flag any explicit non-normal wallet/block state; unknown states stay informational."""
    wallet_state = str(item.get("wallet_state") or "").strip().lower()
    block_state = str(item.get("block_state") or "").strip().lower()
    return (
        wallet_state in {"paused", "withdraw_only", "deposit_only", "unsupported"}
        or (block_state and block_state not in {"normal"})
    )


def resolve_exchange_network(item, chains):
    """Resolve only by the exchange's explicit network identifier, never display name or ticker.

    Upbit documents net_type as the network identifier and network_name as a
    human-readable display label. Display labels are deliberately not used to
    infer a chain because they are not authoritative identifiers.
    """
    by_id = {chain["chain_id"]: chain for chain in chains}
    chain_id = NETWORK_ALIASES.get(normalize_network_label(item.get("net_type")))
    if chain_id and chain_id in by_id:
        return by_id[chain_id]
    return None

def compare_exchange_rpc_height(item, rpc_tip):
    """Return an advisory only when an exchange's block tip looks stale.

    Require a two-provider RPC consensus, a newer RPC height, and at least
    five minutes of exchange-reported age. This never declares a chain halted.
    """
    if not rpc_tip or rpc_tip.get("agreeing", 0) < 2:
        return None
    observed_at = rpc_tip.get("observed_at")
    if observed_at is None or time.monotonic() - observed_at > 120:
        return None
    try:
        exchange_height = int(item.get("block_height"))
        rpc_height = int(rpc_tip.get("height"))
        elapsed = float(item.get("block_elapsed_minutes"))
    except (TypeError, ValueError):
        return None
    if elapsed < 5 or rpc_height <= exchange_height:
        return None
    return (f"거래소 블록높이 갱신 지연 후보 · 거래소 {exchange_height:,} / "
            f"외부 RPC 합의 {rpc_height:,} · 거래소 갱신 경과 {elapsed:g}분 "
            "· 참고 신호이며 체인 중단 판정 아님")


def summarize_wallet_network_coverage(entries, chains):
    """Count exact exchange wallet networks resolved by explicit net_type.

    Market tickers alone are deliberately excluded because they cannot identify
    a token's chain.
    """
    unique = {}
    for item in entries:
        if not isinstance(item, dict):
            continue
        currency = str(item.get("currency") or "").upper()
        net_type = str(item.get("net_type") or "")
        if not currency or not net_type:
            continue
        unique.setdefault((currency, net_type), item)
    mapped, unmapped = [], []
    for (currency, net_type), item in unique.items():
        chain = resolve_exchange_network(item, chains)
        record = {"currency": currency, "net_type": net_type,
                  "network_name": item.get("network_name") or net_type,
                  "chain_id": chain["chain_id"] if chain else None,
                  "chain_name": chain["name"] if chain else None}
        (mapped if chain else unmapped).append(record)
    return {"total": len(unique), "mapped": mapped, "unmapped": unmapped}


def parse_exchange_market_assets(exchange, payload):
    """Return only the listed/base asset in quote-base market codes.

    Upbit and Bithumb market identifiers use QUOTE-BASE ordering (for example
    KRW-BTC and BTC-ETH). The quote asset is not itself newly listed by that
    market, so counting both sides creates false listing coverage.
    """
    if not isinstance(payload, list):
        raise ValueError(f"{exchange} 상장목록 응답 형식이 예상과 다릅니다.")
    assets = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        pair = str(item.get("market") or "")
        parts = [part.upper() for part in pair.split("-") if part]
        if len(parts) < 2:
            continue
        quote_ticker, base_ticker = parts[-2], parts[-1]
        display_name = item.get("korean_name") or item.get("english_name")
        # Both currencies participate in a listed crypto-crypto market and
        # may already be exchange-listed assets. Fiat quote currencies are
        # excluded; ticker presence remains only a candidate, never a network
        # mapping or proof that deposits/withdrawals are enabled.
        for ticker, role in ((quote_ticker, "quote"), (base_ticker, "base")):
            if ticker in ("KRW", "USD"):
                continue
            assets.append({
                "exchange": exchange,
                "ticker": ticker,
                "pair": pair,
                "market_role": role,
                "name": (display_name if role == "base" else ticker) or ticker,
            })
    return assets


def load_exchange_markets(client):
    sources = {
        "업비트":"https://api.upbit.com/v1/market/all?isDetails=true",
        "빗썸":"https://api.bithumb.com/v1/market/all?isDetails=true",
    }
    all_markets=[]
    for exchange, url in sources.items():
        response=client.get(url); response.raise_for_status()
        all_markets.extend(parse_exchange_market_assets(exchange, response.json()))
    return all_markets

class Monitor(threading.Thread):
    def __init__(self, events, stop):
        super().__init__(daemon=True); self.events=events; self.stop=stop
        self.state={}
        self.latest_rpc_tips={}
        self.tip_lock=threading.Lock()
        self.chains=json.loads(CONFIG.read_text(encoding="utf-8"))["chains"]
        self.client=httpx.Client(timeout=TIMEOUT, headers={"User-Agent":"ChainPulse-Windows/0.2"})
        self.last_market_sync=0
        self.last_upbit_sync=0
        self.last_bithumb_sync=0
        self.upbit_credentials_notice=False
    def emit(self, kind, chain, detail):
        self.events.put((kind, chain, detail))
        try:
            new = not LOGFILE.exists()
            with LOGFILE.open("a", newline="", encoding="utf-8-sig") as f:
                w=csv.writer(f)
                if new: w.writerow(["time_utc","event","chain","ticker","detail"])
                w.writerow([datetime.now(timezone.utc).isoformat(),kind,chain["name"],chain["ticker"],detail])
        except Exception: logging.exception("event log write failed")
    def sync_markets(self):
        try:
            markets=load_exchange_markets(self.client)
            known={str(t).upper() for c in self.chains for t in c.get("tickers_affected",[c["ticker"]])}
            unique={}
            for m in markets:
                unique.setdefault((m["exchange"],m["ticker"]),m)
            unique_tickers={m["ticker"] for m in unique.values()}
            unknown=[m for m in unique.values() if m["ticker"] not in known]
            candidates=[m for m in unique.values() if m["ticker"] in known]
            self.events.put(("info",None,f"거래소 목록 갱신: {len(unique_tickers)}개 고유 티커 / {len(unique)}개 거래소별 티커 항목 · 티커 일치 후보 {len({m['ticker'] for m in candidates})}개 · 미매핑 {len({m['ticker'] for m in unknown})}개"))
            # Ticker matches are only candidates, not proof of the exchange's
            # supported deposit/withdrawal network. Keep that distinction visible.
            for m in candidates:
                row={"chain_id":"candidate-"+m["ticker"],"name":m["name"],"ticker":m["ticker"]}
                self.events.put(("candidate",row,f"{m['exchange']} {m['pair']} · {'거래대상' if m.get('market_role') == 'base' else '거래기준'} 티커 후보; 실제 입출금 네트워크는 미확인"))
            for m in unknown:
                row={"chain_id":"unmapped-"+m["ticker"],"name":m["name"],"ticker":m["ticker"]}
                self.events.put(("unmapped",row,f"{m['exchange']} {m['pair']} · {'거래대상' if m.get('market_role') == 'base' else '거래기준'} 티커 후보 · 네트워크 연결 정보가 없어 블록 감시 불가"))
            self.last_market_sync=time.monotonic()
        except Exception as exc:
            self.events.put(("info",None,f"거래소 상장목록 조회 실패: {str(exc)[:160]}"))
    def sync_upbit_wallet_status(self):
        access_key=keyring.get_password("ChainPulse", "upbit_access_key")
        secret_key=keyring.get_password("ChainPulse", "upbit_secret_key")
        if not access_key or not secret_key:
            if not self.upbit_credentials_notice:
                self.events.put(("info",None,"업비트 전체 입출금 네트워크 대조는 아직 시작되지 않았습니다 · '업비트 API 설정'에서 읽기 전용 키를 등록하면 실제 네트워크 목록과 미연결 항목을 확인합니다 · 키가 없어도 외부 RPC 블록 감시는 계속됩니다"))
                self.upbit_credentials_notice=True
            return
        self.upbit_credentials_notice=False
        try:
            token=create_upbit_token(access_key, secret_key)
            response=self.client.get(
                "https://api.upbit.com/v1/status/wallet",
                headers={"Authorization": f"Bearer {token}", "Accept":"application/json"},
                timeout=12.0,
            )
            response.raise_for_status()
            entries=parse_upbit_wallet_status(response.json())
            for item in entries:
                key=f"upbit-{item['currency']}-{item['net_type']}"
                row={"chain_id":key,"name":f"{item['currency']} · {item['network_name']}","ticker":item["currency"]}
                matched=resolve_exchange_network(item,self.chains)
                mapping=(f"RPC 감시 연결: {matched['name']}" if matched else "RPC 감시 미연결: 등록된 체인 설정 없음")
                with self.tip_lock:
                    rpc_tip=self.latest_rpc_tips.get(matched["chain_id"]) if matched else None
                height_note=compare_exchange_rpc_height(item,rpc_tip)
                detail=(f"업비트 공식 상태 · 네트워크 {item['net_type']} · 입출금 {item['wallet_state']} · "
                        f"블록 {item['block_state'] or '정보 없음'} · 높이 {item['block_height'] if item['block_height'] is not None else '정보 없음'} · "
                        f"마지막 갱신 {item['block_updated_at'] or '정보 없음'} · 경과 {item['block_elapsed_minutes'] if item['block_elapsed_minutes'] is not None else '정보 없음'}분 · {mapping}" +
                        (f" · {height_note}" if height_note else ""))
                if is_exchange_status_warning(item) or height_note:
                    reason=("거래소 측 경고이며 실제 체인 중단 확정은 아님" if is_exchange_status_warning(item) else "외부 RPC와의 비교 참고 경고")
                    self.events.put(("exchange_warning",row,detail+" · "+reason))
                else:
                    self.events.put(("exchange_status",row,detail))
            coverage=summarize_wallet_network_coverage(entries,self.chains)
            self.events.put(("info",None,f"업비트 공식 지갑 상태 {coverage['total']}개 네트워크 · RPC 연결 {len(coverage['mapped'])}개 · 미연결 {len(coverage['unmapped'])}개"))
            for item in coverage["unmapped"]:
                row={"chain_id":f"upbit-unmapped-{item['currency']}-{item['net_type']}",
                     "name":f"{item['currency']} · {item['net_type']}","ticker":item["currency"]}
                self.events.put(("unmapped",row,"업비트 공식 입출금 네트워크는 확인됐지만 ChainPulse RPC 설정에 연결되지 않음 · 자동 추정 금지"))
        except Exception as exc:
            self.events.put(("info",None,f"업비트 공식 상태 조회 실패: {str(exc)[:180]} · 외부 RPC 감시는 계속"))

    def sync_bithumb_wallet_status(self):
        try:
            network_catalog={}
            try:
                catalog_response=self.client.get(
                    "https://api.bithumb.com/public/network-info",
                    headers={"Accept":"application/json"},
                    timeout=10.0,
                )
                catalog_response.raise_for_status()
                network_catalog=parse_bithumb_public_network_catalog(catalog_response.json())
            except Exception as catalog_exc:
                self.events.put(("info",None,f"빗썸 네트워크 이름 목록 조회 실패: {str(catalog_exc)[:120]} · 식별자 원문으로 계속 표시"))
            response=self.client.get(
                "https://api.bithumb.com/public/assetsstatus/multichain/ALL",
                headers={"Accept":"application/json"},
                timeout=12.0,
            )
            response.raise_for_status()
            entries=parse_bithumb_public_multichain_status(response.json(),network_catalog)
            coverage=summarize_wallet_network_coverage(entries,self.chains)
            self.events.put(("info",None,f"빗썸 공개 멀티체인 상태 {coverage['total']}개 자산·네트워크 조합 · RPC 연결 {len(coverage['mapped'])}개 · 미연결 {len(coverage['unmapped'])}개"))
            for item in coverage["unmapped"]:
                row={"chain_id":f"bithumb-unmapped-{item['currency']}-{item['net_type']}",
                     "name":f"{item['currency']} · {item['network_name']}","ticker":item["currency"]}
                self.events.put(("unmapped",row,f"빗썸 공개 API 네트워크 {item['network_name']}({item['net_type']})는 확인됐지만 ChainPulse RPC 설정에 연결되지 않음 · 자동 추정 금지"))
            for item in entries:
                row={"chain_id":f"bithumb-{item['currency']}-{item['net_type']}",
                     "name":f"{item['currency']} · {item['network_name']}","ticker":item["currency"]}
                matched=resolve_exchange_network(item,self.chains)
                mapping=(f"RPC 감시 연결: {matched['name']}" if matched else "RPC 감시 미연결: 등록된 체인 설정 없음")
                deposit={1:"가능",0:"중단"}.get(item["deposit_status"],"정보 없음")
                withdrawal={1:"가능",0:"중단"}.get(item["withdrawal_status"],"정보 없음")
                detail=(f"빗썸 공개 멀티체인 API · 네트워크 {item['network_name']}({item['net_type']}) · 입금 {deposit} · 출금 {withdrawal} · {mapping}")
                if is_exchange_status_warning(item):
                    self.events.put(("exchange_warning",row,detail+" · 거래소 입출금 경고이며 실제 체인 중단 확정은 아님"))
                else:
                    self.events.put(("exchange_status",row,detail))
            self.events.put(("info",None,f"빗썸 공개 멀티체인 상태 {len(entries)}개 네트워크 갱신 완료"))
        except Exception as exc:
            self.events.put(("info",None,f"빗썸 공개 멀티체인 상태 조회 실패: {str(exc)[:180]} · 외부 RPC 감시는 계속"))

    def run(self):
        self.events.put(("info",None,f"등록된 {len(self.chains)}개 네트워크 감시 시작"))
        with ThreadPoolExecutor(max_workers=12) as pool, ThreadPoolExecutor(max_workers=2) as status_pool:
            while not self.stop.is_set():
                started=time.monotonic()
                if time.monotonic()-self.last_market_sync >= MARKET_REFRESH_SECONDS:
                    self.sync_markets()
                # Exchange status requests run separately so slow authenticated APIs
                # never block the 10-second chain RPC polling loop.
                if time.monotonic()-self.last_upbit_sync >= 60:
                    self.last_upbit_sync=time.monotonic()
                    status_pool.submit(self.sync_upbit_wallet_status)
                if time.monotonic()-self.last_bithumb_sync >= 60:
                    self.last_bithumb_sync=time.monotonic()
                    status_pool.submit(self.sync_bithumb_wallet_status)
                futures=[pool.submit(read_chain,self.client,c) for c in self.chains]
                for future in as_completed(futures):
                    if self.stop.is_set(): break
                    try: c,good,errors=future.result()
                    except Exception as exc:
                        self.events.put(("info",None,f"감시 작업 오류: {str(exc)[:120]}")); continue
                    if not good:
                        with self.tip_lock:
                            self.latest_rpc_tips.pop(c["chain_id"], None)
                        # A monitoring/API outage is not evidence that the chain stopped.
                        # Restart the no-new-block timer after the next successful observation.
                        previous=self.state.get(c["chain_id"])
                        if previous is not None:
                            previous["changed"]=time.monotonic()
                            previous["stalls"]=0
                        self.events.put(("error",c,"RPC 응답 실패: "+(errors[0] if errors else "알 수 없는 오류")+" · 연결 복구 후 다시 판정"))
                        continue
                    height, agreeing = rpc_consensus(good)
                    metric_label = c.get("progress_label", "높이")
                    now=time.monotonic(); key=c["chain_id"]
                    if len(good) >= 2 and agreeing < 2:
                        with self.tip_lock:
                            self.latest_rpc_tips.pop(c["chain_id"], None)
                        # Conflicting providers are not evidence of a chain halt.
                        previous=self.state.get(key)
                        if previous is not None:
                            previous["changed"]=now
                            previous["stalls"]=0
                            previous["halt"]=False
                        self.events.put(("warn",c,f"RPC {metric_label} 불일치 · 응답 {good} · 중단 판정 보류"))
                        continue
                    if len(good) >= 2 and agreeing >= 2:
                        with self.tip_lock:
                            self.latest_rpc_tips[key]={"height":height,"agreeing":agreeing,"observed_at":now}
                    else:
                        with self.tip_lock:
                            self.latest_rpc_tips.pop(key, None)
                    if is_expected_terminal_state(c, height):
                        self.state[key]={"height":height,"changed":now,"stalls":0,"halt":False}
                        self.events.put(("expected_frozen",c,f"예정된 네트워크 동결 확인 · 최종 높이 {height:,} · 중단 경보 제외"))
                        continue
                    s=self.state.setdefault(key,{"height":height,"changed":now,"stalls":0,"halt":False})
                    if height>s["height"]:
                        was=s["halt"]; downtime=now-s["changed"]
                        s.update(height=height,changed=now,stalls=0,halt=False)
                        if was: self.emit("복구",c,f"{metric_label} 갱신: {height:,} / 관측 중단 {downtime:.0f}초")
                        self.events.put(("ok",c,f"정상 · {metric_label} {height:,} · RPC {len(good)}/{len(c.get('rpc_endpoints',[]))}"))
                    elif height<s["height"]:
                        s.update(height=height,changed=now,stalls=0,halt=False)
                        self.events.put(("warn",c,f"{metric_label} 역행 감지 · 재확인 필요 ({height:,})"))
                    else:
                        s["stalls"]+=1; elapsed=now-s["changed"]
                        threshold=max(float(c.get("avg_block_time",5))*float(c.get("stall_multiplier",3)),float(c.get("minimum_stall_seconds",60)))
                        if elapsed>=threshold and s["stalls"]>=3 and not s["halt"]:
                            s["halt"]=True
                            confidence="복수 RPC 높이 일치" if len(good)>=2 and agreeing>=2 else "단일 RPC만 응답 — 체인 중단 미확정, 공급자 장애 가능성 있음"
                            self.emit("중단 의심",c,f"{metric_label} {height:,} 변화 없음 {elapsed:.0f}초 · {confidence}")
                            self.events.put(("halt",c,f"중단 의심 · {elapsed:.0f}초 · {confidence}"))
                        elif s["halt"]:
                            self.events.put(("halt",c,f"중단 의심 지속 · {elapsed:.0f}초 · {metric_label} {height:,}"))
                        else:
                            self.events.put(("warn",c,f"새 진행 지표 대기 · {elapsed:.0f}초 · {metric_label} {height:,}"))
                self.stop.wait(max(1,POLL_SECONDS-(time.monotonic()-started)))
        self.client.close()
        self.events.put(("info",None,"감시가 중지되었습니다."))

class App:
    def __init__(self, root):
        self.root=root; root.title("ChainPulse · 블록 생성 감시"); root.geometry("1080x660")
        self.events=queue.Queue(); self.stop=threading.Event(); self.monitor=None
        self.rows={}; self.last_alert={}; self.alert_windows={}
        top=ttk.Frame(root,padding=10); top.pack(fill="x")
        ttk.Label(top,text="업비트·빗썸 상장 코인 블록 생성 감시",font=("맑은 고딕",14,"bold")).pack(side="left")
        ttk.Button(top,text="업비트 API 설정",command=self.upbit_settings).pack(side="right",padx=4)
        ttk.Button(top,text="Hedera API 설정",command=self.hedera_settings).pack(side="right",padx=4)
        ttk.Button(top,text="Luniverse 설정",command=self.luniverse_settings).pack(side="right",padx=4)
        ttk.Button(top,text="Sui API 설정",command=self.sui_settings).pack(side="right",padx=4)
        self.start_btn=ttk.Button(top,text="감시 시작",command=self.start); self.start_btn.pack(side="right",padx=4)
        self.stop_btn=ttk.Button(top,text="감시 중지",command=self.pause,state="disabled"); self.stop_btn.pack(side="right",padx=4)
        self.summary=ttk.Label(root,text="시작을 누르면 감시를 시작합니다.",padding=(10,0)); self.summary.pack(anchor="w")
        cols=("chain","ticker","status","detail")
        self.tree=ttk.Treeview(root,columns=cols,show="headings",height=24)
        for col,title,width in [("chain","네트워크 / 자산",230),("ticker","티커",100),("status","상태",130),("detail","상세 정보",590)]:
            self.tree.heading(col,text=title); self.tree.column(col,width=width,anchor="w")
        self.tree.pack(fill="both",expand=True,padx=10,pady=10)
        self.tree.tag_configure("halt",foreground="#b00020"); self.tree.tag_configure("ok",foreground="#167c3a")
        self.tree.tag_configure("unmapped",foreground="#9a5b00")
        self.tree.tag_configure("exchange_warning",foreground="#b05a00")
        self.tree.tag_configure("candidate",foreground="#8a6d00")
        ttk.Label(root,text=f"10초 간격 조회 · 거래소 목록 15분마다 갱신 · 기록: {LOGFILE}",padding=8).pack(anchor="w")
        self.root.after(300,self.drain); self.root.protocol("WM_DELETE_WINDOW",self.close)
    def upbit_settings(self):
        win=tk.Toplevel(self.root); win.title("업비트 공식 상태 API 설정"); win.geometry("520x300")
        win.transient(self.root); win.grab_set()
        ttk.Label(win,text="업비트 API 키 (선택 사항)",font=("맑은 고딕",12,"bold")).pack(anchor="w",padx=16,pady=(16,8))
        ttk.Label(win,text="읽기 전용으로 지갑/블록 상태만 조회합니다. API 키는 Windows 자격 증명 관리자에 저장됩니다.\n업비트 공식 문서상 이 서비스 상태 조회는 별도 권한 그룹 없이 제공되며, 호출 IP 등록이 필요합니다. 프로그램은 매매·출금 API를 호출하지 않습니다. 채팅이나 GitHub에는 입력하지 마세요.",wraplength=480).pack(anchor="w",padx=16,pady=4)
        access=tk.StringVar(value=keyring.get_password("ChainPulse","upbit_access_key") or "")
        secret=tk.StringVar(value=keyring.get_password("ChainPulse","upbit_secret_key") or "")
        frame=ttk.Frame(win,padding=16); frame.pack(fill="x")
        ttk.Label(frame,text="Access Key").grid(row=0,column=0,sticky="w",pady=5)
        ttk.Entry(frame,textvariable=access,width=48).grid(row=0,column=1,sticky="ew",pady=5)
        ttk.Label(frame,text="Secret Key").grid(row=1,column=0,sticky="w",pady=5)
        ttk.Entry(frame,textvariable=secret,width=48,show="*").grid(row=1,column=1,sticky="ew",pady=5)
        frame.columnconfigure(1,weight=1)
        def save():
            a=access.get().strip(); s=secret.get().strip()
            try:
                if a and s:
                    keyring.set_password("ChainPulse","upbit_access_key",a)
                    keyring.set_password("ChainPulse","upbit_secret_key",s)
                    messagebox.showinfo("저장 완료","업비트 API 키를 Windows 자격 증명 관리자에 저장했습니다.\n감시 시작 후 1분 간격으로 공식 상태를 조회합니다.",parent=win)
                elif not a and not s:
                    for name in ("upbit_access_key","upbit_secret_key"):
                        try: keyring.delete_password("ChainPulse",name)
                        except keyring.errors.PasswordDeleteError: pass
                    messagebox.showinfo("삭제 완료","저장된 업비트 API 키를 삭제했습니다.",parent=win)
                else:
                    messagebox.showwarning("입력 확인","Access Key와 Secret Key를 모두 입력하거나 모두 비워 주세요.",parent=win); return
            except Exception as exc:
                messagebox.showerror("저장 실패",f"Windows 자격 증명 관리자에 저장하지 못했습니다.\n{exc}",parent=win); return
            win.destroy()
        buttons=ttk.Frame(win,padding=(16,0)); buttons.pack(fill="x")
        ttk.Button(buttons,text="저장",command=save).pack(side="right",padx=4)
        ttk.Button(buttons,text="닫기",command=win.destroy).pack(side="right",padx=4)

    def luniverse_settings(self):
        win=tk.Toplevel(self.root); win.title("Luniverse LUK 네트워크 설정"); win.geometry("590x300")
        win.transient(self.root); win.grab_set()
        ttk.Label(win,text="Luniverse Environment ID",font=("맑은 고딕",12,"bold")).pack(anchor="w",padx=16,pady=(16,8))
        ttk.Label(win,text="빗썸 LUK 네트워크는 사용자별 Environment ID가 필요합니다. Luniverse Console에서 Mainnet Node의 Dashboard를 열고 RPC URL 끝부분의 Environment ID만 입력하세요. 전체 RPC URL을 붙여넣지 마세요. 입력값은 Windows 자격 증명 관리자에만 저장됩니다.",wraplength=550).pack(anchor="w",padx=16,pady=4)
        environment_id=tk.StringVar(value=keyring.get_password("ChainPulse","luniverse_environment_id") or "")
        frame=ttk.Frame(win,padding=16); frame.pack(fill="x")
        ttk.Label(frame,text="Environment ID").grid(row=0,column=0,sticky="w",pady=5)
        ttk.Entry(frame,textvariable=environment_id,width=54,show="*").grid(row=0,column=1,sticky="ew",pady=5)
        frame.columnconfigure(1,weight=1)
        def save():
            value=environment_id.get().strip()
            try:
                if value:
                    if len(value)>128 or not all(ch.isalnum() or ch in "-_" for ch in value):
                        messagebox.showwarning("입력 확인","Environment ID 형식을 확인해 주세요.",parent=win); return
                    keyring.set_password("ChainPulse","luniverse_environment_id",value)
                    messagebox.showinfo("저장 완료","Luniverse Environment ID를 Windows 자격 증명 관리자에 저장했습니다. 감시를 중지했다가 다시 시작하면 LUK 감시에 적용됩니다.",parent=win)
                else:
                    try: keyring.delete_password("ChainPulse","luniverse_environment_id")
                    except keyring.errors.PasswordDeleteError: pass
                    messagebox.showinfo("삭제 완료","저장된 Luniverse Environment ID를 삭제했습니다. LUK 감시는 연결 정보가 설정될 때까지 보류됩니다.",parent=win)
            except Exception as exc:
                messagebox.showerror("저장 실패",f"Windows 자격 증명 관리자에 저장하지 못했습니다.\\n{exc}",parent=win); return
            win.destroy()
        buttons=ttk.Frame(win,padding=(16,0)); buttons.pack(fill="x")
        ttk.Button(buttons,text="저장",command=save).pack(side="right",padx=4)
        ttk.Button(buttons,text="닫기",command=win.destroy).pack(side="right",padx=4)
    def sui_settings(self):
        win=tk.Toplevel(self.root); win.title("Sui 보조 RPC 설정"); win.geometry("570x285")
        win.transient(self.root); win.grab_set()
        ttk.Label(win,text="Ankr Sui GraphQL API 키 (선택 사항)",font=("맑은 고딕",12,"bold")).pack(anchor="w",padx=16,pady=(16,8))
        ttk.Label(win,text="Ankr는 Sui 메인넷 GraphQL 보조 RPC를 제공합니다. API 키는 Windows 자격 증명 관리자에 저장되며 설정 파일이나 GitHub에 기록되지 않습니다. 키가 없어도 Sui 공개 RPC 감시는 계속됩니다. 발급 및 요금제 확인: https://www.ankr.com/rpc/",wraplength=530).pack(anchor="w",padx=16,pady=4)
        api_key=tk.StringVar(value=keyring.get_password("ChainPulse","ankr_sui_graphql_key") or "")
        frame=ttk.Frame(win,padding=16); frame.pack(fill="x")
        ttk.Label(frame,text="Ankr API Key").grid(row=0,column=0,sticky="w",pady=5)
        ttk.Entry(frame,textvariable=api_key,width=54,show="*").grid(row=0,column=1,sticky="ew",pady=5)
        frame.columnconfigure(1,weight=1)
        def save():
            value=api_key.get().strip()
            try:
                if value:
                    keyring.set_password("ChainPulse","ankr_sui_graphql_key",value)
                    messagebox.showinfo("저장 완료","Ankr Sui API 키를 Windows 자격 증명 관리자에 저장했습니다. 감시를 다시 시작하면 Sui 보조 RPC로 사용합니다.",parent=win)
                else:
                    try: keyring.delete_password("ChainPulse","ankr_sui_graphql_key")
                    except keyring.errors.PasswordDeleteError: pass
                    messagebox.showinfo("삭제 완료","Ankr Sui API 키를 삭제했습니다. Sui 공개 RPC만 사용합니다.",parent=win)
            except Exception as exc:
                messagebox.showerror("저장 실패",f"Windows 자격 증명 관리자에 저장하지 못했습니다.\\n{exc}",parent=win); return
            win.destroy()
        buttons=ttk.Frame(win,padding=(16,0)); buttons.pack(fill="x")
        ttk.Button(buttons,text="저장",command=save).pack(side="right",padx=4)
        ttk.Button(buttons,text="닫기",command=win.destroy).pack(side="right",padx=4)

    def hedera_settings(self):
        win=tk.Toplevel(self.root); win.title("Hedera 보조 RPC 설정"); win.geometry("560x260")
        win.transient(self.root); win.grab_set()
        ttk.Label(win,text="Hgraph API 키 (선택 사항)",font=("맑은 고딕",12,"bold")).pack(anchor="w",padx=16,pady=(16,8))
        ttk.Label(win,text="Hgraph는 Hedera와 별도로 운영되는 미러 노드 제공자입니다. 키를 입력하면 기존 Hedera 공개 미러 노드와 함께 비교 감시합니다. API 키는 Windows 자격 증명 관리자에만 저장되며 GitHub나 설정 파일에는 기록되지 않습니다. 발급: https://app.hgraph.com/keys/new?name=ChainPulse",wraplength=520).pack(anchor="w",padx=16,pady=4)
        api_key=tk.StringVar(value=keyring.get_password("ChainPulse","hgraph_api_key") or "")
        frame=ttk.Frame(win,padding=16); frame.pack(fill="x")
        ttk.Label(frame,text="Hgraph API Key").grid(row=0,column=0,sticky="w",pady=5)
        ttk.Entry(frame,textvariable=api_key,width=54,show="*").grid(row=0,column=1,sticky="ew",pady=5)
        frame.columnconfigure(1,weight=1)
        def save():
            value=api_key.get().strip()
            try:
                if value:
                    keyring.set_password("ChainPulse","hgraph_api_key",value)
                    messagebox.showinfo("저장 완료","Hgraph API 키를 Windows 자격 증명 관리자에 저장했습니다. 감시를 다시 시작하면 Hedera 보조 RPC로 사용합니다.",parent=win)
                else:
                    try: keyring.delete_password("ChainPulse","hgraph_api_key")
                    except keyring.errors.PasswordDeleteError: pass
                    messagebox.showinfo("삭제 완료","저장된 Hgraph API 키를 삭제했습니다. Hedera 공식 공개 RPC만 사용합니다.",parent=win)
            except Exception as exc:
                messagebox.showerror("저장 실패",f"Windows 자격 증명 관리자에 저장하지 못했습니다.\\n{exc}",parent=win); return
            win.destroy()
        buttons=ttk.Frame(win,padding=(16,0)); buttons.pack(fill="x")
        ttk.Button(buttons,text="저장",command=save).pack(side="right",padx=4)
        ttk.Button(buttons,text="닫기",command=win.destroy).pack(side="right",padx=4)


    def start(self):
        if self.monitor and self.monitor.is_alive(): return
        self.stop.clear(); self.monitor=Monitor(self.events,self.stop); self.monitor.start()
        self.start_btn.configure(state="disabled"); self.stop_btn.configure(state="normal")
    def pause(self):
        self.stop.set(); self.start_btn.configure(state="normal"); self.stop_btn.configure(state="disabled")
    def show_halt_window(self,c,detail,title="블록 생성 중단 의심",footer="RPC 제공자 장애 가능성도 있습니다."):
        key=c["chain_id"]
        win=self.alert_windows.get(key)
        if win is not None and win.winfo_exists():
            win.title(title)
            for child in win.winfo_children():
                if isinstance(child,ttk.Label):
                    child.configure(text=f"{c['name']} ({c['ticker']})\n{detail}\n\n{footer}")
            win.deiconify()
            win.lift()
            win.attributes("-topmost",True)
            return
        win=tk.Toplevel(self.root)
        win.title(title)
        win.attributes("-topmost",True)
        win.geometry("460x210")
        ttk.Label(win,text=f"{c['name']} ({c['ticker']})",font=("맑은 고딕",12,"bold")).pack(padx=16,pady=(16,6))
        ttk.Label(win,text=f"{detail}\n\n{footer}",wraplength=420).pack(padx=16,pady=6)
        ttk.Button(win,text="확인 (감시는 계속)",command=win.withdraw).pack(pady=10)
        self.alert_windows[key]=win

    def close_halt_window(self,key):
        win=self.alert_windows.pop(key,None)
        if win is not None:
            try:
                if win.winfo_exists(): win.destroy()
            except tk.TclError:
                pass
    def drain(self):
        try:
            while True:
                kind,c,detail=self.events.get_nowait()
                if c:
                    key=c["chain_id"]
                    status={"ok":"정상","halt":"중단 의심","error":"연결 오류","warn":"확인 중","unmapped":"네트워크 미매핑","candidate":"티커 일치 후보","exchange_status":"거래소 공식 상태","exchange_warning":"거래소 경고","expected_frozen":"예정된 동결"}.get(kind,kind)
                    values=(c["name"],c["ticker"],status,detail)
                    tag=kind if kind in ("ok","halt","unmapped","candidate","exchange_warning","expected_frozen") else ""
                    if key in self.rows: self.tree.item(self.rows[key],values=values,tags=(tag,))
                    else: self.rows[key]=self.tree.insert("","end",values=values,tags=(tag,))
                else: self.summary.configure(text=detail)
                if kind in ("halt","exchange_warning") and c:
                    now=time.time()
                    interval=30 if kind=="halt" else 60
                    if now-self.last_alert.get(c["chain_id"],0)>=interval:
                        self.last_alert[c["chain_id"]]=now
                        try:
                            import winsound
                            winsound.MessageBeep(winsound.MB_ICONHAND)
                        except Exception:
                            self.root.bell()
                        if kind=="halt":
                            self.show_halt_window(c,detail)
                        else:
                            self.show_halt_window(
                                c,detail,
                                title="거래소 네트워크 경고",
                                footer="거래소의 입출금/블록 상태 경고입니다. 실제 체인 중단 여부는 외부 RPC로 교차 확인하세요."
                            )
                elif kind=="exchange_status" and c:
                    self.close_halt_window(c["chain_id"])
                elif kind=="복구" and c:
                    self.close_halt_window(c["chain_id"])
                    try:
                        import winsound
                        winsound.MessageBeep(winsound.MB_OK)
                    except Exception:
                        self.root.bell()
                    messagebox.showinfo("블록 생성 복구",f"{c['name']} ({c['ticker']})\n{detail}")
        except queue.Empty: pass
        self.root.after(300,self.drain)
    def close(self):
        self.stop.set(); self.root.destroy()

if __name__=="__main__":
    logging.basicConfig(level=logging.INFO)
    root=tk.Tk(); App(root); root.mainloop()

# CI trigger: validate the Bittensor 92-network adapter and live RPC.
