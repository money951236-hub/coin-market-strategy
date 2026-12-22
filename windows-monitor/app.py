from __future__ import annotations
import csv, json, os, queue, threading, time, logging, uuid, re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from math import ceil, isfinite
from pathlib import Path
import tkinter as tk
import webbrowser
from urllib.parse import urlparse
from tkinter import ttk, messagebox, filedialog
import httpx
import keyring
import jwt
from upbit_public_status import fetch_upbit_public_wallet_status
from exchange_notice_monitor import ExchangeNoticeMonitor

APP_DIR = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "ChainPulse"
APP_DIR.mkdir(parents=True, exist_ok=True)
BASE = Path(getattr(__import__("sys"), "_MEIPASS", Path(__file__).parent))
CONFIG = BASE / "chains.json"
LOGFILE = APP_DIR / "events.csv"
MARKET_SNAPSHOT_FILE = APP_DIR / "market_snapshots.json"
CHAIN_HEIGHTS_FILE = APP_DIR / "last_chain_heights.json"
MANUAL_NETWORK_REVIEWS_FILE = APP_DIR / "manual_network_reviews.json"
UNMAPPED_NETWORK_SNAPSHOTS_FILE = APP_DIR / "unmapped_network_snapshots.json"
NOTICE_CONFIRMED_DELISTINGS_FILE = APP_DIR / "notice_confirmed_delistings.json"
UPBIT_NETWORK_PAIR_SNAPSHOT_FILE = APP_DIR / "upbit_network_pairs.json"
POLL_SECONDS = 10
UPBIT_PUBLIC_REFRESH_SECONDS = 300
STALL_THRESHOLD_SECONDS = 600
MARKET_REFRESH_SECONDS = 900
TIMEOUT = 4.5

EXCHANGE_WALLET_STATUS_ENDPOINTS = {
    "Upbit": "https://api.upbit.com/v1/status/wallet",
    "Bithumb": "https://api.bithumb.com/v1/status/wallet",
}


def build_exchange_readonly_token(exchange, access_key, secret_key, nonce=None, timestamp_ms=None):
    """Build a read-only wallet-status JWT; never signs or sends trading requests."""
    if exchange not in EXCHANGE_WALLET_STATUS_ENDPOINTS:
        raise ValueError(f"Unsupported exchange: {exchange}")
    if not access_key or not secret_key:
        raise ValueError("Both API access key and secret key are required")
    payload = {"access_key": access_key, "nonce": nonce or str(uuid.uuid4())}
    if exchange == "Bithumb":
        payload["timestamp"] = int(timestamp_ms if timestamp_ms is not None else time.time() * 1000)
    algorithm = "HS512" if exchange == "Upbit" else "HS256"
    return jwt.encode(payload, secret_key, algorithm=algorithm)


def parse_nonnegative_integer(value, *, allow_grouped=False):
    """Accept exact non-negative integers; never truncate floats or strip arbitrary text."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if not isinstance(value, str):
        return None
    text = value.strip()
    pattern = r"(?:0|[1-9]\d*)"
    if allow_grouped:
        pattern = r"(?:0|[1-9]\d*|[1-9]\d{0,2}(?:,\d{3})+)"
    if not re.fullmatch(pattern, text):
        return None
    return int(text.replace(",", ""))


def require_nonnegative_integer(value, *, field="RPC value"):
    """Reject fractional, boolean, negative, and malformed values instead of truncating."""
    parsed = parse_nonnegative_integer(value)
    if parsed is None:
        raise ValueError(f"{field} is not an exact non-negative integer: {value!r}")
    return parsed


def require_rpc_integer(value, *, field="RPC value"):
    """Parse a strict decimal integer or a complete 0x-prefixed hexadecimal integer."""
    if isinstance(value, str) and value.startswith("0x"):
        if not re.fullmatch(r"0x[0-9a-fA-F]+", value):
            raise ValueError(f"{field} is not a valid hexadecimal integer: {value!r}")
        return int(value[2:], 16)
    return require_nonnegative_integer(value, field=field)


def validate_exchange_wallet_status(payload):
    """Validate documented per-currency network/block-status rows without guessing."""
    if not isinstance(payload, list):
        raise ValueError("Wallet status response must be a list")
    rows = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        currency = str(item.get("currency") or "").strip().upper()
        net_type = str(item.get("net_type") or "").strip()
        if not currency or not net_type:
            continue
        height = parse_nonnegative_integer(item.get("block_height"), allow_grouped=True)
        elapsed = parse_nonnegative_integer(item.get("block_elapsed_minutes"))
        rows.append({
            "currency": currency,
            "net_type": net_type,
            "network_name": str(item.get("network_name") or ""),
            "block_state": str(item.get("block_state") or "unknown").lower(),
            "block_height": height,
            "block_updated_at": item.get("block_updated_at"),
            "block_elapsed_minutes": elapsed,
            "wallet_state": str(item.get("wallet_state") or "unknown").lower(),
        })
    return rows


def fetch_exchange_wallet_status(client, exchange, access_key, secret_key):
    """Fetch exchange-reported network status using read-only wallet-status endpoint."""
    token = build_exchange_readonly_token(exchange, access_key, secret_key)
    response = client.get(
        EXCHANGE_WALLET_STATUS_ENDPOINTS[exchange],
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    response.raise_for_status()
    return validate_exchange_wallet_status(response.json())


def summarize_exchange_network_status(exchange, rows, chains):
    """Group asset rows by the exchange's exact network type; preserve multi-network assets."""
    groups = {}
    for row in rows:
        net_type = row["net_type"]
        group = groups.setdefault(net_type, {
            "exchange": exchange, "net_type": net_type,
            "network_name": row.get("network_name") or net_type,
            "currencies": set(), "block_states": set(),
            "heights": set(), "elapsed_minutes": [],
        })
        group["currencies"].add(row["currency"])
        group["block_states"].add(row.get("block_state", "unknown"))
        if row.get("block_height") is not None:
            group["heights"].add(row["block_height"])
        if row.get("block_elapsed_minutes") is not None:
            group["elapsed_minutes"].append(row["block_elapsed_minutes"])
    by_chain = {c.get("chain_id"): c for c in chains}
    for group in groups.values():
        chain = resolve_exchange_network({"net_type": group["net_type"]}, chains)
        elapsed = max(group["elapsed_minutes"], default=None)
        group["chain_id"] = chain.get("chain_id") if chain else None
        group["threshold_minutes"] = max(10, int(stall_threshold_seconds(chain) / 60 + 0.999)) if chain else 10
        group["elapsed_minutes_max"] = elapsed
        group["currencies"] = sorted(group["currencies"])
        group["heights"] = sorted(group["heights"])
        states = group["block_states"]
        group["status"] = ("inactive" if "inactive" in states else
                           "delayed" if "delayed" in states else
                           "normal" if "normal" in states else "unknown")
        group["alert"] = group["status"] == "inactive" or (
            group["status"] == "delayed" and elapsed is not None
            and elapsed >= group["threshold_minutes"]
        )
    return sorted(groups.values(), key=lambda x: x["net_type"])


def configured_block_explorer_url(chain):
    """Return only an explicitly curated HTTPS block-explorer URL; never guess from RPC."""
    raw = str(chain.get("explorer_url") or "").strip()
    parsed = urlparse(raw)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        return None
    return raw

def is_expected_terminal_state(chain, height):
    """True only when exact, valid heights reach the documented final block height."""
    terminal_height = chain.get("terminal_height")
    if terminal_height is None:
        return False
    try:
        observed = require_rpc_integer(height, field="observed block height")
        terminal = require_rpc_integer(terminal_height, field="configured terminal height")
    except (TypeError, ValueError):
        return False
    return observed >= terminal


def parse_retry_after_seconds(value, now=None):
    """Parse Retry-After as delta-seconds or an HTTP date."""
    raw = str(value or "").strip()
    if not raw:
        return 0
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        pass
    try:
        retry_at = parsedate_to_datetime(raw)
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        current = now or datetime.now(timezone.utc)
        if current.tzinfo is None:
            current = current.replace(tzinfo=timezone.utc)
        return max(0, ceil((retry_at - current).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return 0


def canton_grofty_status(client):
    """Return independent Canton Scan ingestion diagnostics; never chain-health evidence."""
    response = client.get("https://ccscan.grofty.cc/api/v1/status")
    response.raise_for_status()
    payload = response.json()
    coverage = payload.get("coverage") if isinstance(payload, dict) else None
    if not isinstance(coverage, dict):
        raise ValueError("Grofty Scan status is missing coverage data")
    healthy = require_nonnegative_integer(payload.get("sourcesHealthy"), field="Grofty healthy source count")
    total = require_nonnegative_integer(payload.get("sourcesTotal"), field="Grofty total source count")
    lag_seconds = require_nonnegative_integer(coverage.get("lagSeconds"), field="Grofty lag seconds")
    if total <= 0 or healthy < 0 or healthy > total or lag_seconds < 0:
        raise ValueError("Grofty Scan status fields are outside expected ranges")
    coverage_label = "데이터 커버리지 완전" if coverage.get("complete") is True else "데이터 커버리지 미완전"
    return (
        f"Grofty Scan 보조 지표: 인덱서 {healthy}/{total} 정상 · "
        f"네트워크 대비 지연 {lag_seconds}초 · {coverage_label} "
        "(체인 중단 판정에는 사용하지 않음)"
    )


def stall_threshold_seconds(chain):
    """Use safe finite timing metadata and never let malformed values break monitoring."""
    def finite_setting(value, default):
        if value is None:
            return default
        if isinstance(value, bool):
            return default
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return default
        return number if isfinite(number) else default

    average = max(0.0, finite_setting(chain.get("avg_block_time", 0), 0.0))
    multiplier = max(1.0, finite_setting(chain.get("stall_multiplier", 3), 3.0))
    minimum = max(0.0, finite_setting(chain.get("minimum_stall_seconds", 60), 60.0))
    return int(max(STALL_THRESHOLD_SECONDS, average * multiplier, minimum) + 0.999999)

def activity_dependent_blocking_reason(chain):
    """Return a reason to suppress block-stall alerts when activity is required but unobserved."""
    if chain.get("activity_dependent_block_generation") and not chain.get("activity_probe_configured"):
        return "거래활동 확인 불가 · 블록 미생성만으로 중단 판정하지 않음"
    return None

def next_chain_stall_alert_stage(chain, elapsed, observations, current_stage):
    """Do not escalate block-height-only evidence for activity-dependent chains."""
    if activity_dependent_blocking_reason(chain):
        return None
    return next_stall_alert_stage(elapsed, observations, current_stage, stall_threshold_seconds(chain))


def stall_threshold_minutes(chain):
    """Return the chain-specific first-alert threshold rounded up to whole minutes."""
    return int(ceil(stall_threshold_seconds(chain) / 60))

def stall_second_threshold_minutes(chain):
    """Return the second alert threshold from twice the exact seconds, rounded up once."""
    return int(ceil((stall_threshold_seconds(chain) * 2) / 60))


# Legacy threshold invariant: elapsed >= 600 and s["stalls"] >= 3 and not s.get("alert_stage", 0) is now enforced by next_stall_alert_stage().

def claim_halt_alert_stage(displayed_stages, chain_id, stage):
    """Allow each halt-alert stage to reach the UI only once per chain recovery cycle."""
    previous = displayed_stages.get(chain_id, 0)
    if stage <= previous:
        return False
    displayed_stages[chain_id] = stage
    return True

def halt_row_tag(status):
    """Keep official incidents and active stall episodes visibly prioritized."""
    label = str(status or "")
    if label == "거래활동 확인 불가":
        return "거래활동 미확인"
    if "공식 메인넷 중단" in label:
        return "official_halt"
    if "공식 보안 사고 · 블록 재개 관측" in label:
        return "official_recovery"
    if "중단 확정" in label:
        return "halt_confirmed"
    if "중단 미확정" in label:
        return "halt_unconfirmed"
    if "중단 의심" in label:
        return "halt_suspected"
    return ""



def dashboard_column_widths(available_width):
    """Give exchange ticker labels more room without squeezing status/detail columns."""
    width = max(680, int(available_width or 0))
    network = max(145, min(210, int(width * 0.17)))
    status = max(110, min(140, int(width * 0.115)))
    ticker = max(250, min(390, int(width * 0.30)))
    detail = max(180, width - network - status - ticker)
    return {"chain": network, "ticker": ticker, "status": status, "detail": detail}


def compact_dashboard_status(status):
    """Use short labels in the narrow dashboard column; keep full status for alerts."""
    label = str(status or "")
    if "공식 메인넷 중단" in label:
        return "공식 중단"
    if "공식 보안 사고 · 블록 재개 관측" in label:
        return "공식 재개 관측"
    if "블록 생성 중단 의심" in label:
        return "중단 의심"
    if "중단 미확정" in label:
        return "지연 · 미확정"
    if "블록 생성 중단 확정" in label or "중단 확정" in label:
        return "중단 확정"
    if label == "블록 진행 확인":
        return "정상 진행"
    if label == "진행 확인 대기":
        return "확인 대기"
    if label == "RPC 연결 확인 필요":
        return "RPC 확인 필요"
    if label == "거래소 지연/비활성":
        return "거래소 지연"
    if label == "거래활동 확인 불가":
        return "거래활동 미확인"
    return label


def compact_rpc_provider_audit(chain):
    """Show a terse static provider-identity warning without implying live quorum."""
    audit = rpc_provider_audit(chain)
    if audit["endpoint_count"] < 2:
        return ""
    parts = []
    if audit["unique_provider_count"] < audit["known_provider_count"]:
        parts.append("동일 운영사 중복")
    if audit["unknown_endpoint_count"]:
        parts.append(f"운영사 미확인 {audit['unknown_endpoint_count']}")
    if audit["gateway_endpoint_count"]:
        parts.append(f"게이트웨이 제외 {audit['gateway_endpoint_count']}")
    if not parts and audit["unique_provider_count"] >= 2:
        parts.append(f"운영사 식별 {audit['unique_provider_count']}곳")
    return " · ".join(parts)


def compact_dashboard_detail(detail, max_chars=112):
    """Keep the table readable while retaining full diagnostics in logs and alert popups."""
    import re
    value = re.sub(r"\s+", " ", str(detail or "")).strip()
    for prefix in ("블록 진행 확인 · ", "초기 높이 확보 · "):
        if value.startswith(prefix):
            value = value[len(prefix):]
            break
    value = value.replace(" 변화 없음 ", " 정체 ")
    if len(value) > max_chars:
        return value[:max_chars - 1].rstrip() + "…"
    return value


def format_exchange_ticker_display(chain, all_chains, upbit_ready=True, bithumb_ready=True):
    """Show only mappings from currently validated exchange snapshots."""
    upbit_assets = set(chain.get("upbit_assets", set()) or []) if upbit_ready else set()
    bithumb_assets = set(chain.get("bithumb_assets", set()) or []) if bithumb_ready else set()
    chain_id = chain.get("chain_id")

    upbit_networks = {}
    bithumb_networks = {}
    for item in all_chains:
        item_id = item.get("chain_id")
        if upbit_ready:
            for ticker in set(item.get("upbit_assets", set()) or []):
                upbit_networks.setdefault(ticker, set()).add(item_id)
        if bithumb_ready:
            for ticker in set(item.get("bithumb_assets", set()) or []):
                bithumb_networks.setdefault(ticker, set()).add(item_id)

    labels = []
    for ticker in sorted(upbit_assets | bithumb_assets):
        on_upbit_here = ticker in upbit_assets
        on_bithumb_here = ticker in bithumb_assets
        upbit_elsewhere = any(value != chain_id for value in upbit_networks.get(ticker, set()))
        bithumb_elsewhere = any(value != chain_id for value in bithumb_networks.get(ticker, set()))

        if on_upbit_here and on_bithumb_here:
            labels.append(ticker)
        elif on_upbit_here and (upbit_elsewhere or bithumb_elsewhere):
            labels.append(f"{ticker} · 업비트")
        elif on_bithumb_here and (bithumb_elsewhere or upbit_elsewhere):
            labels.append(f"{ticker} · 빗썸")
        else:
            labels.append(ticker)
    return ", ".join(labels)


def remove_ineligible_chain_rows(tree, rows, monitored_chain_ids, eligible_chain_ids):
    """Hide rows for chains no longer in a validated exchange monitoring scope."""
    monitored = set(monitored_chain_ids)
    eligible = set(eligible_chain_ids)
    removed = []
    for chain_id, row_id in list(rows.items()):
        if chain_id in monitored and chain_id not in eligible:
            tree.delete(row_id)
            rows.pop(chain_id, None)
            removed.append(chain_id)
    return removed


def chain_row_sort_key(name, status):
    """Prioritize official incidents, then confirmed, suspected, and unconfirmed stalls."""
    label = str(status or "")
    priority = (
        0 if "공식 메인넷 중단" in label
        else 1 if "중단 확정" in label
        else 2 if "중단 의심" in label
        else 3 if "중단 미확정" in label
        else 4 if "공식 보안 사고 · 블록 재개 관측" in label
        else 5
    )
    return (priority, str(name or "").casefold())


def format_upbit_public_status_advisory(status):
    """Format Upbit wallet-page state as exchange guidance, never as chain-health proof."""
    if not isinstance(status, dict):
        return ""
    page_state = status.get("status")
    if page_state not in ("inactive", "delayed", "mixed"):
        return ""
    if page_state == "mixed":
        inactive = status.get("inactive_currencies") or []
        delayed = status.get("delayed_currencies") or []
        affected = sorted(set(inactive + delayed))
        state_label = "코인별 상태 혼합"
        affected_text = f" ({', '.join(affected)})" if affected else ""
    else:
        state_label = "비활성" if page_state == "inactive" else "지연"
        affected_text = ""
    age = status.get("elapsed_minutes_max")
    age_text = f" · 최대 {age}분 경과" if age is not None else ""
    return f" · 업비트 입출금 페이지 참고(체인 상태와 별개): {state_label}{affected_text}{age_text}"


def official_incident_info(chain):
    """Return only explicitly curated, active official incident metadata."""
    incident = chain.get("official_incident")
    if not isinstance(incident, dict) or incident.get("status") != "active":
        return None
    title = str(incident.get("title") or "").strip()
    reason = str(incident.get("reason") or "").strip()
    source = str(incident.get("source_url") or "").strip()
    parsed = urlparse(source)
    if not title or not reason or parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        return None
    return {
        "title": title,
        "reason": reason,
        "announced_at": str(incident.get("announced_at") or "").strip(),
        "source_url": source,
    }


def chain_polling_suppressed_by_official_incident(chain):
    """Do not repeatedly probe a chain while its official halt incident remains active."""
    return official_incident_info(chain) is not None


def official_incident_status_label(incident, recovery_observed=False):
    """Keep official announcement evidence separate from RPC consensus evidence."""
    if recovery_observed:
        return "공식 보안 사고 · 블록 재개 관측 (공식 해제 미확인)"
    return "공식 메인넷 중단 · 보안 사고"


def next_stall_alert_stage(elapsed_seconds, consecutive_stalls, current_stage, threshold_seconds=STALL_THRESHOLD_SECONDS):
    """Return one-time alert stages using the chain-specific stall threshold."""
    if consecutive_stalls < 3:
        return None
    first_threshold = max(STALL_THRESHOLD_SECONDS, int(threshold_seconds))
    if current_stage < 1 and elapsed_seconds >= first_threshold:
        return 1
    if current_stage < 2 and elapsed_seconds >= first_threshold * 2:
        return 2
    return None


def rpc_height(client, kind, url, headers=None, expected_chain_id=None, expected_network_id=None):
    url = url.rstrip("/")
    if kind == "kissmyhash_compat":
        response = client.get(url, params={"q": "getblockcount"})
        response.raise_for_status()
        raw_height = response.text.strip()
        if not raw_height.isdecimal():
            raise ValueError(f"KissMyHash response is not a numeric block height: {raw_height[:120]}")
        return require_nonnegative_integer(raw_height, field="RPC block height")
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
        return require_rpc_integer(height, field="QuarkChain root height")
    if kind == "evm":
        if expected_chain_id is not None:
            chain = client.post(url, json={"jsonrpc":"2.0","method":"eth_chainId","params":[],"id":1})
            chain.raise_for_status()
            payload = chain.json()
            chain_id = payload.get("result") if isinstance(payload, dict) else None
            if not isinstance(chain_id, str) or not chain_id.startswith("0x") or require_rpc_integer(chain_id, field="EVM chain ID") != require_nonnegative_integer(expected_chain_id, field="configured EVM chain ID"):
                raise ValueError(f"EVM RPC chain ID mismatch: {chain_id!r}; expected {expected_chain_id}")
        r = client.post(url, json={"jsonrpc":"2.0","method":"eth_blockNumber","params":[],"id":2 if expected_chain_id is not None else 1})
        r.raise_for_status(); return require_rpc_integer(r.json()["result"], field="EVM block height")
    if kind == "tendermint":
        r = client.get(url + "/status"); r.raise_for_status()
        payload = r.json()
        if not isinstance(payload, dict) or payload.get("error"):
            raise ValueError(f"Tendermint status response invalid: {str(payload)[:180]}")
        d = payload.get("result", payload)
        if not isinstance(d, dict):
            raise ValueError("Tendermint status result is not an object")
        node_info = d.get("node_info")
        if expected_network_id is not None:
            actual_network_id = node_info.get("network") if isinstance(node_info, dict) else None
            if str(actual_network_id or "").strip() != str(expected_network_id).strip():
                raise ValueError(
                    f"Tendermint network ID mismatch: {actual_network_id!r}; expected {expected_network_id!r}"
                )
        sync_info = d.get("sync_info")
        height = sync_info.get("latest_block_height") if isinstance(sync_info, dict) else None
        if height is None:
            raise ValueError("Tendermint status response missing sync_info.latest_block_height")
        parsed_height = require_nonnegative_integer(height, field="Tendermint block height")
        if parsed_height < 0:
            raise ValueError("Tendermint block height must be non-negative")
        return parsed_height
    if kind == "solana":
        # getBlockHeight reports finalized block height; getSlot can advance
        # through skipped slots and is not itself a produced-block count.
        r = client.post(url, json={"jsonrpc":"2.0","method":"getBlockHeight","params":[{"commitment":"finalized"}],"id":1})
        r.raise_for_status()
        payload = r.json()
        if payload.get("error") or payload.get("result") is None:
            raise ValueError(f"Solana finalized block-height response invalid: {str(payload)[:180]}")
        return require_nonnegative_integer(payload["result"], field="RPC block height")
    if kind == "sui_graphql":
        r = client.post(url, json={"query":"{ checkpoint { sequenceNumber } }"})
        r.raise_for_status()
        payload = r.json()
        if payload.get("errors"):
            raise RuntimeError(f"Sui GraphQL error: {str(payload['errors'])[:180]}")
        result = payload.get("data", {}).get("checkpoint", {}).get("sequenceNumber")
        if result is None:
            raise ValueError(f"Sui GraphQL response missing checkpoint: {str(payload)[:180]}")
        return require_nonnegative_integer(result, field="RPC block height")
    if kind == "aptos":
        base = url if url.endswith("/v1") else url + "/v1"
        r = client.get(base); r.raise_for_status(); return require_nonnegative_integer(r.json()["block_height"], field="Aptos block height")
    if kind == "tezos":
        r = client.get(url + "/chains/main/blocks/head/header"); r.raise_for_status()
        return require_nonnegative_integer(r.json()["level"], field="Tezos block level")
    if kind == "algorand":
        r = client.get(url + "/v2/status"); r.raise_for_status()
        return require_nonnegative_integer(r.json()["last-round"], field="Algorand round")
    if kind == "cardano":
        r = client.get(url + "/tip"); r.raise_for_status()
        d = r.json(); d = d[0] if isinstance(d, list) else d
        return require_nonnegative_integer(d["block_no"], field="Cardano block number")
    if kind == "substrate":
        r = client.post(url, json={"jsonrpc":"2.0","method":"chain_getHeader","params":[],"id":1})
        r.raise_for_status(); return require_rpc_integer(r.json()["result"]["number"], field="Substrate block number")
    if kind == "iota_checkpoint":
        r = client.post(url, json={"jsonrpc":"2.0","method":"iota_getLatestCheckpointSequenceNumber","params":[],"id":1})
        r.raise_for_status()
        result = r.json().get("result")
        if result is None:
            raise ValueError("IOTA response missing latest checkpoint sequence number")
        return require_nonnegative_integer(result, field="RPC block height")
    if kind == "starknet_block":
        r = client.post(url, json={"jsonrpc":"2.0","method":"starknet_blockNumber","params":[],"id":1})
        r.raise_for_status()
        result = r.json().get("result")
        if result is None:
            raise ValueError("Starknet response missing block number")
        return require_nonnegative_integer(result, field="RPC block height")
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
        return require_nonnegative_integer(seqno, field="TON masterchain sequence")
    if kind == "vechain_rest":
        r = client.get(url + "/blocks/best"); r.raise_for_status()
        payload = r.json()
        number = payload.get("number") if isinstance(payload, dict) else None
        if number is None:
            raise ValueError(f"VeChain response missing block number: {str(payload)[:180]}")
        return require_rpc_integer(number, field="VeChain block number")
    if kind == "luniverse_evm":
        chain = client.post(url, json={"jsonrpc":"2.0","method":"eth_chainId","params":[],"id":1})
        chain.raise_for_status()
        payload = chain.json()
        chain_id = payload.get("result") if isinstance(payload, dict) else None
        if chain_id is None or require_rpc_integer(chain_id, field="Luniverse chain ID") != 256:
            raise ValueError(f"Luniverse RPC chain ID mismatch: {chain_id!r}; expected 0x100")
        r = client.post(url, json={"jsonrpc":"2.0","method":"eth_blockNumber","params":[],"id":2})
        r.raise_for_status()
        result = r.json().get("result")
        if not isinstance(result, str) or not result.startswith("0x"):
            raise ValueError("Luniverse RPC response missing hexadecimal block number")
        return require_rpc_integer(result, field="Luniverse block number")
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
        return require_nonnegative_integer(value, field="RPC block height")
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
                            round_values.append(require_nonnegative_integer(value, field="Canton round"))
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
                                        heights.append(require_nonnegative_integer(point[1], field="Canton ledger height"))
                                    except (TypeError, ValueError):
                                        pass
                                elif isinstance(point, dict):
                                    collect_heights(point)
                        else:
                            try:
                                heights.append(require_nonnegative_integer(value, field="Canton ledger height"))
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
    if kind == "ardor_status":
        r = client.get(url.rstrip("/") + "/nxt", params={"requestType":"getBlockchainStatus"})
        r.raise_for_status()
        payload = r.json()
        if not isinstance(payload, dict) or payload.get("isTestnet") is True:
            raise ValueError(f"Ardor endpoint did not identify mainnet: {str(payload)[:180]}")
        number_of_blocks = payload.get("numberOfBlocks")
        if number_of_blocks is None:
            raise ValueError(f"Ardor response missing numberOfBlocks: {str(payload)[:180]}")
        return require_nonnegative_integer(number_of_blocks, field="Ardor numberOfBlocks") - 1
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
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "sia_hub_consensus":
        r = client.get(url.rstrip("/") + "/api/consensus")
        r.raise_for_status()
        payload = r.json()
        height = payload.get("height") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"SiaHub consensus response missing height: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "sia_explored_api":
        r = client.get(url.rstrip("/") + "/consensus/tip")
        r.raise_for_status()
        payload = r.json()
        index = payload.get("index", payload) if isinstance(payload, dict) else {}
        height = index.get("height") if isinstance(index, dict) else None
        if height is None:
            raise ValueError(f"Sia explored API consensus tip missing height: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "ark_public_api":
        r = client.get(url.rstrip("/") + "/blockchain", headers={"Content-Type":"application/json"})
        r.raise_for_status()
        payload = r.json()
        data = payload.get("data", {}) if isinstance(payload, dict) else {}
        block = data.get("block", {}) if isinstance(data, dict) else {}
        height = block.get("height") if isinstance(block, dict) else None
        if height is None:
            raise ValueError(f"ARK public API response missing data.block.height: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="RPC block height")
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
        return require_nonnegative_integer(height, field="RPC block height")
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
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "antelope_info":
        r = client.get(url + "/v1/chain/get_info"); r.raise_for_status()
        payload = r.json()
        height = payload.get("head_block_num") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"Antelope response missing head_block_num: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "explorer_getblockcount":
        r = client.get(url, params={"q": "getblockcount"})
        r.raise_for_status()
        value = r.text.strip()
        if not value.isdecimal():
            raise ValueError(f"Explorer response is not a non-negative block height: {value[:120]!r}")
        return require_nonnegative_integer(value, field="RPC block height")
    if kind == "bitcoin_jsonrpc":
        r = client.post(url, json={"jsonrpc":"2.0","method":"getblockcount","params":[],"id":1})
        r.raise_for_status()
        payload = r.json()
        if payload.get("error") or payload.get("result") is None:
            raise ValueError(f"Bitcoin SV RPC response missing block count: {str(payload)[:180]}")
        return require_nonnegative_integer(payload["result"], field="RPC block height")
    if kind == "bsv_chain_info":
        r = client.get(url.rstrip("/") + "/chain/info")
        r.raise_for_status()
        payload = r.json()
        height = payload.get("blocks") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"BSV chain-info response missing blocks: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="BSV mainnet block height")
    if kind == "bitcoin_esplora":
        r = client.get(url + "/blocks/tip/height"); r.raise_for_status()
        return require_nonnegative_integer(r.text.strip(), field="explorer block height")
    if kind == "dogecoin_jsonrpc":
        r = client.post(url, json={"jsonrpc":"2.0","method":"getblockcount","params":[],"id":1})
        r.raise_for_status()
        payload = r.json()
        if payload.get("error") or payload.get("result") is None:
            raise ValueError(f"Dogecoin RPC response missing block count: {str(payload)[:180]}")
        return require_nonnegative_integer(payload["result"], field="RPC block height")
    if kind == "dogecoin_blockcypher":
        r = client.get(url); r.raise_for_status()
        payload = r.json()
        height = payload.get("height") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"Dogecoin BlockCypher response missing height: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "bch_bitcore":
        r = client.get(url); r.raise_for_status()
        payload = r.json()
        height = payload.get("height") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"Bitcoin Cash Bitcore response missing height: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "bch_biggestfan":
        r = client.get(url); r.raise_for_status()
        payload = r.json()
        height = payload.get("blocks") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"Bitcoin Cash node response missing blocks: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "wax_get_info":
        r = client.get(url.rstrip("/") + "/v1/chain/get_info"); r.raise_for_status()
        payload = r.json()
        height = payload.get("head_block_num") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"WAX get_info response missing head_block_num: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "neo_jsonrpc":
        r = client.post(url, json={"jsonrpc":"2.0","method":"getblockcount","params":[],"id":1})
        r.raise_for_status()
        payload = r.json()
        if not isinstance(payload, dict) or payload.get("error") not in (None, 0) or payload.get("result") is None:
            raise ValueError(f"NEO RPC response missing successful block count: {str(payload)[:180]}")
        return require_nonnegative_integer(payload["result"], field="RPC block height")
    if kind == "arweave_info":
        r = client.get(url.rstrip("/") + "/info", headers=headers or {})
        r.raise_for_status()
        payload = r.json()
        height = payload.get("height") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"Arweave /info response missing height: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "filecoin_chain_head":
        r = client.post(url, json={"jsonrpc":"2.0","method":"Filecoin.ChainHead","params":[],"id":1}, headers=headers or {})
        r.raise_for_status()
        payload = r.json()
        result = payload.get("result") if isinstance(payload, dict) else None
        height = result.get("Height") if isinstance(result, dict) else None
        if height is None or (isinstance(payload, dict) and payload.get("error")):
            raise ValueError(f"Filecoin ChainHead response missing result.Height: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "stacks_info":
        r = client.get(url.rstrip("/") + "/v2/info", headers=headers or {})
        r.raise_for_status()
        payload = r.json()
        height = payload.get("stacks_tip_height") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"Stacks /v2/info response missing stacks_tip_height: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "multiversx_status":
        r = client.get(url); r.raise_for_status()
        payload = r.json()
        status = payload.get("data", {}).get("status", {}) if isinstance(payload, dict) else {}
        height = status.get("erd_highest_final_nonce")
        if height is None:
            raise ValueError(f"MultiversX response missing data.status.erd_highest_final_nonce: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "ckb_tip":
        r = client.post(url, json={"jsonrpc":"2.0","method":"get_tip_block_number","params":[],"id":1})
        r.raise_for_status()
        payload = r.json()
        result = payload.get("result") if isinstance(payload, dict) else None
        if result is None or (isinstance(payload, dict) and payload.get("error")):
            raise ValueError(f"CKB response missing result: {str(payload)[:180]}")
        return require_rpc_integer(result, field="CKB block height")
    if kind == "hive_dynamic_properties":
        r = client.post(url, json={"jsonrpc":"2.0","method":"condenser_api.get_dynamic_global_properties","params":[],"id":1})
        r.raise_for_status()
        payload = r.json()
        result = payload.get("result", {}) if isinstance(payload, dict) else {}
        height = result.get("head_block_number") if isinstance(result, dict) else None
        if height is None:
            raise ValueError(f"Hive response missing result.head_block_number: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "ontology":
        r = client.post(url, json={"jsonrpc":"2.0","method":"getblockcount","params":[],"id":1})
        r.raise_for_status()
        payload = r.json()
        if not isinstance(payload, dict) or payload.get("error") not in (0, None) or payload.get("result") is None:
            raise ValueError(f"Ontology response missing successful block count: {str(payload)[:180]}")
        return require_nonnegative_integer(payload["result"], field="RPC block height")
    if kind == "iost_chain_info":
        r = client.get(url.rstrip("/") + "/getChainInfo"); r.raise_for_status()
        payload = r.json()
        height = payload.get("head_block") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"IOST getChainInfo response missing head_block: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "aelf_block_height":
        r = client.get(url.rstrip("/") + "/api/blockChain/blockHeight"); r.raise_for_status()
        payload = r.json()
        if isinstance(payload, dict):
            payload = payload.get("BestChainHeight", payload.get("bestChainHeight", payload.get("height")))
        if payload is None:
            raise ValueError(f"aelf blockHeight response missing height: {str(r.text)[:180]}")
        return require_nonnegative_integer(payload, field="aelf block height")
    if kind == "waves_height":
        r = client.get(url.rstrip("/") + "/blocks/height"); r.raise_for_status()
        payload = r.json()
        height = payload.get("height") if isinstance(payload, dict) else payload
        if height is None:
            raise ValueError(f"Waves /blocks/height response missing height: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "steem_dynamic_properties":
        r = client.post(url, json={"jsonrpc":"2.0","method":"condenser_api.get_dynamic_global_properties","params":[],"id":1})
        r.raise_for_status()
        payload = r.json()
        result = payload.get("result", {}) if isinstance(payload, dict) else {}
        height = result.get("head_block_number") if isinstance(result, dict) else None
        if height is None:
            raise ValueError(f"Steem response missing result.head_block_number: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "qtum_info":
        r = client.get(url); r.raise_for_status()
        payload = r.json()
        height = payload.get("height") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"Qtum info API response missing height: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "bch_blockchair":
        r = client.get(url); r.raise_for_status()
        payload = r.json()
        height = (payload.get("data") or {}).get("best_block_height") if isinstance(payload, dict) else None
        if height is None:
            raise ValueError(f"Bitcoin Cash Blockchair response missing best_block_height: {str(payload)[:180]}")
        return require_nonnegative_integer(height, field="RPC block height")
    if kind == "tron":
        r = client.post(url + "/wallet/getnowblock", json={}); r.raise_for_status()
        return require_nonnegative_integer(r.json()["block_header"]["raw_data"]["number"], field="TRON block number")
    if kind == "xrpl":
        r = client.post(url, json={"method":"ledger","params":[{"ledger_index":"validated","transactions":False}]})
        r.raise_for_status()
        return require_nonnegative_integer(r.json()["result"]["ledger_index"], field="XRPL ledger index")
    if kind == "near":
        r = client.post(url, json={"jsonrpc":"2.0","id":"chainpulse","method":"block","params":{"finality":"final"}})
        r.raise_for_status(); return require_nonnegative_integer(r.json()["result"]["header"]["height"], field="NEAR block height")
    if kind == "stellar_horizon":
        r = client.get(url.rstrip("/") + "/ledgers", params={"order":"desc","limit":1})
        r.raise_for_status(); return require_nonnegative_integer(r.json()["_embedded"]["records"][0]["sequence"], field="Stellar ledger sequence")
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
        return require_nonnegative_integer(sequence, field="Stellar ledger sequence")
    if kind == "hedera_mirror":
        r = client.get(url + "/api/v1/blocks", params={"limit":1,"order":"desc"}, headers=headers)
        r.raise_for_status(); return require_nonnegative_integer(r.json()["blocks"][0]["number"], field="Hedera block number")
    raise ValueError("지원하지 않는 RPC 방식: " + kind)


# Timestamp parsing is deliberately finite-only; malformed RPC values never seed timers.
def parse_block_timestamp(value):
    """Convert a chain's own block timestamp to finite nonnegative Unix seconds."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            timestamp = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
    elif isinstance(value, str) and value.strip():
        raw = value.strip()
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            timestamp = parsed.timestamp()
        except (TypeError, ValueError, OverflowError):
            try:
                timestamp = float(raw)
            except (TypeError, ValueError, OverflowError):
                return None
    else:
        return None
    return timestamp if isfinite(timestamp) and timestamp >= 0 else None


def rpc_latest_block_timestamp(client, chain, height):
    """Read the freshest valid current-tip timestamp across configured RPCs.

    A stale first provider must not make a chain look halted when another
    independent provider already sees newer blocks. Future-dated timestamps
    are ignored. This is only a startup timer seed, not proof of production.
    """
    endpoint_types = chain.get("rpc_type_by_endpoint", {})
    timestamps = []
    now_utc = datetime.now(timezone.utc).timestamp()
    for endpoint in chain.get("rpc_endpoints", []):
        kind = endpoint_types.get(endpoint, chain["rpc_type"])
        try:
            if kind == "tendermint":
                response = client.get(endpoint.rstrip("/") + "/block",
                                      params={"height": str(height)})
                response.raise_for_status()
                payload = response.json()
                result = payload.get("result", payload)
                block = result.get("block", {}) if isinstance(result, dict) else {}
                header = block.get("header", {}) if isinstance(block, dict) else {}
                raw_time = header.get("time")
            elif kind == "bitcoin_esplora":
                response = client.get(endpoint.rstrip("/") + "/blocks/tip/hash")
                response.raise_for_status()
                block_hash = response.text.strip()
                if not block_hash:
                    continue
                response = client.get(endpoint.rstrip("/") + "/block/" + block_hash)
                response.raise_for_status()
                raw_time = response.json().get("timestamp")
            elif kind == "arweave_info":
                response = client.get(endpoint.rstrip("/") + f"/block/height/{int(height)}")
                response.raise_for_status()
                raw_time = response.json().get("timestamp")
            elif kind in ("sia_explorer_tip", "sia_explored_api"):
                # SiaScan and the official explored API expose the chain index
                # at a height, then the block record by ID.
                # record by ID. Use the block's own timestamp, not an explorer
                # cache's wall-clock update time.
                tip_response = client.get(
                    endpoint.rstrip("/") + f"/consensus/tip/{int(height)}"
                )
                tip_response.raise_for_status()
                tip_payload = tip_response.json()
                index = tip_payload.get("index", tip_payload) if isinstance(tip_payload, dict) else {}
                block_id = index.get("id") if isinstance(index, dict) else None
                if not block_id:
                    continue
                block_response = client.get(
                    endpoint.rstrip("/") + "/blocks/" + str(block_id)
                )
                block_response.raise_for_status()
                block_payload = block_response.json()
                block = block_payload.get("block", block_payload) if isinstance(block_payload, dict) else {}
                if isinstance(block, dict):
                    raw_block = block.get("rawBlock", block.get("rawblock", {}))
                    if isinstance(raw_block, dict) and raw_block.get("timestamp") is not None:
                        block = raw_block
                    raw_time = block.get("timestamp")
                else:
                    raw_time = None
            elif kind == "bitcoin_jsonrpc":
                hash_response = client.post(endpoint, json={
                    "jsonrpc":"2.0","method":"getblockhash","params":[int(height)],"id":1})
                hash_response.raise_for_status()
                block_hash = hash_response.json().get("result")
                if not block_hash:
                    continue
                block_response = client.post(endpoint, json={
                    "jsonrpc":"2.0","method":"getblock","params":[block_hash],"id":2})
                block_response.raise_for_status()
                raw_time = block_response.json().get("result", {}).get("time")
            elif kind == "bsv_chain_info":
                response = client.get(
                    endpoint.rstrip("/") + f"/block/height/{int(height)}"
                )
                response.raise_for_status()
                raw_time = response.json().get("time")
            elif kind == "kissmyhash_compat":
                response = client.get(
                    endpoint,
                    params={"q": "getblocktime", "a": str(int(height))},
                )
                response.raise_for_status()
                raw_time = response.text.strip()
                if not raw_time.isdecimal():
                    continue
            elif kind == "explorer_getblockcount":
                # Seed the startup stall timer from the actual tip block time.
                # KissMyHash uses the compatibility API's a parameter;
                # Chainz CryptoID uses height. This is only a timer seed.
                if "api.kissmyhash.com" in endpoint:
                    response = client.get(
                        endpoint,
                        params={"q": "getblocktime", "a": str(int(height))},
                    )
                elif "chainz.cryptoid.info" in endpoint:
                    response = client.get(
                        endpoint,
                        params={"q": "getblocktime", "height": str(int(height))},
                    )
                else:
                    continue
                response.raise_for_status()
                raw_time = response.text.strip()
                if not raw_time.isdecimal():
                    continue
            elif kind == "bch_blockchair":
                response = client.get(endpoint)
                response.raise_for_status()
                raw_time = (response.json().get("data") or {}).get("best_block_time")
            else:
                continue
            timestamp = parse_block_timestamp(raw_time)
            if timestamp is not None and timestamp <= now_utc + 60:
                timestamps.append(timestamp)
        except Exception:
            continue
    return max(timestamps) if timestamps else None


def reset_rpc_height_rollback_candidate(state):
    """Forget a partial reorg candidate when consecutive agreeing samples are interrupted."""
    if state is None:
        return
    state.pop("rollback_candidate_height", None)
    state["rollback_candidate_observations"] = 0


def record_rpc_height_rollback(state, observed_height=None, agreeing=0,
                                responding=None, independent_quorum=False, required_observations=3):
    """Track a lower tip; require a strict majority and verified independent RPC operators."""
    state["rollback_observations"] = state.get("rollback_observations", 0) + 1
    strict_majority = (
        responding is not None and responding >= 2
        and agreeing >= 2 and agreeing <= responding
        and agreeing * 2 > responding
    )
    if observed_height is None or not strict_majority or not independent_quorum:
        reset_rpc_height_rollback_candidate(state)
        return {"verified_height": state.get("height"), "accepted": False, "observations": 0,
                "independent_quorum": bool(independent_quorum), "strict_majority": strict_majority}
    candidate = state.get("rollback_candidate_height")
    observations = state.get("rollback_candidate_observations", 0)
    if candidate is None or observed_height < candidate:
        candidate = observed_height
        observations = 1
    else:
        observations += 1
    state["rollback_candidate_height"] = observed_height
    state["rollback_candidate_observations"] = observations
    if observations >= required_observations:
        previous_height = state.get("height")
        state.pop("rollback_candidate_height", None)
        state["rollback_candidate_observations"] = 0
        return {"verified_height": previous_height, "accepted": True, "observations": observations}
    return {"verified_height": state.get("height"), "accepted": False, "observations": observations}


def adopt_verified_reorg_height(state, observed_height):
    """Adopt a verified lower reorg baseline without pretending block production resumed."""
    previous_height = state.get("height")
    state["height"] = int(observed_height)
    reset_rpc_height_rollback_candidate(state)
    return previous_height


def mark_rpc_gap_state(state):
    """Mark lost RPC visibility without altering the last verified stall or alert state."""
    if state is None:
        return False
    reset_rpc_height_rollback_candidate(state)
    state["rpc_lost"] = True
    return True


def recover_rpc_gap_state(state, observed_height, now):
    """Do not count an unobserved RPC outage toward a new stall alert."""
    if state is None or not state.get("rpc_lost"):
        return False
    previous_height = state.get("height")
    state["rpc_lost"] = False
    if observed_height == previous_height and state.get("alert_stage", 0) == 0:
        state["changed"] = now
        state["stalls"] = 0
        return True
    return False

def recovery_event_detail(metric_label, height, downtime, rpc_was_lost):
    """Avoid claiming an exact recovery duration when RPC visibility had a gap."""
    if rpc_was_lost:
        return f"{metric_label} 갱신: {height:,} / RPC 관측 공백 중 블록 진행 여부 및 정확한 복구 시각 미확인"
    return f"{metric_label} 갱신: {height:,} / 관측 중단 {downtime:.0f}초"


def should_defer_stall_assessment(responding, agreeing):
    """Require a strict endpoint majority; endpoint count is not operator independence."""
    return responding >= 2 and agreeing * 2 <= responding


def rpc_agreement_confidence(responding, agreeing, provider_independence_verified=False):
    """Describe endpoint agreement without implying independent operators unless verified."""
    if responding >= 2 and agreeing * 2 > responding:
        if provider_independence_verified:
            return "독립 운영자 RPC 과반 높이 일치"
        return "복수 RPC 응답 과반 높이 일치 · 운영자 독립성 미검증"
    if responding >= 2:
        return "RPC 응답 과반 합의 없음 · 체인 중단 미확정"
    return "단일 RPC만 응답 · 체인 중단 미확정, 공급자 장애 가능성 있음"

def halt_status_label(detail):
    """Show the actual one-time alert stage and avoid overstating uncertain RPC evidence."""
    text = str(detail or "")
    if text.startswith("STAGE1|"):
        return "블록 생성 중단 의심"
    if text.startswith("STAGE2|"):
        stage_detail = text.split("|", 1)[1]
        if stage_detail.startswith("블록 생성 중단 확정"):
            return "블록 생성 중단 확정"
        return "블록 지연 · 중단 미확정"
    if any(marker in text for marker in ("체인 중단 미확정", "운영자 독립성 미검증", "독립 RPC 운영자 합의 미검증")):
        return "블록 지연 의심 · 중단 미확정"
    return "기준시간 이상 블록 없음"


def halt_alert_window_title(detail):
    """Keep the full unconfirmed wording in the stage-two popup title."""
    text = str(detail or "")
    if text.startswith("STAGE1|"):
        return "블록 생성 중단 의심"
    if not text.startswith("STAGE2|"):
        return "블록 생성 중단 알림"
    stage_detail = text.split("|", 1)[1]
    if stage_detail.startswith("블록 생성 중단 확정"):
        return "블록 생성 중단 확정"
    parts = stage_detail.split(" · ")
    if len(parts) >= 2 and parts[1] == "중단 미확정":
        return " · ".join(parts[:2])
    return parts[0] if parts else "블록 생성 지연"


def update_active_halt_status(active_status, chain_id, kind, detail):
    """Keep a triggered halt status visible until a real recovery event arrives."""
    if kind == "복구":
        active_status.pop(chain_id, None)
    elif kind == "halt" and str(detail or "").startswith(("STAGE1|", "STAGE2|")):
        active_status[chain_id] = halt_status_label(detail)
    return active_status.get(chain_id)


def reset_halt_alert_cycle(displayed_stages, active_status, chain_id):
    """Clear UI alert de-duplication only when forward progress confirms recovery."""
    displayed_stages.pop(chain_id, None)
    active_status.pop(chain_id, None)

def dismiss_halt_window(window):
    """Hide a halt popup without stopping monitoring or destroying its window."""
    if window is None:
        return False
    try:
        if window.winfo_exists():
            window.withdraw()
            return True
    except tk.TclError:
        pass
    return False


def rpc_endpoint_provider_identity(endpoint, label):
    """Return an operator identity only for secure, credential-free documented endpoints."""
    try:
        parsed = urlparse(endpoint)
        # Plain HTTP or embedded credentials can represent an insecure proxy or
        # a user-specific gateway; neither is sufficient evidence of operator independence.
        if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
            return None
        host = (parsed.hostname or "").lower().rstrip(".")
        _ = parsed.port  # Reject malformed ports rather than accepting ambiguous URLs.
    except (TypeError, ValueError):
        return None
    if not host:
        return None
    if label == "publicnode_allnodes" and host.endswith(".publicnode.com"):
        return "allnodes"
    if label == "polkachu" and host.endswith(".polkachu.com"):
        return "polkachu"
    if label == "ankr" and host == "rpc.ankr.com":
        return "ankr"
    if label == "onfinality" and host.endswith(".api.onfinality.io"):
        return "onfinality"
    if label == "lavenderfive" and host == "rpc.lavenderfive.com":
        return "lavenderfive"
    # Exact hosts below are tied to provider-published endpoint directories.
    # Keep these narrow: a provider label alone or a sibling domain is not enough.
    exact_hosts = {
        ("qubelabs", "axelar-rpc.qubelabs.io"): "qubelabs",
        ("dwellir", "asset-hub-polkadot-rpc.n.dwellir.com"): "dwellir",
        ("nodestake", "rpc.hippo.nodestake.org"): "nodestake",
        ("shazoes", "hippo-mainnet-rpc.shazoes.xyz"): "shazoes",
        ("nodeshub", "hippo.rpc.nodeshub.online"): "nodeshub",
        ("alchemy", "gensyn-mainnet.g.alchemy.com"): "alchemy",
        ("sei_foundation", "rpc.sei-apis.com"): "sei_foundation",
        ("injective_foundation", "sentry.tm.mainnet.asia.injective.network"): "injective_foundation",
        ("arbitrum_official", "arb1.arbitrum.io"): "arbitrum_official",
        ("ava_labs", "api.avax.network"): "ava_labs",
        ("thirdweb", "480.rpc.thirdweb.com"): "thirdweb",
        ("kava_labs", "rpc.kava.io"): "kava_labs",
        ("nodely", "eth.nodely.dev"): "nodely",
        ("solana_labs", "api.mainnet.solana.com"): "solana_labs",
        ("kallubi", "node.kallubi-bsv-explorer.de"): "kallubi",
        ("optimism_foundation", "mainnet.optimism.io"): "optimism_foundation",
        ("bnb_chain", "bsc-dataseed.bnbchain.org"): "bnb_chain",
        ("celo_clabs", "forno.celo.org"): "celo_clabs",
        ("polkadot_official", "rpc.polkadot.io"): "polkadot_official",
        ("trongrid", "api.trongrid.io"): "trongrid",
        ("sui_foundation", "graphql.mainnet.sui.io"): "sui_foundation",
    }
    return exact_hosts.get((label, host))


def rpc_provider_audit(chain, responding=None):
    """Require documented endpoint domains and distinct operators for quorum."""
    endpoints = list(chain.get("rpc_endpoints", []))
    providers = chain.get("rpc_endpoint_providers", {})
    identities = [
        rpc_endpoint_provider_identity(endpoint, providers.get(endpoint))
        for endpoint in endpoints
    ]
    known_count = sum(1 for identity in identities if identity)
    unique_count = len(set(identity for identity in identities if identity))
    gateway_count = sum(
        1 for endpoint in endpoints
        if providers.get(endpoint) == "drpc_gateway"
    )
    unknown_count = len(endpoints) - known_count
    all_responding = responding is not None and responding == len(endpoints)
    verified = (
        len(endpoints) >= 2
        and all_responding
        and unknown_count == 0
        and unique_count == len(endpoints)
    )
    return {
        "endpoint_count": len(endpoints),
        "known_provider_count": known_count,
        "unique_provider_count": unique_count,
        "unknown_endpoint_count": unknown_count,
        "gateway_endpoint_count": gateway_count,
        "independence_verified": verified,
    }


def halt_confirmation_verified(chain, responding, agreeing):
    """Require documented independent operators and a strict live-height majority."""
    audit = rpc_provider_audit(chain, responding=responding)
    return bool(
        audit["independence_verified"]
        and isinstance(responding, int) and not isinstance(responding, bool)
        and isinstance(agreeing, int) and not isinstance(agreeing, bool)
        and responding >= 2
        and 2 <= agreeing <= responding
        and agreeing * 2 > responding
    )


def rpc_consensus(values, max_skew=1):
    """Find the largest RPC group whose full height spread is within max_skew."""
    if not values:
        return None, 0
    ordered = sorted(values)
    best = []
    left = 0
    for right, height in enumerate(ordered):
        while height - ordered[left] > max_skew:
            left += 1
        group = ordered[left:right + 1]
        if len(group) > len(best) or (
            len(group) == len(best) and group and (not best or group[-1] > best[-1])
        ):
            best = group
    return best[len(best) // 2], len(best)


def summarize_rpc_endpoint_heights(endpoint_results):
    """Summarize independent endpoint tips without equating reachability with agreement."""
    heights = []
    for endpoint in endpoint_results:
        if not endpoint.get("ok") or endpoint.get("height") is None:
            continue
        height = parse_nonnegative_integer(endpoint.get("height"))
        if height is None:
            continue
        heights.append(height)
    if not heights:
        return {"status": "no_response", "responding": 0, "agreeing": 0,
                "latest_height": None, "height_spread": None}
    latest_height = max(heights)
    _, agreeing = rpc_consensus(heights)
    status = "quorum" if len(heights) >= 2 and agreeing * 2 > len(heights) else ("divergent" if len(heights) >= 2 else "single")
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
            values.append(rpc_height(
                client,
                endpoint_types.get(endpoint, chain["rpc_type"]),
                resolved_endpoint,
                headers=headers,
                expected_chain_id=chain.get("expected_chain_id") if endpoint_types.get(endpoint, chain["rpc_type"]) == "evm" else None,
                expected_network_id=chain.get("expected_network_id") if endpoint_types.get(endpoint, chain["rpc_type"]) == "tendermint" else None,
            ))
        except Exception as exc:
            error_text = str(exc)
            if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
                if exc.response.status_code == 429:
                    retry_after = exc.response.headers.get("Retry-After", "")
                    error_text = f"HTTP 429 Too Many Requests; Retry-After={retry_after or 'unknown'}"
            if api_key:
                error_text = error_text.replace(api_key, "[API KEY REDACTED]")
            errors.append(error_text[:140])
    return chain, values, errors

NETWORK_TYPES_REQUIRING_REVIEW = {"QKC", "DGB", "VAL"}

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
    "DOGE": "dogecoin", "BCH": "bitcoincash", "BSV": "bsv", "FCT2": "firmachain", "XPR": "xpr", "VAULTA": "vaulta", "QTUM": "qtum", "WAXP": "wax", "THETA": "theta", "STEEM": "steem", "WAVES": "waves", "IOST": "iost", "ELF": "aelf", "CKB": "ckb", "HIVE": "hive", "ONT": "ontology", "NEO": "neo", "EGLD": "multiversx", "AR": "arweave", "FIL": "filecoin", "STX": "stacks", "TAO": "bittensor", "LUNA2": "terra_phoenix", "IOTA": "iota_mainnet", "STRK": "starknet", "TON": "ton_mainnet", "CSPR": "casper", "MINA": "mina", "BFC": "bifrost_network", "MON": "monad", "PCI": "payprotocol", "LUK": "luniverse", "SOMI": "somnia", "XPL": "plasma", "0G": "zero_g", "MERLBTC": "merlin", "INIT": "initia", "VANA": "vana", "MAPO": "map_protocol", "VERONA": "verona", "ENJ": "enjin_relaychain", "ARK": "ark", "SC": "siacoin", "ROBINHOOD": "robinhood", "HPP": "hpp", "LWP": "lumiwave", # QKC intentionally has no single-network alias: the catalog contains a root chain and eight shards.
    "KAT": "katana", "STABLEUSDT": "stable", "RITUAL": "ritual", "PROS": "pharos", "PEAQ": "peaq", "DATA": "data_network", "HP": "hippo", "GENSYN": "gensyn", "ICP": "icp_nns_subnet", "STRAX": "stratis_evm", "ARC": "arc", "ARDR": "ardor", "CC": "canton",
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


# QuarkChain's QKC native asset is supported across its root chain and eight
# shards. Exchange network labels identify the network family, not one shard.
QUARKCHAIN_CHAIN_IDS = ("qkc_root", *(f"qkc_shard_{i}" for i in range(8)))
NETWORK_GROUP_ALIASES = {
    "QKC": QUARKCHAIN_CHAIN_IDS,
    "QUARKCHAIN": QUARKCHAIN_CHAIN_IDS,
}
UPBIT_PUBLIC_NETWORK_GROUP_ALIASES = {
    "QUARKCHAIN": QUARKCHAIN_CHAIN_IDS,
}


# Curated exact labels shown by Upbit's public wallet-status page. These are
# display-name mappings for monitoring only, not withdrawal network identifiers.
# No asset ticker is used as a fallback; ambiguous/unsupported labels stay unknown.
UPBIT_PUBLIC_NETWORK_NAME_ALIASES = {
    "0G Chain": "zero_g", "AELF": "aelf", "Akash Network": "akash",
    "Algorand": "algorand", "Allora": "allora", "Aptos": "aptos",
    "Arbitrum One": "arbitrum", "Arc": "arc", "Ardor": "ardor", "Ark": "ark",
    "AssetHub Polkadot": "polkadot_asset_hub", "Astar Network": "astar",
    "Avalanche C-Chain": "avalanche", "BNB Smart Chain": "bnb_smart_chain",
    "Babylon Genesis": "babylon", "Base": "base", "Berachain": "berachain",
    "Bifrost": "bifrost_network", "Bitcoin": "bitcoin", "Bitcoin Cash": "bitcoincash",
    "Bitcoin SV": "bsv", "Bittensor Network": "bittensor", "Canton": "canton",
    "Cardano": "cardano", "Celestia": "celestia", "Celo": "celo",
    "Chiliz Chain": "chiliz", "Conflux eSpace": "conflux_espace",
    "Cosmos Hub": "cosmoshub", "Cronos POS": "cronos_pos", "Data Network": "data_network",
    "DigiByte": "digibyte", "Validity": "validity", "Dogecoin": "dogecoin", "Enjin": "enjin_relaychain", "Ethereum": "ethereum",
    "Ethereum Classic": "ethereum_classic", "Ethereum(PoW)": "ethereum_pow",
    "Flare": "flare", "Gensyn": "gensyn", "Hedera": "hedera",
    "Hippo Protocol": "hippo", "Hive": "hive", "HyperEVM": "hyperevm",
    "IOST": "iost", "IOTA": "iota_mainnet", "Initia": "initia",
    "Injective": "injective", "Internet Computer Protocol": "icp_nns_subnet",
    "IoTeX": "iotex", "Kaia": "kaia", "Katana": "katana", "Kava": "kava",
    "Linea": "linea", "LumiWave Protocol": "lumiwave", "Luniverse": "luniverse",
    "MediBloc": "medibloc", "MegaETH": "megaeth", "Metadium": "metadium",
    "Metal L2": "metal_l2", "Mina": "mina", "Monad": "monad",
    "MultiversX": "multiversx", "NEAR Protocol": "near", "NEO N3": "neo",
    "Nervos Network": "ckb", "Ontology": "ontology", "Optimism": "optimism",
    "Osmosis Chain": "osmosis", "Peaq": "peaq", "Pharos": "pharos",
    "Plasma": "plasma", "Pocket Network": "pocket", "Polygon": "polygon",
    "Polymesh": "polymesh", "Qtum": "qtum", "REI Network": "rei",
    "RITUAL": "ritual", "Robinhood Chain": "robinhood", "Scroll": "scroll",
    "Sei": "sei", "Siacoin": "siacoin", "Solana": "solana", "Somnia": "somnia",
    "Songbird": "songbird", "StableNet": "stable", "Stacks": "stacks",
    "Starknet": "starknet", "Steem": "steem", "Stellar Network": "stellar",
    "Stratis": "stratis_evm", "Sui": "sui", "Taiko": "taiko", "Terra": "terra_phoenix",
    "Tezos": "tezos", "The Open Network": "ton_mainnet", "Theta Token": "theta",
    "Tron": "tron", "Vana": "vana", "Vaulta": "vaulta", "VeChain": "vechain",
    "Verona": "verona", "WAX": "wax", "Waves": "waves", "World Chain": "world_chain",
    "XRP Ledger": "xrpl", "ZKsync Era": "zksync_era", "eCash": "ecash",
    "Filecoin": "filecoin", "FirmaChain": "firmachain",
}
UPBIT_PUBLIC_NETWORK_NAME_ALIASES = {
    normalize_network_label(name): chain_id
    for name, chain_id in UPBIT_PUBLIC_NETWORK_NAME_ALIASES.items()
}


def resolve_upbit_public_network_name(network_name, chains):
    """Resolve only an exact, curated Upbit public-page network label."""
    chain_id = UPBIT_PUBLIC_NETWORK_NAME_ALIASES.get(normalize_network_label(network_name))
    if not chain_id:
        return None
    return next((chain for chain in chains if chain.get("chain_id") == chain_id), None)


def resolve_upbit_public_networks(network_name, chains):
    """Resolve exact public labels to one chain or a documented multi-chain family."""
    normalized = normalize_network_label(network_name)
    group_ids = UPBIT_PUBLIC_NETWORK_GROUP_ALIASES.get(normalized)
    if group_ids:
        return [chain for chain in chains if chain.get("chain_id") in group_ids]
    chain = resolve_upbit_public_network_name(network_name, chains)
    return [chain] if chain is not None else []


def resolve_exchange_networks(item, chains):
    """Resolve an explicit exchange network identifier to its full chain family."""
    normalized = normalize_network_label(item.get("net_type"))
    group_ids = NETWORK_GROUP_ALIASES.get(normalized)
    if group_ids:
        return [chain for chain in chains if chain.get("chain_id") in group_ids]
    chain = resolve_exchange_network(item, chains)
    return [chain] if chain is not None else []


# Explicit scope exclusions: these assets must never enter monitoring, even if a
# stale exchange listing response or legacy public-status row still contains a ticker.
# KLY/XYM/ZIL were explicitly excluded after the user confirmed they are not active
# trading targets on Upbit/Bithumb. EVR remains excluded as requested.
EXPLICITLY_EXCLUDED_ASSETS = {"EVR", "KLY", "XYM", "ZIL"}

# Confirmed exchange delistings are removed from monitoring as soon as the
# official termination notice is published; other exchanges remain independent.
CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE = {
    "Upbit": {"AHT", "CVC", "REI", "WAVES"},
    "Bithumb": {"AHT", "CVC", "MAPO", "PYR", "REI", "WAVES"},
}
NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE = {"Upbit": set(), "Bithumb": set()}
NOTICE_ACTIVE_KEYS_BY_EXCHANGE = {"Upbit": {}, "Bithumb": {}}
NOTICE_DISMISSED_KEYS_BY_EXCHANGE = {"Upbit": set(), "Bithumb": set()}
NOTICE_RELISTED_ASSETS_BY_EXCHANGE = {"Upbit": set(), "Bithumb": set()}
NOTICE_REFRESH_SECONDS = 900


def _notice_items(payload):
    """Accept documented list responses and common wrapped JSON response shapes."""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("notices", "items", "data", "result"):
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
        if isinstance(value, dict):
            nested = _notice_items(value)
            if nested:
                return nested
    return []


def parse_confirmed_delisting_notices(exchange, payload):
    """Extract tickers only from explicit 'trading support termination' notice titles."""
    if exchange not in CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE:
        raise ValueError(f"Unsupported exchange: {exchange}")
    tickers = set()
    for item in _notice_items(payload):
        title = str(item.get("title") or item.get("subject") or "").strip()
        category = str(item.get("category") or item.get("notice_type") or "").strip().lower()
        if not title:
            continue
        compact_title = re.sub(r"\s+", "", title)
        if "거래지원종료" not in compact_title:
            continue
        # The broad annual schedule/caution notices are not individual delisting decisions.
        if "일정안내" in compact_title and not re.search(r"\([A-Z0-9]{2,15}\)", title):
            continue
        # Require a ticker explicitly written in parentheses in the individual notice title.
        found = re.findall(r"\(([A-Z0-9]{2,15})\)", title)
        for ticker in found:
            tickers.add(ticker.upper())
    return tickers


def _confirmed_delisting_notice_records(exchange, payload):
    if exchange not in CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE:
        raise ValueError(f"Unsupported exchange: {exchange}")
    records = []
    for item in _notice_items(payload):
        title = str(item.get("title") or item.get("subject") or "").strip()
        if not title:
            continue
        compact_title = re.sub(r"\s+", "", title)
        if "거래지원종료" not in compact_title:
            continue
        if "일정안내" in compact_title and not re.search(r"\([A-Z0-9]{2,15}\)", title):
            continue
        tickers = sorted(set(re.findall(r"\(([A-Z0-9]{2,15})\)", title)))
        if not tickers:
            continue
        published = str(item.get("published_at") or item.get("first_listed_at") or item.get("listed_at") or "")
        identity = (
            item.get("uuid") or item.get("id") or item.get("notice_id")
            or item.get("pc_url") or item.get("url")
            or f"{title}|{published}"
        )
        key = f"{exchange}:{identity}"
        for ticker in tickers:
            records.append({"ticker": ticker.upper(), "key": key})
    return records


def parse_confirmed_delisting_notices(exchange, payload):
    """Extract tickers only from explicit 'trading support termination' notice titles."""
    return {record["ticker"] for record in _confirmed_delisting_notice_records(exchange, payload)}


def parse_explicit_relisting_notices(exchange, payload):
    """Extract tickers only from explicit relisting or trading-support-start notices."""
    if exchange not in CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE:
        raise ValueError(f"Unsupported exchange: {exchange}")
    tickers = set()
    phrases = ("재상장", "거래지원개시", "거래지원시작")
    for item in _notice_items(payload):
        title = str(item.get("title") or item.get("subject") or "").strip()
        compact_title = re.sub(r"\s+", "", title)
        if any(phrase in compact_title for phrase in phrases):
            tickers.update(t.upper() for t in re.findall(r"\(([A-Z0-9]{2,15})\)", title))
    return tickers


def merge_explicit_relisting_notices(exchange, payload):
    """Clear historical delisting exclusions only on explicit relisting notices."""
    if exchange not in CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE:
        raise ValueError(f"Unsupported exchange: {exchange}")
    changed = []
    for ticker in sorted(parse_explicit_relisting_notices(exchange, payload)):
        was_excluded = (
            ticker in CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange]
            or ticker in NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange]
        )
        CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange].discard(ticker)
        NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange].discard(ticker)
        NOTICE_ACTIVE_KEYS_BY_EXCHANGE[exchange].pop(ticker, None)
        NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange].add(ticker)
        if was_excluded:
            changed.append(ticker)
    return changed


def load_notice_confirmed_delistings(path=NOTICE_CONFIRMED_DELISTINGS_FILE):
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {"Upbit": set(), "Bithumb": set()}
    exchanges = payload.get("exchanges", {}) if isinstance(payload, dict) else {}
    for exchange in ("Upbit", "Bithumb"):
        active = payload.get("active_notice_keys", {}) if isinstance(payload, dict) else {}
        dismissed = payload.get("dismissed_notice_keys", {}) if isinstance(payload, dict) else {}
        NOTICE_ACTIVE_KEYS_BY_EXCHANGE[exchange] = {
            str(ticker).strip().upper(): set(keys)
            for ticker, keys in (active.get(exchange, {}) or {}).items()
            if str(ticker).strip() and isinstance(keys, list)
        }
        NOTICE_DISMISSED_KEYS_BY_EXCHANGE[exchange] = {
            str(key) for key in (dismissed.get(exchange, []) or [])
        }
        relisted = payload.get("relisted", {}) if isinstance(payload, dict) else {}
        NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange] = {
            str(t).strip().upper() for t in (relisted.get(exchange, []) or []) if str(t).strip()
        }
    return {
        exchange: {str(t).strip().upper() for t in exchanges.get(exchange, []) if str(t).strip()}
        for exchange in ("Upbit", "Bithumb")
    }


def save_notice_confirmed_delistings(values, path=NOTICE_CONFIRMED_DELISTINGS_FILE):
    normalized = {
        exchange: sorted({str(t).strip().upper() for t in (values or {}).get(exchange, set()) if str(t).strip()})
        for exchange in ("Upbit", "Bithumb")
    }
    active_keys = {
        exchange: {ticker: sorted(keys) for ticker, keys in NOTICE_ACTIVE_KEYS_BY_EXCHANGE[exchange].items()}
        for exchange in ("Upbit", "Bithumb")
    }
    dismissed_keys = {
        exchange: sorted(NOTICE_DISMISSED_KEYS_BY_EXCHANGE[exchange])
        for exchange in ("Upbit", "Bithumb")
    }
    relisted = {exchange: sorted(NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange]) for exchange in ("Upbit", "Bithumb")}
    return _atomic_save_json_with_backup({
        "version": 2, "exchanges": normalized,
        "active_notice_keys": active_keys, "dismissed_notice_keys": dismissed_keys,
        "relisted": relisted,
    }, path)


def merge_notice_confirmed_delistings(exchange, payload):
    if exchange not in CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE:
        raise ValueError(f"Unsupported exchange: {exchange}")
    before = set(NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange])
    for record in _confirmed_delisting_notice_records(exchange, payload):
        ticker, key = record["ticker"], record["key"]
        if key in NOTICE_DISMISSED_KEYS_BY_EXCHANGE[exchange]:
            continue
        NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange].discard(ticker)
        CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange].discard(ticker)
        NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange].add(ticker)
        NOTICE_ACTIVE_KEYS_BY_EXCHANGE[exchange].setdefault(ticker, set()).add(key)
    return sorted(NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange] - before)


def reconcile_notice_confirmed_delistings(exchange, current_market_tickers, previous_market_tickers=None):
    """Retire notice IDs when a successful market snapshot removes a ticker."""
    if exchange not in NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE:
        raise ValueError(f"Unsupported exchange: {exchange}")
    current = {str(t).strip().upper() for t in (current_market_tickers or set()) if str(t).strip()}
    previous = set(NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange])
    removed = previous - current
    for ticker in removed:
        NOTICE_DISMISSED_KEYS_BY_EXCHANGE[exchange].update(
            NOTICE_ACTIVE_KEYS_BY_EXCHANGE[exchange].pop(ticker, set())
        )
    NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange].intersection_update(current)
    # A successful current-market snapshot is authoritative for whether the
    # asset is currently tradable; clear legacy hard-coded exclusions on relisting.
    previous_market = {
        str(t).strip().upper() for t in (previous_market_tickers or set()) if str(t).strip()
    }
    snapshot_is_plausible = len(current) >= 100
    if previous_market:
        retention = len(current & previous_market) / max(1, len(previous_market))
        snapshot_is_plausible = snapshot_is_plausible and retention > 0.80
    restored_static = (
        CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange] & current
        if snapshot_is_plausible else set()
    )
    CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange].difference_update(restored_static)
    NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange].update(restored_static)
    if snapshot_is_plausible:
        # A relisting exception is valid only while a complete market snapshot
        # confirms the ticker is still listed. Prune stale exceptions after a
        # confirmed disappearance so a later delisting cannot be masked.
        NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange].intersection_update(current)
    return sorted(removed | restored_static)


def filter_confirmed_delisted_tickers(exchange, tickers):
    """Exclude only assets with an explicit confirmed delisting notice on this exchange."""
    if exchange not in CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE:
        raise ValueError(f"Unsupported exchange: {exchange}")
    normalized = {
        str(ticker).strip().upper()
        for ticker in (tickers or set())
        if str(ticker).strip()
    }
    excluded = (
        CONFIRMED_DELISTED_ASSETS_BY_EXCHANGE[exchange]
        | NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE[exchange]
    ) - NOTICE_RELISTED_ASSETS_BY_EXCHANGE[exchange]
    return normalized - EXPLICITLY_EXCLUDED_ASSETS - excluded





def validate_market_ticker_snapshot(exchange, previous_tickers, current_tickers,
                                   minimum_tickers=100, minimum_retention_ratio=0.80):
    """Reject suspiciously small/truncated market lists before they can imply delistings."""
    current = {str(ticker).strip().upper() for ticker in (current_tickers or set()) if str(ticker).strip()}
    if len(current) < int(minimum_tickers):
        raise ValueError(f"{exchange} 상장 목록이 비정상적으로 적습니다: {len(current)}개")
    if previous_tickers:
        previous = {str(ticker).strip().upper() for ticker in previous_tickers if str(ticker).strip()}
        retention = len(current & previous) / max(1, len(previous))
        if retention <= float(minimum_retention_ratio):
            raise ValueError(
                f"{exchange} 상장 목록 급감 감지 · 기존 종목 유지율 {retention:.1%} "
                f"(최소 {minimum_retention_ratio:.0%}) · 상장폐지 반영 보류"
            )
    return current


def confirm_market_ticker_snapshot(exchange, previous_tickers, current_tickers,
                                   pending_tickers=None, pending_count=0,
                                   confirmations_required=3,
                                   minimum_tickers=100, minimum_retention_ratio=0.80):
    """Require repeated identical successful snapshots before accepting a major market-list drop."""
    current = {str(ticker).strip().upper() for ticker in (current_tickers or set()) if str(ticker).strip()}
    if len(current) < int(minimum_tickers):
        raise ValueError(f"{exchange} 상장 목록이 비정상적으로 적습니다: {len(current)}개")

    previous = {
        str(ticker).strip().upper()
        for ticker in (previous_tickers or set())
        if str(ticker).strip()
    }
    if not previous:
        return current, None, 0, None

    removed = previous - current
    retention = len(current & previous) / max(1, len(previous))
    if retention > float(minimum_retention_ratio):
        return current, None, 0, None

    if pending_tickers is not None and current == set(pending_tickers):
        count = int(pending_count) + 1
    else:
        count = 1

    required = max(2, int(confirmations_required))
    warning = (
        f"{exchange} 상장 목록 급감 감지 · 기존 종목 유지율 {retention:.1%} · "
        f"동일 응답 확인 {count}/{required}회 · 상장폐지 반영 대기"
    )
    if count >= required:
        return current, None, 0, (
            f"{exchange} 상장 목록 급감이 {required}회 연속 동일하게 확인되어 반영합니다. "
            f"기존 종목 유지율 {retention:.1%}"
        )
    # Keep the last-known-good set active while the candidate is being confirmed.
    return previous, current, count, warning


def describe_market_listing_changes(exchange, previous_tickers, current_tickers):
    """Describe real listing additions/removals between two valid market snapshots."""
    if previous_tickers is None:
        return None
    added = sorted(set(current_tickers) - set(previous_tickers))
    removed = sorted(set(previous_tickers) - set(current_tickers))
    if not added and not removed:
        return None
    parts = [f"{exchange} 거래지원 목록 변경"]
    if added:
        parts.append("신규 상장: " + ", ".join(added))
    if removed:
        parts.append("거래지원 종료: " + ", ".join(removed))
    return "\n".join(parts)

def describe_new_unmapped_networks(exchange, previous_items, current_items):
    """Notify only when a valid refresh reveals previously unseen unmapped pairs."""
    if previous_items is None:
        return None
    added = sorted(set(current_items or []) - set(previous_items))
    if not added:
        return None
    preview = added[:30]
    lines = [
        f"{exchange}에서 새 미연결 자산·네트워크 조합 {len(added)}개 발견",
        *preview,
    ]
    if len(added) > len(preview):
        lines.append(f"그 외 {len(added) - len(preview)}개도 미연결 상태이며 감시 대상에 포함되지 않았습니다.")
    lines.extend([
        "",
        "아직 블록 감시 대상에 포함되지 않았습니다.",
        "네트워크를 임의로 추측해 추가하지 않으며, RPC와 블록 탐색기 확인 후 반영해야 합니다.",
    ])
    return "\n".join(lines)


def confirm_network_pair_snapshot(exchange, previous_pairs, current_pairs,
                                  pending_pairs=None, pending_count=0,
                                  confirmations_required=3,
                                  minimum_retention_ratio=0.80):
    """Reject a suddenly truncated network-pair page until the same snapshot repeats."""
    current = {(str(t).strip().upper(), str(n).strip())
               for t, n in (current_pairs or set()) if str(t).strip() and str(n).strip()}
    previous = {(str(t).strip().upper(), str(n).strip())
                for t, n in (previous_pairs or set()) if str(t).strip() and str(n).strip()}
    if not previous:
        return current, None, 0, None
    removed = previous - current
    retention = len(current & previous) / max(1, len(previous))
    # Even a single missing network row is held for repeated confirmation.
    if not removed:
        return current, None, 0, None
    if pending_pairs is not None and current == set(pending_pairs):
        count = int(pending_count) + 1
    else:
        count = 1
    required = max(2, int(confirmations_required))
    warning = (
        f"{exchange} 네트워크 목록 일부 누락 의심 · 기존 네트워크 유지율 {retention:.1%} · "
        f"동일 응답 확인 {count}/{required}회 · 기존 감시 연결 보존"
    )
    if count >= required:
        return current, None, 0, (
            f"{exchange} 네트워크 목록 변경이 {required}회 연속 동일하게 확인되어 반영합니다. "
            f"기존 네트워크 유지율 {retention:.1%}"
        )
    return previous, current, count, warning


def load_upbit_network_pair_snapshot(path=UPBIT_NETWORK_PAIR_SNAPSHOT_FILE):
    payload = _load_json_with_backup(path)
    if not isinstance(payload, dict) or not isinstance(payload.get("pairs"), list):
        return None
    pairs = set()
    for item in payload["pairs"]:
        if isinstance(item, list) and len(item) == 2:
            ticker, network = str(item[0]).strip().upper(), str(item[1]).strip()
            if ticker and network:
                pairs.add((ticker, network))
    return pairs or None


def save_upbit_network_pair_snapshot(pairs, path=UPBIT_NETWORK_PAIR_SNAPSHOT_FILE):
    normalized = sorted(
        [[str(t).strip().upper(), str(n).strip()]
         for t, n in (pairs or set()) if str(t).strip() and str(n).strip()]
    )
    if not normalized:
        return False
    return _atomic_save_json_with_backup({"version": 1, "pairs": normalized}, path)


def apply_upbit_public_wallet_status(rows, market_tickers, chains, previous_pairs=None,
                                     pending_pairs=None, pending_count=0):
    """Attach Upbit assets and per-asset advisory block states to mapped chains."""
    if not isinstance(rows, list):
        raise ValueError("업비트 공개 입출금 현황 데이터 형식이 올바르지 않습니다.")
    market = {str(ticker).strip().upper() for ticker in (market_tickers or set()) if str(ticker).strip()} - EXPLICITLY_EXCLUDED_ASSETS
    if not market:
        raise ValueError("업비트 공개 상장 종목 목록을 확인하지 못했습니다.")
    # Withdrawal-only and caution notices do not by themselves mean delisting.
    # Explicit Upbit notices that trading support is ending do: stop monitoring
    # those assets immediately, even while they remain visible for withdrawals.
    termination_markers = ("거래지원 종료", "상장폐지")
    non_final_delisting_markers = ("상장폐지 검토", "상장폐지 가능성", "상장폐지 심사")
    confirmed_termination_assets = {
        str(item.get("currency") or "").strip().upper()
        for item in rows if isinstance(item, dict)
        and str(item.get("currency") or "").strip().upper() in market
        and any(marker in str(item.get("notice") or "") for marker in termination_markers)
        and not any(marker in str(item.get("notice") or "") for marker in non_final_delisting_markers)
    }
    active_market = market - confirmed_termination_assets
    withdrawal_only_states = {"withdraw_only", "withdrawal_only", "withdraw-only",
                              "withdrawal-only", "출금가능", "출금_가능"}
    by_currency = set()
    non_withdrawal_currencies = set()
    observed_pairs = set()
    mapped_pairs = set()
    status_groups = {}
    pending_assets = {}
    for item in rows:
        if not isinstance(item, dict):
            continue
        currency = str(item.get("currency") or "").strip().upper()
        if not currency or currency not in active_market:
            continue
        network_name = str(item.get("network_name") or "").strip()
        wallet_state = str(item.get("wallet_state") or item.get("wallet_state_label") or "").strip().lower()
        wallet_state = wallet_state.replace(" ", "_")
        # A ticker row without an exchange-reported network is not evidence
        # that its network mapping was successfully observed. Counting it
        # here could let a truncated page pass the 95% coverage gate.
        if network_name:
            by_currency.add(currency)
            if wallet_state not in withdrawal_only_states:
                non_withdrawal_currencies.add(currency)
    withdrawal_only_assets = {
        str(item.get("currency") or "").strip().upper()
        for item in rows if isinstance(item, dict)
        and str(item.get("currency") or "").strip().upper() in active_market
        and str(item.get("wallet_state") or item.get("wallet_state_label") or "").strip().lower().replace(" ", "_") in withdrawal_only_states
    } - non_withdrawal_currencies
    by_currency.clear()
    for item in rows:
        if not isinstance(item, dict):
            continue
        currency = str(item.get("currency") or "").strip().upper()
        network_name = str(item.get("network_name") or "").strip()
        wallet_state = str(item.get("wallet_state") or item.get("wallet_state_label") or "").strip().lower().replace(" ", "_")
        if not currency or not network_name or currency not in active_market:
            continue
        by_currency.add(currency)
        pair = (currency, network_name)
        observed_pairs.add(pair)
        chain_targets = resolve_upbit_public_networks(network_name, chains)
        if chain_targets:
            mapped_pairs.add(pair)
            for chain in chain_targets:
                pending_assets.setdefault(chain["chain_id"], set()).add(currency)
                group = status_groups.setdefault(chain["chain_id"], {
                    "network_names": set(), "currencies": set(), "block_states": set(),
                    "inactive_currencies": set(), "delayed_currencies": set(),
                    "heights": set(), "elapsed_minutes": [], "wallet_states": set(),
                })
                group["network_names"].add(network_name)
                group["currencies"].add(currency)
                block_state = str(item.get("block_state") or "unknown").lower()
                group["block_states"].add(block_state)
                if block_state in ("inactive", "delayed"):
                    group.setdefault(f"{block_state}_currencies", set()).add(currency)
                height = parse_nonnegative_integer(item.get("block_height"), allow_grouped=True)
                if height is not None:
                    group["heights"].add(height)
                elapsed = parse_nonnegative_integer(item.get("block_elapsed_minutes"))
                if elapsed is not None:
                    group["elapsed_minutes"].append(elapsed)
                wallet_state = item.get("wallet_state") or item.get("wallet_state_label")
                if wallet_state:
                    group["wallet_states"].add(str(wallet_state).lower())
    if active_market and not observed_pairs:
        raise ValueError("업비트 공개 입출금 현황과 상장 종목의 일치 항목이 없습니다.")
    accepted_pairs, next_pending_pairs, next_pending_count, pair_notice = confirm_network_pair_snapshot(
        "업비트", previous_pairs, observed_pairs, pending_pairs, pending_count
    )
    if pair_notice and next_pending_pairs is not None:
        return {
            "snapshot_accepted": False,
            "observed_pairs": observed_pairs,
            "accepted_pairs": accepted_pairs,
            "pending_pairs": next_pending_pairs,
            "pending_count": next_pending_count,
            "snapshot_notice": pair_notice,
        }
    if pair_notice:
        # A repeatedly confirmed large change is now eligible for atomic replacement.
        observed_pairs = accepted_pairs
    # A partially rendered public page can still contain more than 100 rows.
    # Require broad coverage of the current market list before replacing the
    # last known-good mapping. Automated page discovery does not prove that the
    # installed Edge runtime can always render the live table; reject thin snapshots.
    market_coverage = (len(by_currency) / len(active_market)) if active_market else 1.0
    if market_coverage < 0.95:
        missing = sorted(active_market - by_currency)
        preview = ", ".join(missing[:12])
        raise ValueError(
            "업비트 공개 현황 페이지가 현재 상장 종목을 충분히 포함하지 않아 "
            f"기존 감시 연결을 보존합니다. 확인 {len(by_currency)}/{len(active_market)} "
            f"({market_coverage:.1%}), 누락 예시: {preview}"
        )
    # Commit the new snapshot only after the source has passed validation.
    # A transient empty/stale page must not erase the last known-good scope.
    for chain in chains:
        chain.pop("upbit_assets", None)
        chain.pop("upbit_public_status", None)
    for chain in chains:
        assets = pending_assets.get(chain.get("chain_id"))
        if assets:
            chain["upbit_assets"] = assets
    unmapped_pairs = sorted(observed_pairs - mapped_pairs)
    for chain_id, group in status_groups.items():
        states = group["block_states"]
        recognized_states = states.intersection({"normal", "inactive", "delayed"})
        if "inactive" in recognized_states and len(recognized_states) == 1:
            status = "inactive"
        elif "delayed" in recognized_states and len(recognized_states) == 1:
            status = "delayed"
        elif len(recognized_states) > 1:
            status = "mixed"
        elif "normal" in recognized_states:
            status = "normal"
        else:
            status = "unknown"
        chain = next((c for c in chains if c.get("chain_id") == chain_id), None)
        if chain is not None:
            chain["upbit_public_status"] = {
                "status": status,
                "network_names": sorted(group["network_names"]),
                "currencies": sorted(group["currencies"]),
                "inactive_currencies": sorted(group["inactive_currencies"]),
                "delayed_currencies": sorted(group["delayed_currencies"]),
                "heights": sorted(group["heights"]),
                "elapsed_minutes_max": max(group["elapsed_minutes"], default=None),
                "wallet_states": sorted(group["wallet_states"]),
                "source": "Upbit official public wallet-status page",
            }
    return {
        "snapshot_accepted": True,
        "observed_pairs": observed_pairs,
        "accepted_pairs": accepted_pairs,
        "pending_pairs": None,
        "pending_count": 0,
        "snapshot_notice": pair_notice,
        "asset_count": len(by_currency),
        "market_asset_count": len(market),
        "active_market_asset_count": len(active_market),
        "excluded_termination_asset_count": len(confirmed_termination_assets),
        "confirmed_termination_assets": sorted(confirmed_termination_assets),
        "withdrawal_only_asset_count": len(withdrawal_only_assets),
        "market_coverage_ratio": round(market_coverage, 4),
        "pair_count": len(observed_pairs),
        "mapped_pair_count": len(mapped_pairs),
        "unmapped_pair_count": len(unmapped_pairs),
        "unmapped_pairs": [f"{currency} / {network}" for currency, network in unmapped_pairs],
        "status_network_count": len(status_groups),
        "status_non_normal_count": sum(
            1 for group in status_groups.values()
            if "inactive" in group["block_states"] or "delayed" in group["block_states"]
        ),
        "source": "Upbit official public wallet-status page network display labels",
    }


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


def apply_bithumb_asset_networks(payload, chains, market_tickers):
    """Attach only currently listed Bithumb assets to chains using exact net_type values."""
    market = {str(ticker).strip().upper() for ticker in (market_tickers or set()) if str(ticker).strip()} - EXPLICITLY_EXCLUDED_ASSETS
    if not market:
        raise ValueError("빗썸 현재 거래지원 종목 목록을 확인하지 못했습니다.")
    if not isinstance(payload, dict) or str(payload.get("status", "")) != "0000":
        raise ValueError("빗썸 공개 네트워크 조회 응답이 올바르지 않습니다.")
    data = payload.get("data")
    rows = []
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        for currency, value in data.items():
            if isinstance(value, list):
                rows.extend({**item, "currency": item.get("currency") or currency}
                            for item in value if isinstance(item, dict))
            elif isinstance(value, dict):
                if value.get("net_type"):
                    rows.append({**value, "currency": value.get("currency") or currency})
                else:
                    rows.extend({**item, "currency": item.get("currency") or currency}
                                for item in value.values() if isinstance(item, dict))
    else:
        raise ValueError("빗썸 공개 네트워크 조회 결과에 자산 목록이 없습니다.")
    # Rebuild this exchange's live asset sets on every refresh so delisted
    # tickers cannot remain attached from an earlier snapshot. Deposit/withdrawal
    # availability does not remove a currently listed asset from block monitoring.
    def is_withdrawal_only(item):
        deposit_status = parse_nonnegative_integer(item.get("deposit_status"))
        withdrawal_status = parse_nonnegative_integer(item.get("withdrawal_status"))
        if deposit_status is None or withdrawal_status is None:
            return False
        return deposit_status == 0 and withdrawal_status == 1

    by_currency = {
        str(item.get("currency") or "").strip().upper()
        for item in rows
        if isinstance(item, dict)
        and str(item.get("currency") or "").strip().upper() in market
        and str(item.get("net_type") or "").strip()
    }
    non_withdrawal_currencies = {
        str(item.get("currency") or "").strip().upper()
        for item in rows
        if isinstance(item, dict)
        and str(item.get("currency") or "").strip().upper() in market
        and str(item.get("net_type") or "").strip()
        and not is_withdrawal_only(item)
    }
    withdrawal_only_assets = {
        str(item.get("currency") or "").strip().upper()
        for item in rows
        if isinstance(item, dict)
        and str(item.get("currency") or "").strip().upper() in market
        and is_withdrawal_only(item)
    } - non_withdrawal_currencies
    active_market = market
    pending_assets = {}
    observed_pairs = set()
    mapped_pairs = set()
    for item in rows:
        if not isinstance(item, dict):
            continue
        currency = str(item.get("currency") or "").strip().upper()
        net_type = str(item.get("net_type") or "").strip()
        if not currency or not net_type or currency not in market:
            continue
        observed_pairs.add((currency, net_type))
        chain_targets = resolve_exchange_networks({"net_type": net_type}, chains)
        # Do not infer a chain from a catalog ticker or asset symbol.
        # Only curated, explicit exchange net_type aliases (or explicit
        # multi-chain families) are eligible for monitoring.
        if chain_targets:
            for chain in chain_targets:
                pending_assets.setdefault(chain["chain_id"], set()).add(currency)
            mapped_pairs.add((currency, net_type))
    if active_market and not observed_pairs:
        raise ValueError("현재 거래지원 종목과 일치하는 빗썸 네트워크 정보가 없습니다.")
    # A successful but truncated API response must not silently replace a
    # complete last-known-good mapping with a small subset of current assets.
    market_coverage = (len(by_currency) / len(market)) if market else 1.0
    if market_coverage < 0.95:
        missing = sorted(market - by_currency)
        preview = ", ".join(missing[:12])
        raise ValueError(
            "빗썸 공개 네트워크 응답이 현재 상장 종목을 충분히 포함하지 않아 "
            f"기존 감시 연결을 보존합니다. 확인 {len(by_currency)}/{len(active_market)} "
            f"({market_coverage:.1%}), 누락 예시: {preview}"
        )
    # Commit only after validating a broad, non-empty current listing snapshot.
    for chain in chains:
        chain.pop("bithumb_assets", None)
    for chain in chains:
        assets = pending_assets.get(chain.get("chain_id"))
        if assets:
            chain["bithumb_assets"] = assets
    unmapped_pairs = sorted(observed_pairs - mapped_pairs)
    return {"asset_count": len(by_currency), "market_asset_count": len(market),
            "withdrawal_only_asset_count": len(withdrawal_only_assets),
            "market_coverage_ratio": round(market_coverage, 4),
            "mapped_pair_count": len(mapped_pairs),
            "unmapped_pair_count": len(unmapped_pairs),
            "unmapped_pairs": [f"{currency} / {net_type}" for currency, net_type in unmapped_pairs]}


def prune_exchange_assets_to_current_markets(chains, exchange, market_tickers):
    """Immediately remove delisted assets after a fresh non-empty market snapshot."""
    fields = {
        "Upbit": ("upbit_assets", "upbit_public_status"),
        "Bithumb": ("bithumb_assets", None),
    }
    if exchange not in fields:
        raise ValueError(f"Unsupported exchange: {exchange}")
    market = {
        str(ticker).strip().upper()
        for ticker in (market_tickers or set())
        if str(ticker).strip()
    } - EXPLICITLY_EXCLUDED_ASSETS
    if not market:
        raise ValueError(f"{exchange} current market snapshot is empty")
    asset_field, status_field = fields[exchange]
    removed_count = 0
    for chain in chains:
        current_assets = set(chain.get(asset_field) or set())
        if current_assets:
            retained_assets = current_assets & market
            removed_count += len(current_assets - retained_assets)
            if retained_assets:
                chain[asset_field] = retained_assets
            else:
                chain.pop(asset_field, None)
        if status_field:
            status = chain.get(status_field)
            if status:
                status_currencies = {
                    str(ticker).strip().upper()
                    for ticker in status.get("currencies", [])
                    if str(ticker).strip()
                }
                # A chain-level aggregate cannot be safely retained if any
                # contributing asset has left the current market snapshot.
                if not status_currencies or not status_currencies.issubset(market):
                    chain.pop(status_field, None)
    return removed_count


def has_valid_exchange_listing_snapshot(upbit_ready, bithumb_ready):
    """A single validated exchange snapshot is sufficient to establish safe scope."""
    return bool(upbit_ready or bithumb_ready)


def chain_is_in_exchange_scope(chain, upbit_ready, bithumb_ready):
    """Poll a mapped chain only while that specific exchange snapshot is validated."""
    return (
        (bool(upbit_ready) and bool(chain.get("upbit_assets")))
        or (bool(bithumb_ready) and bool(chain.get("bithumb_assets")))
    )


def chain_has_current_exchange_listing(chain):
    """True only when an exact current Upbit/Bithumb mapping attached a live asset."""
    return bool(chain.get("upbit_assets") or chain.get("bithumb_assets"))


def build_unmapped_network_rows(upbit_items, bithumb_items):
    """Combine unresolved pairs without implying chain verification."""
    rows = []
    for exchange, items in (("업비트", upbit_items), ("빗썸", bithumb_items)):
        for item in sorted({str(value).strip() for value in (items or []) if str(value).strip()}):
            rows.append((exchange, item, "미연결 · 감시 제외"))
    return rows


def filter_unmapped_network_rows(rows, exchange_filter="전체", query=""):
    """Filter unresolved exchange pairs without changing their unverified status."""
    selected_exchange = str(exchange_filter or "전체").strip()
    normalized_query = str(query or "").strip().casefold()
    filtered = []
    for row in rows or []:
        if not isinstance(row, (list, tuple)) or len(row) != 3:
            continue
        normalized = tuple(str(value) for value in row)
        if selected_exchange not in ("", "전체") and normalized[0] != selected_exchange:
            continue
        if normalized_query and normalized_query not in " ".join(normalized).casefold():
            continue
        filtered.append(normalized)
    return filtered


def export_unmapped_network_csv(rows, path):
    """Export the currently observed unresolved exchange pairs without assigning chains."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(["거래소", "자산 / 네트워크", "확인 상태"])
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) != 3:
                raise ValueError("Unmapped network export rows must contain exactly three fields")
            writer.writerow([str(value) for value in row])
    return destination


def load_manual_network_reviews(path):
    """Load human review notes; these records never activate chain monitoring."""
    payload = _load_json_with_backup(path)
    if not isinstance(payload, dict) or not isinstance(payload.get("entries"), list):
        return []
    valid = []
    for item in payload["entries"]:
        if not isinstance(item, dict):
            continue
        required = ("exchange", "pair", "chain_id", "chain_name", "reviewed_at")
        if any(not isinstance(item.get(key), str) or not item[key].strip() for key in required):
            continue
        if item.get("review_status") != "manual_review_recorded_not_enabled":
            continue
        valid.append({key: str(item.get(key, "")) for key in (
            "exchange", "pair", "chain_id", "chain_name", "evidence_url",
            "notes", "reviewed_at", "review_status"
        )})
    return valid


def save_manual_network_review(entry, path, known_chains):
    """Persist a candidate association as a review note, never as an active mapping."""
    if not isinstance(entry, dict):
        raise ValueError("Review entry must be an object")
    exchange = str(entry.get("exchange", "")).strip()
    pair = str(entry.get("pair", "")).strip()
    chain_id = str(entry.get("chain_id", "")).strip()
    if exchange not in ("업비트", "빗썸") or not pair:
        raise ValueError("A supported exchange and non-empty asset/network pair are required")
    chain = next((item for item in known_chains if str(item.get("chain_id", "")) == chain_id), None)
    if chain is None:
        raise ValueError("Selected chain must already exist in the verified chain catalogue")
    evidence_url = str(entry.get("evidence_url", "")).strip()
    if evidence_url:
        parsed = urlparse(evidence_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("Evidence URL must be an HTTP(S) URL")
    notes = str(entry.get("notes", "")).strip()
    if not evidence_url and not notes:
        raise ValueError("Add an evidence URL or review note before saving")
    existing = load_manual_network_reviews(path)
    record = {
        "exchange": exchange,
        "pair": pair,
        "chain_id": chain_id,
        "chain_name": str(chain.get("name", chain_id)),
        "evidence_url": evidence_url,
        "notes": notes,
        "reviewed_at": datetime.now(timezone.utc).isoformat(),
        "review_status": "manual_review_recorded_not_enabled",
    }
    existing = [item for item in existing if not (
        item["exchange"] == exchange and item["pair"] == pair
    )]
    existing.append(record)
    _atomic_save_json_with_backup({"version": 1, "entries": existing}, path)
    return record


def delete_manual_network_review(path, exchange, pair):
    """Delete only the selected local review note; never alter chain configuration."""
    existing = load_manual_network_reviews(path)
    remaining = [
        item for item in existing
        if not (item["exchange"] == str(exchange) and item["pair"] == str(pair))
    ]
    removed = len(existing) - len(remaining)
    if removed:
        _atomic_save_json_with_backup({"version": 1, "entries": remaining}, path)
    return removed


def _load_json_with_backup(path):
    """Try the primary persistence file, then its last-known-good backup."""
    primary = Path(path)
    errors = []
    for candidate in (primary, primary.with_name(primary.name + ".bak")):
        try:
            with candidate.open("r", encoding="utf-8") as handle:
                payload = json.load(handle)
            if isinstance(payload, dict) and payload.get("version") == 1:
                return payload
            errors.append(f"{candidate.name}: unsupported or invalid document")
        except FileNotFoundError:
            continue
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            errors.append(f"{candidate.name}: {exc}")
    if errors:
        logging.error("no valid persistence snapshot found: %s", "; ".join(errors))
    return None


def _atomic_save_json_with_backup(payload, path):
    """Write a new JSON file atomically while retaining the previous valid file."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    backup = destination.with_name(destination.name + ".bak")
    backup_temporary = backup.with_name(backup.name + ".tmp")
    moved_previous = False
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())

        # Only rotate a parseable version-1 document. Never promote a corrupt
        # primary file over a potentially useful backup.
        if destination.exists():
            try:
                with destination.open("r", encoding="utf-8") as handle:
                    previous = json.load(handle)
                if isinstance(previous, dict) and previous.get("version") == 1:
                    with destination.open("rb") as source, backup_temporary.open("wb") as target:
                        while True:
                            chunk = source.read(1024 * 1024)
                            if not chunk:
                                break
                            target.write(chunk)
                        target.flush()
                        os.fsync(target.fileno())
                    os.replace(backup_temporary, backup)
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                logging.warning("existing persistence file was invalid; preserving any prior backup")
        os.replace(temporary, destination)
        return True
    finally:
        for leftover in (temporary, backup_temporary):
            try:
                if leftover.exists():
                    leftover.unlink()
            except OSError:
                logging.exception("persistence temporary-file cleanup failed")


def load_market_ticker_snapshots(path=MARKET_SNAPSHOT_FILE, minimum_tickers=100):
    """Load validated exchange baselines, recovering from the backup if needed."""
    payload = _load_json_with_backup(path)
    if payload is None:
        return {}
    restored = {}
    for exchange in ("Upbit", "Bithumb"):
        raw = payload.get(exchange)
        if not isinstance(raw, list):
            continue
        tickers = {
            str(value).strip().upper()
            for value in raw
            if isinstance(value, str) and value.strip()
        }
        if len(tickers) >= int(minimum_tickers):
            restored[exchange] = tickers
    # If one exchange's entry is missing or damaged, recover only that
    # exchange from the backup without replacing a valid current entry.
    if len(restored) < 2:
        backup_path = Path(path).with_name(Path(path).name + ".bak")
        backup_payload = _load_json_with_backup(backup_path)
        if isinstance(backup_payload, dict):
            for exchange in ("Upbit", "Bithumb"):
                if exchange in restored:
                    continue
                raw = backup_payload.get(exchange)
                if isinstance(raw, list):
                    tickers = {str(value).strip().upper() for value in raw if isinstance(value, str) and value.strip()}
                    if len(tickers) >= int(minimum_tickers):
                        restored[exchange] = tickers
    return restored


def save_market_ticker_snapshots(snapshots, path=MARKET_SNAPSHOT_FILE, minimum_tickers=100):
    """Save sufficiently complete snapshots and retain the previous valid version."""
    payload = {"version": 1}
    for exchange in ("Upbit", "Bithumb"):
        tickers = {
            str(value).strip().upper()
            for value in (snapshots or {}).get(exchange, set())
            if str(value).strip()
        }
        if len(tickers) >= int(minimum_tickers):
            payload[exchange] = sorted(tickers)
    if len(payload) == 1:
        return False
    return _atomic_save_json_with_backup(payload, path)


def load_unmapped_network_snapshots(path=UNMAPPED_NETWORK_SNAPSHOTS_FILE):
    """Load last successful unmapped-pair baselines for restart-safe discovery alerts."""
    payload = _load_json_with_backup(path)
    if payload is None:
        return {}
    restored = {}
    for exchange in ("Upbit", "Bithumb"):
        raw = payload.get(exchange)
        if isinstance(raw, list):
            restored[exchange] = {
                str(value).strip()
                for value in raw
                if isinstance(value, str) and str(value).strip()
            }
    return restored


def save_unmapped_network_snapshots(snapshots, path=UNMAPPED_NETWORK_SNAPSHOTS_FILE):
    """Persist successful exchange mapping snapshots atomically, including empty sets."""
    payload = {"version": 1}
    for exchange in ("Upbit", "Bithumb"):
        if exchange not in (snapshots or {}):
            continue
        values = snapshots[exchange]
        if not isinstance(values, (set, list, tuple)):
            continue
        payload[exchange] = sorted({
            str(value).strip()
            for value in values
            if isinstance(value, str) and str(value).strip()
        })
    if len(payload) == 1:
        return False
    return _atomic_save_json_with_backup(payload, path)


def load_chain_height_baselines(path=CHAIN_HEIGHTS_FILE):
    """Load last observed heights; elapsed offline time is never restored."""
    payload = _load_json_with_backup(path)
    if payload is None:
        return {}
    heights = payload.get("heights")
    if not isinstance(heights, dict):
        backup_path = Path(path).with_name(Path(path).name + ".bak")
        payload = _load_json_with_backup(backup_path)
        heights = payload.get("heights") if isinstance(payload, dict) else None
    if not isinstance(heights, dict):
        return {}
    restored = {}
    for chain_id, value in heights.items():
        if not isinstance(chain_id, str) or not chain_id.strip():
            continue
        height = parse_nonnegative_integer(value)
        if height is not None:
            restored[chain_id.strip()] = height
    if not restored:
        backup_path = Path(path).with_name(Path(path).name + ".bak")
        backup_payload = _load_json_with_backup(backup_path)
        backup_heights = backup_payload.get("heights") if isinstance(backup_payload, dict) else None
        if isinstance(backup_heights, dict):
            for chain_id, value in backup_heights.items():
                if not isinstance(chain_id, str) or not chain_id.strip():
                    continue
                height = parse_nonnegative_integer(value)
                if height is not None:
                    restored[chain_id.strip()] = height
    return restored


def save_chain_height_baselines(heights, path=CHAIN_HEIGHTS_FILE):
    """Save current height references with a last-known-good backup."""
    normalized = {}
    for chain_id, value in (heights or {}).items():
        if not isinstance(chain_id, str) or not chain_id.strip():
            continue
        height = parse_nonnegative_integer(value)
        if height is not None:
            normalized[chain_id.strip()] = height
    if not normalized:
        return False
    return _atomic_save_json_with_backup({"version": 1, "heights": normalized}, path)


class Monitor(threading.Thread):
    def __init__(self, events, stop):
        super().__init__(daemon=True); self.events=events; self.stop=stop
        self.state={}
        self.chains=json.loads(CONFIG.read_text(encoding="utf-8"))["chains"]
        self.upbit_mapping_ready = False
        self.bithumb_mapping_ready = False
        self.client=httpx.Client(timeout=TIMEOUT, headers={"User-Agent":"ChainPulse-Windows/0.2"})
    def emit(self, kind, chain, detail):
        self.events.put((kind, chain, detail))
        try:
            new = not LOGFILE.exists()
            with LOGFILE.open("a", newline="", encoding="utf-8-sig") as f:
                w=csv.writer(f)
                if new: w.writerow(["time_utc","event","chain","ticker","detail"])
                w.writerow([datetime.now(timezone.utc).isoformat(),kind,chain["name"],chain["ticker"],detail])
        except Exception: logging.exception("event log write failed")
    def run(self):
        self.events.put(("info",None,"업비트·빗썸 현재 상장 목록 확인 중 · 확인된 네트워크만 감시합니다."))
        last_mapping_refresh = 0.0
        last_notice_refresh = -NOTICE_REFRESH_SECONDS
        NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE.update(load_notice_confirmed_delistings())
        last_upbit_page_refresh = -UPBIT_PUBLIC_REFRESH_SECONDS
        upbit_status_future = None
        saved_market_snapshots = load_market_ticker_snapshots()
        previous_upbit_market_tickers = saved_market_snapshots.get("Upbit")
        previous_bithumb_market_tickers = saved_market_snapshots.get("Bithumb")
        previous_upbit_network_pairs = load_upbit_network_pair_snapshot()
        pending_upbit_network_pairs = None
        pending_upbit_network_pair_confirmations = 0
        pending_upbit_market_tickers = None
        pending_upbit_market_confirmations = 0
        pending_bithumb_market_tickers = None
        pending_bithumb_market_confirmations = 0
        saved_unmapped_pairs = load_unmapped_network_snapshots()
        previous_upbit_unmapped_pairs = saved_unmapped_pairs.get("Upbit")
        previous_bithumb_unmapped_pairs = saved_unmapped_pairs.get("Bithumb")
        upbit_market_tickers = set(previous_upbit_market_tickers or set())
        upbit_market_ready = bool(previous_upbit_market_tickers)
        upbit_mapping_ready = False
        bithumb_mapping_ready = False
        upbit_coverage_text = "업비트 공개 네트워크 정보 확인 대기"
        saved_chain_heights = load_chain_height_baselines()
        # Back off public Canton Scan requests after HTTP 429 instead of
        # polling every 10 seconds and extending the provider rate limit.
        canton_retry_after = {}
        canton_429_count = 0
        canton_grofty_next_check = 0.0
        canton_grofty_last_detail = "Grofty Scan 보조 정보 미확인"
        # Rate-limited public explorers can use staggered, slower polling intervals.
        chain_poll_schedule = {}
        with ThreadPoolExecutor(max_workers=12) as pool, ThreadPoolExecutor(max_workers=1) as upbit_page_pool:
            while not self.stop.is_set():
                started=time.monotonic()
                now_mono=time.monotonic()
                if now_mono - last_notice_refresh >= NOTICE_REFRESH_SECONDS:
                    notice_sources = (
                        ("Bithumb", "https://api.bithumb.com/v1/notices", {"count": 20}),
                        # Upbit's web notice-list endpoint is not a documented Open API.
                        # Poll it conservatively and keep all exclusions on explicit-title matches only.
                        ("Upbit", "https://api-manager.upbit.com/api/v1/announcements",
                         {"os": "web", "page": 1, "per_page": 30, "category": "trade"}),
                    )
                    for notice_exchange, notice_url, notice_params in notice_sources:
                        try:
                            notice_response = self.client.get(
                                notice_url, params=notice_params, timeout=8.0,
                                headers={"Accept": "application/json", "User-Agent": "ChainPulse-Windows/0.2"},
                            )
                            notice_response.raise_for_status()
                            notice_payload = notice_response.json()
                            newly_confirmed = merge_notice_confirmed_delistings(
                                notice_exchange, notice_payload
                            )
                            newly_relisted = merge_explicit_relisting_notices(
                                notice_exchange, notice_payload
                            )
                            if newly_confirmed or newly_relisted:
                                save_notice_confirmed_delistings(NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE)
                            if newly_confirmed:
                                self.events.put(("listing_change", None,
                                    f"{notice_exchange} 거래지원 종료 공지 감지 · 감시 제외: "
                                    + ", ".join(newly_confirmed)))
                            if newly_relisted:
                                self.events.put(("listing_change", None,
                                    f"{notice_exchange} 재상장/거래지원 개시 공지 감지 · 감시 복구: "
                                    + ", ".join(newly_relisted)))
                        except Exception as notice_exc:
                            logging.warning("%s delisting notice refresh failed: %s",
                                            notice_exchange, notice_exc)
                    last_notice_refresh = now_mono
                if upbit_status_future is not None and upbit_status_future.done():
                    try:
                        public_rows = upbit_status_future.result()
                        if not upbit_market_ready:
                            raise ValueError("최신 업비트 상장 목록이 확인되지 않아 네트워크 매핑을 보류합니다.")
                        upbit_summary = apply_upbit_public_wallet_status(
                            public_rows, upbit_market_tickers, self.chains,
                            previous_upbit_network_pairs,
                            pending_upbit_network_pairs,
                            pending_upbit_network_pair_confirmations,
                        )
                        if not upbit_summary.get("snapshot_accepted", True):
                            pending_upbit_network_pairs = set(upbit_summary["pending_pairs"])
                            pending_upbit_network_pair_confirmations = upbit_summary["pending_count"]
                            upbit_mapping_ready = False
                            self.events.put(("info", None, upbit_summary["snapshot_notice"]))
                            upbit_status_future = None
                        previous_upbit_network_pairs = set(upbit_summary.get("observed_pairs", []))
                        try:
                            save_upbit_network_pair_snapshot(previous_upbit_network_pairs)
                        except OSError:
                            logging.exception("Upbit network-pair snapshot persistence failed")
                        pending_upbit_network_pairs = None
                        pending_upbit_network_pair_confirmations = 0
                        if upbit_summary.get("snapshot_notice"):
                            self.events.put(("info", None, upbit_summary["snapshot_notice"]))
                        upbit_mapping_ready = True
                        upbit_coverage_text = (
                            f"업비트 공식 페이지 {upbit_summary['asset_count']}개 자산 · "
                            f"{upbit_summary['mapped_pair_count']}/{upbit_summary['pair_count']}개 네트워크 연결 · "
                            f"미연결 {upbit_summary['unmapped_pair_count']}개 · "
                            f"공식페이지 지연/비활성 {upbit_summary['status_non_normal_count']}개 네트워크"
                        )
                        new_unmapped_notice = describe_new_unmapped_networks(
                            "업비트", previous_upbit_unmapped_pairs, upbit_summary["unmapped_pairs"]
                        )
                        if new_unmapped_notice:
                            self.events.put(("unmapped_change", None, new_unmapped_notice))
                        previous_upbit_unmapped_pairs = set(upbit_summary["unmapped_pairs"])
                        saved_unmapped_pairs["Upbit"] = previous_upbit_unmapped_pairs
                        try:
                            save_unmapped_network_snapshots(saved_unmapped_pairs)
                        except OSError:
                            logging.exception("Upbit unmapped-network snapshot persistence failed")
                        self.events.put(("upbit_coverage", None, (
                            upbit_coverage_text, upbit_summary["unmapped_pairs"]
                        )))
                    except Exception as page_exc:
                        upbit_mapping_ready = False
                        self.events.put(("info", None,
                            f"업비트 공개 네트워크 페이지 조회 실패 · 업비트 단독 감시 보류 · {str(page_exc)[:100]}"))
                    upbit_status_future = None
                if (upbit_status_future is None and upbit_market_ready and upbit_market_tickers
                        and now_mono - last_upbit_page_refresh >= UPBIT_PUBLIC_REFRESH_SECONDS):
                    upbit_status_future = upbit_page_pool.submit(fetch_upbit_public_wallet_status, 35)
                    last_upbit_page_refresh = now_mono
                if (now_mono - last_mapping_refresh >= MARKET_REFRESH_SECONDS
                        or ((not upbit_mapping_ready or not bithumb_mapping_ready)
                            and now_mono - last_mapping_refresh >= 60)):
                    # Refresh Upbit markets independently; a Bithumb API outage
                    # must not block the Upbit listing snapshot.
                    upbit_assets = None
                    upbit_snapshot_processed = False
                    try:
                        upbit_response = self.client.get(
                            "https://api.upbit.com/v1/market/all",
                            headers={"Accept": "application/json"},
                        )
                        upbit_response.raise_for_status()
                        upbit_markets = upbit_response.json()
                        if not isinstance(upbit_markets, list):
                            raise ValueError("업비트 현재 거래지원 종목 응답 형식이 올바르지 않습니다.")
                        raw_upbit_tickers = {
                            str(item.get("market", "")).split("-", 1)[-1].upper()
                            for item in upbit_markets
                            if isinstance(item, dict) and item.get("market")
                        }
                        if reconcile_notice_confirmed_delistings("Upbit", raw_upbit_tickers, previous_upbit_market_tickers):
                            save_notice_confirmed_delistings(NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE)
                        fresh_upbit_tickers = filter_confirmed_delisted_tickers("Upbit", raw_upbit_tickers)
                        accepted_upbit_tickers, pending_upbit_market_tickers, pending_upbit_market_confirmations, snapshot_notice = confirm_market_ticker_snapshot(
                            "업비트", previous_upbit_market_tickers, fresh_upbit_tickers,
                            pending_upbit_market_tickers, pending_upbit_market_confirmations,
                        )
                        upbit_snapshot_processed = True
                        if snapshot_notice:
                            self.events.put(("info", None, snapshot_notice))
                        fresh_upbit_tickers = accepted_upbit_tickers
                        listing_change = describe_market_listing_changes(
                            "업비트", previous_upbit_market_tickers, fresh_upbit_tickers
                        )
                        if listing_change:
                            self.events.put(("listing_change", None, listing_change))
                        previous_upbit_market_tickers = set(fresh_upbit_tickers)
                        saved_market_snapshots["Upbit"] = set(fresh_upbit_tickers)
                        try:
                            save_market_ticker_snapshots(saved_market_snapshots)
                        except OSError:
                            logging.exception("Upbit market snapshot persistence failed")
                        upbit_market_tickers = fresh_upbit_tickers
                        upbit_market_ready = True
                        upbit_mapping_ready = False
                        last_upbit_page_refresh = now_mono - UPBIT_PUBLIC_REFRESH_SECONDS
                        # Do not mutate the last-known-good network mapping here.
                        # apply_upbit_public_wallet_status() atomically replaces it only
                        # after the official page passes its coverage validation.
                        upbit_assets = len(upbit_market_tickers)
                    except Exception as upbit_market_exc:
                        if not upbit_snapshot_processed:
                            pending_upbit_market_tickers = None
                            pending_upbit_market_confirmations = 0
                        upbit_market_ready = bool(previous_upbit_market_tickers)
                        upbit_mapping_ready = False
                        self.events.put(("info", None,
                            f"업비트 현재 상장 목록 조회 실패 · 업비트 단독 감시 보류 · {str(upbit_market_exc)[:80]}"))
                    bithumb_snapshot_processed = False
                    try:
                        bithumb_market_response = self.client.get(
                            "https://api.bithumb.com/v1/market/all",
                            params={"isDetails": "false"},
                            headers={"Accept": "application/json"},
                        )
                        bithumb_market_response.raise_for_status()
                        bithumb_markets = bithumb_market_response.json()
                        if not isinstance(bithumb_markets, list):
                            raise ValueError("빗썸 현재 거래지원 종목 응답 형식이 올바르지 않습니다.")
                        raw_bithumb_tickers = {
                            str(item.get("market", "")).split("-", 1)[-1].upper()
                            for item in bithumb_markets
                            if isinstance(item, dict) and item.get("market")
                        }
                        if reconcile_notice_confirmed_delistings("Bithumb", raw_bithumb_tickers, previous_bithumb_market_tickers):
                            save_notice_confirmed_delistings(NOTICE_CONFIRMED_DELISTINGS_BY_EXCHANGE)
                        bithumb_market_tickers = filter_confirmed_delisted_tickers("Bithumb", raw_bithumb_tickers)
                        accepted_bithumb_tickers, pending_bithumb_market_tickers, pending_bithumb_market_confirmations, snapshot_notice = confirm_market_ticker_snapshot(
                            "빗썸", previous_bithumb_market_tickers, bithumb_market_tickers,
                            pending_bithumb_market_tickers, pending_bithumb_market_confirmations,
                        )
                        bithumb_snapshot_processed = True
                        if snapshot_notice:
                            self.events.put(("info", None, snapshot_notice))
                        bithumb_market_tickers = accepted_bithumb_tickers
                        listing_change = describe_market_listing_changes(
                            "빗썸", previous_bithumb_market_tickers, bithumb_market_tickers
                        )
                        if listing_change:
                            self.events.put(("listing_change", None, listing_change))
                        previous_bithumb_market_tickers = set(bithumb_market_tickers)
                        saved_market_snapshots["Bithumb"] = set(bithumb_market_tickers)
                        try:
                            save_market_ticker_snapshots(saved_market_snapshots)
                        except OSError:
                            logging.exception("Bithumb market snapshot persistence failed")
                        # Bithumb mappings are replaced atomically by
                        # apply_bithumb_asset_networks() only after its response passes
                        # the current-market coverage check. Keep old mappings on errors.
                        response = self.client.get("https://api.bithumb.com/public/assetsstatus/multichain/ALL")
                        response.raise_for_status()
                        mapping_summary = apply_bithumb_asset_networks(
                            response.json(), self.chains, bithumb_market_tickers
                        )
                        new_unmapped_notice = describe_new_unmapped_networks(
                            "빗썸", previous_bithumb_unmapped_pairs, mapping_summary.get("unmapped_pairs", [])
                        )
                        if new_unmapped_notice:
                            self.events.put(("unmapped_change", None, new_unmapped_notice))
                        previous_bithumb_unmapped_pairs = set(mapping_summary.get("unmapped_pairs", []))
                        saved_unmapped_pairs["Bithumb"] = previous_bithumb_unmapped_pairs
                        try:
                            save_unmapped_network_snapshots(saved_unmapped_pairs)
                        except OSError:
                            logging.exception("Bithumb unmapped-network snapshot persistence failed")
                        bithumb_mapping_ready = True
                        upbit_note = (
                            f"업비트 공개 상장 자산 {upbit_assets}개 · {upbit_coverage_text}"
                            if upbit_assets is not None else
                            "업비트 공개 상장 목록 조회 실패 · 공개 네트워크 미확인"
                        )
                        self.events.put(("coverage", None, (
                            f"{upbit_note}  |  "
                            f"빗썸 공개 확인 자산 {mapping_summary['asset_count']}/{mapping_summary['market_asset_count']}개 "
                            f"({mapping_summary['market_coverage_ratio']:.1%}) · "
                            f"등록 네트워크 연결 {mapping_summary['mapped_pair_count']}개 · "
                            f"미연결 자산-네트워크 조합 {mapping_summary['unmapped_pair_count']}개",
                            mapping_summary.get("unmapped_pairs", [])
                        )))
                        self.events.put(("info", None,
                            "거래소 매핑 현황 갱신 완료 · 미확인 자산은 자동으로 감시 완료 처리하지 않습니다."))
                    except Exception as mapping_exc:
                        if not bithumb_snapshot_processed:
                            pending_bithumb_market_tickers = None
                            pending_bithumb_market_confirmations = 0
                        # Fail closed for Bithumb-only chains when the latest
                        # network mapping could not be validated. Upbit remains
                        # independently eligible only with a fresh market + page snapshot.
                        bithumb_mapping_ready = False
                        self.events.put(("info", None,
                            f"빗썸 공개 네트워크 연결 조회 실패 · 빗썸 단독 매핑 감시 보류 · {str(mapping_exc)[:100]}"))
                    last_mapping_refresh = now_mono
                # Publish validation state for the UI. Last-known-good mappings stay
                # stored for recovery, but are not presented as currently verified.
                self.upbit_mapping_ready = upbit_mapping_ready
                self.bithumb_mapping_ready = bithumb_mapping_ready
                eligible_chains = []
                monitoring_scope_ids = []
                for chain in self.chains:
                    if not chain_is_in_exchange_scope(chain, upbit_mapping_ready, bithumb_mapping_ready):
                        continue
                    monitoring_scope_ids.append(chain["chain_id"])
                    # Initia and any other officially halted chain remain visible in
                    # the UI, but RPC polling is paused until incident metadata is
                    # explicitly cleared after an official restart notice.
                    if chain_polling_suppressed_by_official_incident(chain):
                        continue
                    if chain["chain_id"] == "canton" and now_mono < canton_retry_after.get("canton", 0):
                        continue
                    interval = max(float(POLL_SECONDS), float(chain.get("poll_interval_seconds", POLL_SECONDS)))
                    if interval <= POLL_SECONDS:
                        eligible_chains.append(chain)
                        continue
                    key = chain["chain_id"]
                    if key not in chain_poll_schedule:
                        offset = max(0.0, float(chain.get("poll_offset_seconds", 0)))
                        chain_poll_schedule[key] = started + offset
                    if now_mono >= chain_poll_schedule[key]:
                        eligible_chains.append(chain)
                        chain_poll_schedule[key] = now_mono + interval
                self.events.put(("scope", None, {
                    "monitored": [chain["chain_id"] for chain in self.chains],
                    "eligible": monitoring_scope_ids,
                }))
                futures=[pool.submit(read_chain,self.client,c) for c in eligible_chains]
                for future in as_completed(futures):
                    if self.stop.is_set(): break
                    try: c,good,errors=future.result()
                    except Exception as exc:
                        self.events.put(("info",None,f"감시 작업 오류: {str(exc)[:120]}")); continue
                    provider_label = c.get("provider_label", "RPC")
                    if not good:
                        if c["chain_id"] == "canton" and any("429" in e or "Too Many Requests" in e for e in errors):
                            canton_429_count = min(canton_429_count + 1, 5)
                            retry_header = next((e.split("Retry-After=", 1)[1].strip() for e in errors if "Retry-After=" in e), "")
                            provider_wait = parse_retry_after_seconds(retry_header)
                            retry_seconds = max(provider_wait, min(300, 30 * (2 ** (canton_429_count - 1))))
                            canton_retry_after["canton"] = time.monotonic() + retry_seconds
                            if now_mono >= canton_grofty_next_check:
                                canton_grofty_next_check = now_mono + 60
                                try:
                                    canton_grofty_last_detail = canton_grofty_status(self.client)
                                except Exception as grofty_exc:
                                    canton_grofty_last_detail = f"Grofty Scan 보조 확인 실패: {str(grofty_exc)[:90]}"
                            detail = (
                                f"RPC 요청 제한(HTTP 429) · {retry_seconds}초 후 재시도 · "
                                "API 제공자 제한이며 체인 중단 증거 아님 · "
                                + canton_grofty_last_detail
                            )
                            self.events.put(("error",c,detail))
                        # RPC unavailability is not proof of a chain halt. Preserve the
                        # last verified progress timestamp and any existing halt state.
                        # On recovery, compare fresh heights before deciding whether progress
                        # occurred during the blind interval.
                        previous=self.state.get(c["chain_id"])
                        mark_rpc_gap_state(previous)
                        if c["chain_id"] == "canton" and any("429" in e or "Too Many Requests" in e for e in errors):
                            # Keep the explicit rate-limit status above; do not overwrite it
                            # with the generic RPC connection message in the same cycle.
                            pass
                        else:
                            self.events.put(("error",c,provider_label+" 응답 실패: "+(errors[0] if errors else "알 수 없는 오류")+" · 마지막 확인 높이 기준 감시 타이머 유지 · 연결 복구 후 재판정"))
                        continue
                    if c["chain_id"] == "canton":
                        canton_429_count = 0
                        canton_retry_after.pop("canton", None)
                    height, agreeing = rpc_consensus(good)
                    metric_label = c.get("progress_label", "높이")
                    now=time.monotonic(); key=c["chain_id"]
                    if should_defer_stall_assessment(len(good), agreeing):
                        # A disagreement interrupts any consecutive lower-tip reorg
                        # confirmation; stale partial evidence must not survive it.
                        reset_rpc_height_rollback_candidate(self.state.get(key))
                        # Conflicting multi-provider tips are not sufficient evidence
                        # for a chain halt. Wait for agreement before changing the
                        # progress clock or issuing a halt alert.
                        self.events.put(("warn",c,f"{provider_label} {metric_label} 불일치 · 중단 판정 보류 · 응답 {good}"))
                        continue
                    if is_expected_terminal_state(c, height):
                        self.state[key]={"height":height,"changed":now,"stalls":0,"halt":False}
                        self.events.put(("expected_frozen",c,f"예정된 네트워크 동결 확인 · 최종 높이 {height:,} · 중단 경보 제외"))
                        continue
                    if key not in self.state:
                        # After a restart, retain only the previous height as a reference.
                        # Time while ChainPulse was closed must never count toward a stall.
                        had_saved_height = key in saved_chain_heights
                        tip_timestamp = None if had_saved_height else rpc_latest_block_timestamp(self.client, c, height)
                        initial_age = 0.0
                        if tip_timestamp is not None:
                            initial_age = max(0.0, datetime.now(timezone.utc).timestamp() - tip_timestamp)
                        prior_saved_height = saved_chain_heights.get(key)
                        self.state[key] = {
                            "height": height, "changed": now - initial_age, "stalls": 0,
                            "halt": False, "confirmed": False, "rpc_lost": False,
                            "initial_tip_timestamp": tip_timestamp,
                            "initial_tip_age_seconds": initial_age if tip_timestamp is not None else None,
                        }
                        saved_chain_heights[key] = height
                        try:
                            save_chain_height_baselines(saved_chain_heights)
                        except OSError:
                            logging.exception("initial chain height baseline persistence failed")
                        if prior_saved_height is not None and height < prior_saved_height:
                            self.events.put(("warn", c, f"프로그램 재시작 전 저장 높이 {prior_saved_height:,}보다 현재 RPC 높이 {height:,}가 낮습니다 · 재구성/노드 불일치 여부 확인 필요 · 새 기준점으로 감시 시작"))
                    s=self.state[key]
                    # A chain does not need to produce a block every 10-second poll.
                    # Once forward progress has been observed, keep its healthy state
                    # between blocks; only the independent stall threshold can change it.
                    s.setdefault("confirmed", False)
                    # Clear the RPC-gap marker on the first successful observation,
                    # while retaining it locally to qualify a possible recovery event.
                    rpc_was_lost=s.get("rpc_lost",False)
                    if rpc_was_lost and height == s["height"]:
                        if recover_rpc_gap_state(s, height, now):
                            self.events.put(("warn",c,f"{provider_label} 연결 복구 · 높이 {height:,} 변화 없음 · 관측 불가 시간은 중단 시간에서 제외하고 새로 확인"))
                    else:
                        s["rpc_lost"]=False
                    if height>s["height"]:
                        was=s["halt"]
                        saved_chain_heights[key] = height
                        try:
                            save_chain_height_baselines(saved_chain_heights)
                        except OSError:
                            logging.exception("chain height baseline persistence failed")
                        downtime=now-s["changed"]
                        s.update(height=height,changed=now,stalls=0,halt=False,confirmed=True,rpc_lost=False,alert_stage=0, halt_independence_verified=False,
                                 initial_tip_timestamp=None,initial_tip_age_seconds=None)
                        s.pop("rollback_candidate_height", None)
                        s["rollback_candidate_observations"] = 0
                        # Close any stale halt popup once forward progress is observed.
                        # If RPC visibility was lost, explicitly avoid claiming an exact
                        # recovery time or duration because progress may have resumed
                        # at any point during that observation gap.
                        if was:
                            self.emit(
                                "복구", c,
                                recovery_event_detail(metric_label, height, downtime, rpc_was_lost),
                            )
                        self.events.put(("ok",c,f"블록 진행 확인 · {metric_label} {height:,} · {provider_label} {len(good)}/{len(c.get('rpc_endpoints',[]))}"))
                    elif height<s["height"]:
                        # Ignore isolated stale/lower tips. A sustained lower tip agreed
                        # by multiple RPC endpoints may represent a real chain reorg;
                        # after three consecutive agreeing samples, adopt it as a new
                        # baseline so the monitor can detect subsequent forward progress.
                        rollback = record_rpc_height_rollback(
                            s, height, agreeing, responding=len(good),
                            independent_quorum=bool(c.get("reorg_quorum_enabled", False)),
                        )
                        if rollback["accepted"]:
                            previous_height = adopt_verified_reorg_height(s, height)
                            # A lower reorg baseline is not forward block production.
                            # Preserve changed/stalls/halt/alert_stage until a higher
                            # block is observed, so dismissing a popup or accepting a
                            # reorg cannot restart the same stall-alert cycle.
                            self.events.put(("warn",c,f"{metric_label} 복수 RPC 하향 높이 {height:,} 3회 일치 · 기존 {previous_height:,}에서 재구성 기준점 갱신 · 새 블록 진행 확인 대기"))
                        else:
                            verified_height = rollback["verified_height"]
                            quorum_note = (
                                f"독립 RPC 합의 {rollback['observations']}/3"
                                if rollback["independent_quorum"]
                                else "독립 RPC 운영자 합의 미검증 · 재구성 자동수용 보류"
                            )
                            self.events.put(("warn",c,f"{metric_label} 역행/지연 응답 감지 · 기존 확인 높이 {verified_height:,} 유지 · 새 응답 {height:,} · {quorum_note} · 재확인 필요"))
                    else:
                        s.pop("rollback_candidate_height", None)
                        s["rollback_candidate_observations"] = 0
                        s["stalls"]+=1; elapsed=now-s["changed"]
                        threshold = stall_threshold_seconds(c)
                        tip_age_detail = (
                            f" · 최신 블록 시각 기준 경과 {int(elapsed // 60)}분"
                            if s.get("initial_tip_timestamp") is not None else ""
                        )
                        confidence = s.get("halt_confidence")
                        activity_gate_reason = activity_dependent_blocking_reason(c)
                        next_alert_stage = next_chain_stall_alert_stage(c, elapsed, s["stalls"], s.get("alert_stage", 0))
                        if next_alert_stage == 1:
                            independence_verified = bool(
                                rpc_provider_audit(c, responding=len(good))["independence_verified"]
                            )
                            confidence = rpc_agreement_confidence(
                                len(good), agreeing,
                                provider_independence_verified=independence_verified,
                            )
                            s["halt_confidence"] = confidence
                            s["halt_independence_verified"] = halt_confirmation_verified(
                                c, responding=len(good), agreeing=agreeing
                            )
                            s["halt"] = True
                            s["alert_stage"] = 1
                            self.emit("중단 의심",c,f"{metric_label} {height:,} 변화 없음 {elapsed:.0f}초{tip_age_detail} · {confidence}")
                            self.events.put(("halt",c,f"STAGE1|블록 생성 중단 의심 · {stall_threshold_minutes(c)}분 이상 블록 없음 · {metric_label} {height:,}{tip_age_detail} · {confidence}"))
                        elif next_alert_stage == 2:
                            s["alert_stage"] = 2
                            current_independence = bool(
                                rpc_provider_audit(c, responding=len(good))["independence_verified"]
                            )
                            # Refresh the displayed evidence at stage two; do not carry
                            # the stage-one confidence text into a later decision.
                            confidence = rpc_agreement_confidence(
                                len(good), agreeing,
                                provider_independence_verified=current_independence,
                            )
                            s["halt_confidence"] = confidence
                            confirmed = halt_confirmation_verified(
                                c, responding=len(good), agreeing=agreeing
                            )
                            s["halt_independence_verified"] = confirmed
                            second_threshold_minutes = stall_second_threshold_minutes(c)
                            title = "블록 생성 중단 확정" if confirmed else f"블록 생성 {second_threshold_minutes}분 지연 · 중단 미확정"
                            self.emit("중단 확정" if confirmed else "장기 지연",c,f"{metric_label} {height:,} 변화 없음 {elapsed:.0f}초{tip_age_detail} · {confidence or 'RPC 근거 부족'}")
                            self.events.put(("halt",c,f"STAGE2|{title} · {second_threshold_minutes}분 이상 블록 없음 · {metric_label} {height:,}{tip_age_detail} · {confidence or 'RPC 근거 부족'}"))
                        elif activity_gate_reason:
                            self.events.put(("activity_limited",c,f"{activity_gate_reason} · {metric_label} {height:,} · {provider_label} {len(good)}/{len(c.get('rpc_endpoints',[]))}"))
                        elif s.get("confirmed"):
                            # Retain verified progress status between legitimate block intervals.
                            self.events.put(("ok",c,f"블록 진행 확인 · {metric_label} {height:,} · 다음 블록 대기 중 · {provider_label} {len(good)}/{len(c.get('rpc_endpoints',[]))}"))
                        else:
                            self.events.put(("pending",c,f"초기 높이 확보 · 첫 블록 진행 확인 대기 · {metric_label} {height:,} · {provider_label} {len(good)}/{len(c.get('rpc_endpoints',[]))}"))
                self.stop.wait(max(1,POLL_SECONDS-(time.monotonic()-started)))
        self.client.close()
        self.events.put(("info",None,"감시가 중지되었습니다."))

class App:
    def __init__(self, root):
        self.root=root; root.title("ChainPulse · 블록 생성 감시"); root.geometry("1080x660")
        self.events=queue.Queue(); self.stop=threading.Event(); self.monitor=None; self.notice_monitor=None
        self.rows={}; self.chain_by_id={}; self.last_alert={}; self.displayed_halt_stages={}; self.active_halt_status={}; self.alert_windows={}; self.displayed_official_incidents=set(); self.official_incident_recovery_observed=set(); self.unmapped_bithumb=[]; self.unmapped_upbit=[]; self.coverage_base_text=""; self.upbit_coverage_text=""
        top=ttk.Frame(root,padding=10); top.pack(fill="x")
        ttk.Label(top,text="ChainPulse · 업비트·빗썸 관련 네트워크 감시",font=("맑은 고딕",14,"bold")).pack(side="left")
        # Keep the main screen focused on the two actions used during normal operation.
        # Optional API-key configuration and diagnostic test handlers remain available
        # internally, but are intentionally not exposed as everyday toolbar buttons.
        self.start_btn=ttk.Button(top,text="감시 시작",command=self.start); self.start_btn.pack(side="right",padx=4)
        self.stop_btn=ttk.Button(top,text="감시 중지",command=self.pause,state="disabled"); self.stop_btn.pack(side="right",padx=4)
        self.summary=ttk.Label(root,text="시작을 누르면 감시를 시작합니다.",padding=(10,0)); self.summary.pack(anchor="w")
        self.coverage_label=ttk.Label(root,text="거래소 연결 범위: 감시 시작 후 공개 상장 목록과 확인된 네트워크 연결 수를 표시합니다.",wraplength=1040,foreground="#555",padding=(10,2)); self.coverage_label.pack(anchor="w")
        # Detailed mapping/review screens are intentionally kept out of the
        # everyday dashboard to avoid distracting non-technical users.
        ttk.Label(root,text="중요: 아래 목록은 프로그램에 등록된 네트워크만 감시합니다. 거래소 상장 코인 전체의 입출금 네트워크가 확인된 것은 아니며, 매핑이 확인되지 않은 코인은 감시 대상에 포함되지 않을 수 있습니다.",wraplength=1040,foreground="#9a5b00",padding=(10,4)).pack(anchor="w")
        cols=("chain","ticker","status","detail")
        self.tree=ttk.Treeview(root,columns=cols,show="headings",height=24)
        for col,title in [("chain","네트워크 / 자산"),("ticker","티커"),("status","상태"),("detail","상세 정보")]:
            self.tree.heading(col,text=title)
        self.tree.pack(fill="both",expand=True,padx=10,pady=10)
        self.tree.bind("<Configure>", self.resize_dashboard_columns, add="+")
        self.root.after_idle(lambda: self.resize_dashboard_columns())
        self.tree.bind("<Double-1>", self.open_selected_block_explorer)
        self.tree.tag_configure("halt",foreground="#b00020")
        self.tree.tag_configure("halt_suspected",foreground="#7c2d12",background="#fed7aa")  # Orange stage-1 suspected-halt highlight.
        self.tree.tag_configure("halt_unconfirmed",foreground="#581c87",background="#e9d5ff")
        # Purple stage-2 unconfirmed highlight.
        self.tree.tag_configure("halt_confirmed",foreground="#ffffff",background="#b00020")
        self.tree.tag_configure("official_halt",foreground="#ffffff",background="#8b0000")
        self.tree.tag_configure("official_recovery",foreground="#14532d",background="#bbf7d0")
        self.tree.tag_configure("ok",foreground="#167c3a")
        self.tree.tag_configure("unmapped",foreground="#9a5b00")
        self.tree.tag_configure("candidate",foreground="#8a6d00")
        ttk.Label(root,text=f"10초마다 블록 높이 확인 · 체인별 기준시간 동안 변화가 없으면 경고 (최소 10분) · 기록: {LOGFILE}",padding=8).pack(anchor="w")
        self.root.after(300,self.drain); self.root.protocol("WM_DELETE_WINDOW",self.close)
    def resize_dashboard_columns(self, event=None):
        """Keep ticker space generous while preserving readable status/detail columns."""
        if not hasattr(self, "tree"):
            return
        widths = dashboard_column_widths(event.width if event is not None else self.tree.winfo_width())
        for column, width in widths.items():
            self.tree.column(column, width=width, minwidth=min(width, 90), stretch=(column == "detail"))

    def open_selected_block_explorer(self, event=None):
        selection = self.tree.selection()
        if not selection:
            return
        row_id = selection[0]
        chain_id = next((key for key, item_id in self.rows.items() if item_id == row_id), None)
        chain = self.chain_by_id.get(chain_id)
        if not chain:
            return
        url = configured_block_explorer_url(chain)
        if not url:
            messagebox.showinfo(
                "블록 탐색기 링크 준비 중",
                f"{chain.get('name', chain_id)}의 검증된 블록 탐색기 주소가 아직 등록되지 않았습니다.\n"
                "잘못된 사이트로 연결되지 않도록 임의 주소는 열지 않습니다."
            )
            return
        try:
            if not webbrowser.open(url, new=2):
                raise RuntimeError("기본 브라우저를 열지 못했습니다.")
        except Exception as exc:
            messagebox.showerror("브라우저 열기 실패", f"블록 탐색기 주소를 열지 못했습니다.\n{exc}")

    def show_unmapped_all(self):
        """Show both exchanges unresolved pairs in one searchable list."""
        rows = build_unmapped_network_rows(self.unmapped_upbit, self.unmapped_bithumb)
        win = tk.Toplevel(self.root)
        win.title("업비트·빗썸 미연결 네트워크 전체 목록")
        win.geometry("760x540")
        win.transient(self.root)
        ttk.Label(win, text="거래소에서 확인됐지만 프로그램의 네트워크 설정과 연결되지 않은 조합입니다. 모두 미연결·감시 제외 상태이며, 블록 중단을 뜻하지 않습니다. 네트워크를 추측해 자동 추가하지 않습니다.", wraplength=720, padding=12).pack(anchor="w")
        search_var = tk.StringVar()
        exchange_var = tk.StringVar(value="전체")
        search_frame = ttk.Frame(win, padding=(12, 0, 12, 8))
        search_frame.pack(fill="x")
        ttk.Label(search_frame, text="거래소").pack(side="left", padx=(0, 6))
        exchange_filter = ttk.Combobox(
            search_frame, textvariable=exchange_var, state="readonly",
            values=("전체", "업비트", "빗썸"), width=8
        )
        exchange_filter.pack(side="left", padx=(0, 12))
        ttk.Label(search_frame, text="검색").pack(side="left", padx=(0, 8))
        search_entry = ttk.Entry(search_frame, textvariable=search_var)
        search_entry.pack(side="left", fill="x", expand=True)
        columns = ("exchange", "pair", "state")
        listing = ttk.Treeview(win, columns=columns, show="headings", height=18)
        listing.heading("exchange", text="거래소")
        listing.heading("pair", text="자산 / 네트워크")
        listing.heading("state", text="확인 상태")
        listing.column("exchange", width=90, anchor="w")
        listing.column("pair", width=430, anchor="w")
        listing.column("state", width=180, anchor="w")
        listing.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        count_label = ttk.Label(win, padding=(12, 0, 12, 8))
        count_label.pack(anchor="w")

        def refresh_rows(*_):
            visible = filter_unmapped_network_rows(rows, exchange_var.get(), search_var.get())
            listing.delete(*listing.get_children())
            for row in visible:
                listing.insert("", "end", values=row)
            upbit_count = sum(1 for row in rows if row[0] == "업비트")
            bithumb_count = sum(1 for row in rows if row[0] == "빗썸")
            count_label.configure(
                text=(
                    f"전체 {len(rows)}개 (업비트 {upbit_count} · 빗썸 {bithumb_count})"
                    f" · 현재 결과 {len(visible)}개"
                ) if rows else "미연결 항목이 없거나 아직 거래소 조회가 완료되지 않았습니다."
            )

        search_var.trace_add("write", refresh_rows)
        exchange_var.trace_add("write", refresh_rows)
        refresh_rows()
        actions = ttk.Frame(win, padding=(12, 0, 12, 12))
        actions.pack(fill="x")
        def save_csv():
            if not rows:
                messagebox.showinfo("CSV 저장", "저장할 미연결 항목이 없습니다.", parent=win)
                return
            destination = filedialog.asksaveasfilename(
                parent=win, title="미연결 네트워크 CSV 저장",
                defaultextension=".csv", initialfile="ChainPulse-미연결-네트워크.csv",
                filetypes=[("CSV 파일", "*.csv"), ("모든 파일", "*.*")]
            )
            if not destination:
                return
            try:
                export_unmapped_network_csv(rows, destination)
            except (OSError, ValueError) as exc:
                messagebox.showerror("CSV 저장 실패", f"파일을 저장하지 못했습니다.\n{exc}", parent=win)
                return
            messagebox.showinfo("CSV 저장 완료", f"미연결 항목 {len(rows)}개를 저장했습니다.\n{destination}", parent=win)
        def record_review():
            selected = listing.selection()
            if not selected:
                messagebox.showinfo("수동 검토 기록", "먼저 목록에서 네트워크 항목 하나를 선택하세요.", parent=win)
                return
            exchange, pair, _state = listing.item(selected[0], "values")
            review_win = tk.Toplevel(win)
            review_win.title("네트워크 수동 검토 기록")
            review_win.geometry("600x390")
            review_win.transient(win)
            review_win.grab_set()
            ttk.Label(
                review_win,
                text=f"{exchange} · {pair}\\n아래 선택은 검토 후보 기록일 뿐입니다. 감시 네트워크에 자동 등록되지 않습니다.",
                wraplength=560, padding=12
            ).pack(anchor="w")
            catalogue = json.loads(CONFIG.read_text(encoding="utf-8")).get("chains", [])
            options = sorted(
                [(f"{item.get('name', '')} ({item.get('ticker', '')}) · {item.get('chain_id', '')}",
                  str(item.get("chain_id", ""))) for item in catalogue if item.get("chain_id")],
                key=lambda item: item[0].casefold()
            )
            display_to_id = {label: chain_id for label, chain_id in options}
            ttk.Label(review_win, text="기존 네트워크 카탈로그에서 후보 선택", padding=(12, 4)).pack(anchor="w")
            candidate_var = tk.StringVar(value=options[0][0] if options else "")
            candidate_box = ttk.Combobox(
                review_win, textvariable=candidate_var, state="readonly",
                values=[label for label, _ in options], width=82
            )
            candidate_box.pack(fill="x", padx=12)
            ttk.Label(review_win, text="공식 근거 URL (선택)", padding=(12, 8, 12, 2)).pack(anchor="w")
            evidence_var = tk.StringVar()
            ttk.Entry(review_win, textvariable=evidence_var).pack(fill="x", padx=12)
            ttk.Label(review_win, text="검토 메모 (URL이 없으면 필수)", padding=(12, 8, 12, 2)).pack(anchor="w")
            notes_box = tk.Text(review_win, height=4, wrap="word")
            notes_box.pack(fill="both", expand=True, padx=12)
            buttons = ttk.Frame(review_win, padding=12)
            buttons.pack(fill="x")
            def save_review():
                chain_id = display_to_id.get(candidate_var.get())
                try:
                    record = save_manual_network_review({
                        "exchange": exchange, "pair": pair, "chain_id": chain_id,
                        "evidence_url": evidence_var.get(),
                        "notes": notes_box.get("1.0", "end").strip(),
                    }, MANUAL_NETWORK_REVIEWS_FILE, catalogue)
                except (OSError, ValueError) as exc:
                    messagebox.showerror("검토 기록 실패", str(exc), parent=review_win)
                    return
                messagebox.showinfo(
                    "검토 기록 저장",
                    f"{record['chain_name']} 후보를 기록했습니다.\\n감시 대상에는 추가되지 않았습니다.",
                    parent=review_win
                )
                review_win.destroy()
                refresh_rows()
            ttk.Button(buttons, text="검토 기록 저장", command=save_review).pack(side="left")
            ttk.Button(buttons, text="취소", command=review_win.destroy).pack(side="right")

        reviewed_count = len(load_manual_network_reviews(MANUAL_NETWORK_REVIEWS_FILE))
        ttk.Button(actions, text=f"선택 항목 검토 기록 ({reviewed_count}건 저장됨)", command=record_review).pack(side="left", padx=(8, 0))
        ttk.Button(actions, text="CSV로 저장", command=save_csv).pack(side="left")
        ttk.Button(actions, text="닫기", command=win.destroy).pack(side="right")
        search_entry.focus_set()

    def show_manual_review_records(self):
        """Browse, edit, and delete local review notes without enabling monitoring."""
        win = tk.Toplevel(self.root)
        win.title("저장된 수동 네트워크 검토 기록")
        win.geometry("900x560")
        win.transient(self.root)
        ttk.Label(
            win,
            text="이 기록은 사람이 검토한 후보와 근거를 보관하는 용도입니다. 여기서 수정하거나 삭제해도 실제 감시 네트워크 설정은 바뀌지 않습니다.",
            wraplength=860, padding=12
        ).pack(anchor="w")
        columns = ("exchange", "pair", "chain", "evidence", "date")
        listing = ttk.Treeview(win, columns=columns, show="headings", height=18)
        for column, heading, width in (
            ("exchange", "거래소", 75), ("pair", "자산 / 네트워크", 190),
            ("chain", "검토 후보", 190), ("evidence", "근거 URL / 메모", 300),
            ("date", "기록일(UTC)", 130),
        ):
            listing.heading(column, text=heading)
            listing.column(column, width=width, anchor="w")
        listing.pack(fill="both", expand=True, padx=12, pady=8)
        count_label = ttk.Label(win, padding=(12, 0, 12, 8))
        count_label.pack(anchor="w")

        def refresh():
            records = load_manual_network_reviews(MANUAL_NETWORK_REVIEWS_FILE)
            listing.delete(*listing.get_children())
            for index, record in enumerate(records):
                evidence = record.get("evidence_url") or record.get("notes", "")
                listing.insert("", "end", iid=str(index), values=(
                    record["exchange"], record["pair"], record["chain_name"],
                    evidence, record["reviewed_at"][:19].replace("T", " ")
                ))
            count_label.configure(text=f"저장된 검토 기록 {len(records)}건 · 모두 감시 미등록 상태")

        def edit_selected():
            selected = listing.selection()
            if not selected:
                messagebox.showinfo("검토 기록 수정", "먼저 수정할 기록을 선택하세요.", parent=win)
                return
            records = load_manual_network_reviews(MANUAL_NETWORK_REVIEWS_FILE)
            index = int(selected[0])
            if index >= len(records):
                refresh()
                return
            record = records[index]
            catalogue = json.loads(CONFIG.read_text(encoding="utf-8")).get("chains", [])
            options = sorted(
                [(f"{item.get('name', '')} ({item.get('ticker', '')}) · {item.get('chain_id', '')}",
                  str(item.get("chain_id", ""))) for item in catalogue if item.get("chain_id")],
                key=lambda item: item[0].casefold()
            )
            display_to_id = {label: chain_id for label, chain_id in options}
            id_to_display = {chain_id: label for label, chain_id in options}
            editor = tk.Toplevel(win)
            editor.title("수동 검토 기록 수정")
            editor.geometry("600x390")
            editor.transient(win)
            editor.grab_set()
            ttk.Label(
                editor, text=f"{record['exchange']} · {record['pair']}\\n후보 변경은 기록만 수정하며 감시 설정에는 반영되지 않습니다.",
                wraplength=560, padding=12
            ).pack(anchor="w")
            ttk.Label(editor, text="검토 후보", padding=(12, 4)).pack(anchor="w")
            candidate_var = tk.StringVar(value=id_to_display.get(record["chain_id"], options[0][0] if options else ""))
            candidate_box = ttk.Combobox(
                editor, textvariable=candidate_var, state="readonly",
                values=[label for label, _ in options], width=82
            )
            candidate_box.pack(fill="x", padx=12)
            ttk.Label(editor, text="근거 URL (선택)", padding=(12, 8, 12, 2)).pack(anchor="w")
            evidence_var = tk.StringVar(value=record.get("evidence_url", ""))
            ttk.Entry(editor, textvariable=evidence_var).pack(fill="x", padx=12)
            ttk.Label(editor, text="검토 메모 (URL이 없으면 필수)", padding=(12, 8, 12, 2)).pack(anchor="w")
            notes_box = tk.Text(editor, height=4, wrap="word")
            notes_box.pack(fill="both", expand=True, padx=12)
            notes_box.insert("1.0", record.get("notes", ""))
            buttons = ttk.Frame(editor, padding=12)
            buttons.pack(fill="x")

            def save_edit():
                chain_id = display_to_id.get(candidate_var.get())
                try:
                    save_manual_network_review({
                        "exchange": record["exchange"], "pair": record["pair"],
                        "chain_id": chain_id, "evidence_url": evidence_var.get(),
                        "notes": notes_box.get("1.0", "end").strip(),
                    }, MANUAL_NETWORK_REVIEWS_FILE, catalogue)
                except (OSError, ValueError) as exc:
                    messagebox.showerror("수정 실패", str(exc), parent=editor)
                    return
                editor.destroy()
                refresh()

            ttk.Button(buttons, text="수정 저장", command=save_edit).pack(side="left")
            ttk.Button(buttons, text="취소", command=editor.destroy).pack(side="right")

        def delete_selected():
            selected = listing.selection()
            if not selected:
                messagebox.showinfo("검토 기록 삭제", "먼저 삭제할 기록을 선택하세요.", parent=win)
                return
            index = int(selected[0])
            records = load_manual_network_reviews(MANUAL_NETWORK_REVIEWS_FILE)
            if index >= len(records):
                refresh()
                return
            record = records[index]
            if not messagebox.askyesno(
                "검토 기록 삭제",
                f"{record['exchange']} · {record['pair']} 기록을 삭제할까요?\\n감시 설정에는 영향이 없습니다.",
                parent=win
            ):
                return
            try:
                delete_manual_network_review(MANUAL_NETWORK_REVIEWS_FILE, record["exchange"], record["pair"])
            except OSError as exc:
                messagebox.showerror("삭제 실패", str(exc), parent=win)
                return
            refresh()

        actions = ttk.Frame(win, padding=(12, 0, 12, 12))
        actions.pack(fill="x")
        ttk.Button(actions, text="선택 기록 수정", command=edit_selected).pack(side="left")
        ttk.Button(actions, text="선택 기록 삭제", command=delete_selected).pack(side="left", padx=8)
        ttk.Button(actions, text="닫기", command=win.destroy).pack(side="right")
        refresh()

    def show_unmapped_bithumb(self):
        win=tk.Toplevel(self.root)
        win.title("빗썸 미연결 네트워크 목록")
        win.geometry("620x500")
        win.transient(self.root)
        ttk.Label(
            win,
            text="아래 항목은 빗썸 공개 API에서 확인됐지만 현재 프로그램의 네트워크 목록에 연결되지 않은 조합입니다. 블록 중단을 뜻하지 않으며, 감시 대상에도 포함되지 않습니다.",
            wraplength=580,
            padding=12,
        ).pack(anchor="w")
        frame=ttk.Frame(win,padding=(12,0,12,12)); frame.pack(fill="both",expand=True)
        scrollbar=ttk.Scrollbar(frame); scrollbar.pack(side="right",fill="y")
        listing=tk.Listbox(frame,yscrollcommand=scrollbar.set,font=("맑은 고딕",10))
        listing.pack(side="left",fill="both",expand=True)
        scrollbar.configure(command=listing.yview)
        if self.unmapped_bithumb:
            for item in self.unmapped_bithumb:
                listing.insert("end",item)
        else:
            listing.insert("end","미연결 항목이 없거나 아직 조회하지 않았습니다.")
        ttk.Button(win,text="닫기",command=win.destroy).pack(pady=(0,12))

    def show_unmapped_upbit(self):
        win=tk.Toplevel(self.root)
        win.title("업비트 미연결 네트워크 목록")
        win.geometry("620x500")
        win.transient(self.root)
        ttk.Label(
            win,
            text="업비트 공식 공개 입출금 현황 페이지에서 확인됐지만 현재 네트워크 목록에 연결되지 않은 상장 자산입니다. 블록 중단을 뜻하지 않으며, 네트워크를 임의 추측하지 않습니다.",
            wraplength=580,
            padding=12,
        ).pack(anchor="w")
        frame=ttk.Frame(win,padding=(12,0,12,12)); frame.pack(fill="both",expand=True)
        scrollbar=ttk.Scrollbar(frame); scrollbar.pack(side="right",fill="y")
        listing=tk.Listbox(frame,yscrollcommand=scrollbar.set,font=("맑은 고딕",10))
        listing.pack(side="left",fill="both",expand=True)
        scrollbar.configure(command=listing.yview)
        if self.unmapped_upbit:
            for item in self.unmapped_upbit:
                listing.insert("end",item)
        else:
            listing.insert("end","미연결 항목이 없거나 아직 조회하지 않았습니다.")
        ttk.Button(win,text="닫기",command=win.destroy).pack(pady=(0,12))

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
                messagebox.showerror("저장 실패",f"Windows 자격 증명 관리자에 저장하지 못했습니다.\n{exc}",parent=win); return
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
                messagebox.showerror("저장 실패",f"Windows 자격 증명 관리자에 저장하지 못했습니다.\n{exc}",parent=win); return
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
                messagebox.showerror("저장 실패",f"Windows 자격 증명 관리자에 저장하지 못했습니다.\n{exc}",parent=win); return
            win.destroy()
        buttons=ttk.Frame(win,padding=(16,0)); buttons.pack(fill="x")
        ttk.Button(buttons,text="저장",command=save).pack(side="right",padx=4)
        ttk.Button(buttons,text="닫기",command=win.destroy).pack(side="right",padx=4)


    def test_alert(self):
        """Play a local test alert so users can verify popup and sound without waiting for a stall."""
        test_chain = {"chain_id": "__chainpulse_alert_test__", "name": "ChainPulse 경보 테스트", "ticker": "TEST"}
        try:
            import winsound
            winsound.MessageBeep(winsound.MB_ICONHAND)
        except Exception:
            self.root.bell()
        self.show_halt_window(
            test_chain,
            "이 창과 경고음이 들리면 알림 기능이 작동합니다.\n실제 블록 생성 중단은 아닙니다.",
            title="경보 테스트",
            footer="테스트 알림입니다. 실제 네트워크 상태에는 영향을 주지 않습니다.",
        )

    def test_recovery_alert(self):
        """Play a local recovery test so users can verify the recovery sound and popup."""
        try:
            import winsound
            winsound.MessageBeep(winsound.MB_OK)
        except Exception:
            self.root.bell()
        messagebox.showinfo(
            "복구 알림 테스트",
            "이 창과 확인음이 들리면 복구 알림 기능이 작동합니다.\n실제 네트워크 상태에는 영향을 주지 않습니다.",
            parent=self.root,
        )

    def start(self):
        if ((self.monitor and self.monitor.is_alive()) or
                (self.notice_monitor and self.notice_monitor.is_alive())):
            return
        self.stop.clear(); self.monitor=Monitor(self.events,self.stop); self.monitor.start()
        self.notice_monitor=ExchangeNoticeMonitor(self.events,self.stop); self.notice_monitor.start()
        self.start_btn.configure(state="disabled"); self.stop_btn.configure(state="normal")
    def pause(self):
        self.stop.set(); self.start_btn.configure(state="normal"); self.stop_btn.configure(state="disabled")
    def show_halt_window(self,c,detail,title="블록 생성 중단 의심",footer="RPC 제공자 장애 가능성도 있습니다."):
        key=c["chain_id"]
        win=self.alert_windows.get(key)
        if win is not None and win.winfo_exists():
            win.title(title)
            labels = [
                child for child in win.winfo_children()
                if isinstance(child, ttk.Label)
            ]
            if labels:
                labels[0].configure(text=f"{c['name']} ({c['ticker']})")
            if len(labels) > 1:
                labels[1].configure(text=f"{detail}\n\n{footer}")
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
        ttk.Button(win,text="확인 (감시는 계속)",command=lambda: dismiss_halt_window(win)).pack(pady=10)
        win.protocol("WM_DELETE_WINDOW", lambda: dismiss_halt_window(win))
        self.alert_windows[key]=win

    def close_halt_window(self,key):
        win=self.alert_windows.pop(key,None)
        if win is None:
            return False
        try:
            if win.winfo_exists():
                win.destroy()
                return True
        except tk.TclError:
            pass
        return False
    def drain(self):
        try:
            while True:
                kind,c,detail=self.events.get_nowait()
                incident = None
                if kind == "notice_status":
                    logging.info("Exchange announcement monitor: %s", detail or "")
                    continue
                if kind == "notice":
                    try:
                        import winsound
                        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                    except Exception:
                        self.root.bell()
                    self.show_notice_window(detail)
                    continue
                if kind=="listing_change":
                    messagebox.showinfo("ChainPulse · 상장 목록 변경", detail, parent=self.root)
                    continue
                if kind=="unmapped_change":
                    messagebox.showwarning("ChainPulse · 새 미연결 네트워크 발견", detail, parent=self.root)
                    continue
                if kind=="scope":
                    scope = detail or {}
                    remove_ineligible_chain_rows(
                        self.tree, self.rows,
                        scope.get("monitored", []), scope.get("eligible", [])
                    )
                    continue
                if kind=="coverage":
                    coverage_text, unmapped_pairs = detail
                    self.coverage_base_text = coverage_text
                    self.unmapped_bithumb = unmapped_pairs
                    combined = self.coverage_base_text
                    if self.upbit_coverage_text:
                        combined += "  |  " + self.upbit_coverage_text
                    self.coverage_label.configure(text=combined)
                    continue
                if kind=="upbit_coverage":
                    self.upbit_coverage_text, self.unmapped_upbit = detail
                    combined = self.coverage_base_text
                    if self.upbit_coverage_text:
                        combined += "  |  " + self.upbit_coverage_text
                    self.coverage_label.configure(text=combined)
                    continue
                if c:
                    key=c["chain_id"]
                    self.chain_by_id[key] = c
                    if kind == "복구":
                        reset_halt_alert_cycle(self.displayed_halt_stages, self.active_halt_status, key)
                    active_status = update_active_halt_status(self.active_halt_status, key, kind, detail)
                    default_status=("거래소 지연/비활성" if kind=="halt" and key.startswith(("Upbit:","Bithumb:")) else {"ok":"블록 진행 확인","pending":"진행 확인 대기","activity_limited":"거래활동 확인 불가","halt":halt_status_label(detail),"error":"RPC 연결 확인 필요","warn":"재확인 필요","expected_frozen":"예정된 종료"}.get(kind,kind))
                    status = active_status or default_status
                    incident = official_incident_info(c)
                    if incident:
                        if kind == "복구":
                            self.official_incident_recovery_observed.add(key)
                        recovery_observed = key in self.official_incident_recovery_observed
                        status = official_incident_status_label(incident, recovery_observed)
                        rpc_detail = str(detail or "").strip()
                        detail = (
                            f"공식 발표: {incident['title']} · {incident['reason']}\n"
                            f"발표 시각: {incident['announced_at'] or '미기재'}\n"
                            f"공식 출처: {incident['source_url']}\n"
                            f"RPC 관측: {rpc_detail or '아직 진단 결과 없음'}"
                        )
                    full_status = status
                    display_status = compact_dashboard_status(full_status)
                    ticker_display = format_exchange_ticker_display(
                        c,
                        self.monitor.chains if self.monitor else [c],
                        upbit_ready=bool(self.monitor and self.monitor.upbit_mapping_ready),
                        bithumb_ready=bool(self.monitor and self.monitor.bithumb_mapping_ready),
                    ) or c["ticker"]
                    advisory = format_upbit_public_status_advisory(c.get("upbit_public_status"))
                    if advisory:
                        ticker_display += advisory
                    detail_display = compact_dashboard_detail(detail, max_chars=82)
                    provider_audit_label = compact_rpc_provider_audit(c)
                    if provider_audit_label:
                        detail_display = f"{detail_display} · {provider_audit_label}" if detail_display else provider_audit_label
                    values=(c["name"],ticker_display,display_status,detail_display)
                    tag = halt_row_tag(full_status) or (kind if kind in ("ok","expected_frozen") else "")
                    if key in self.rows:
                        self.tree.item(self.rows[key],values=values,tags=(tag,))
                    else:
                        self.rows[key]=self.tree.insert("","end",values=values,tags=(tag,))
                    ordered_rows = []
                    for row_key, row_id in self.rows.items():
                        row_values = self.tree.item(row_id, "values")
                        displayed_status = row_values[2] if len(row_values) > 2 else ""
                        row_status = (
                            displayed_status
                            if displayed_status.startswith("공식 ")
                            else self.active_halt_status.get(row_key, displayed_status)
                        )
                        row_name = row_values[0] if row_values else ""
                        ordered_rows.append((chain_row_sort_key(row_name, row_status), row_id))
                    for position, (_, row_id) in enumerate(sorted(ordered_rows, key=lambda item: item[0])):
                        self.tree.move(row_id, "", position)
                else: self.summary.configure(text=detail)
                if incident and c and key not in self.displayed_official_incidents:
                    self.displayed_official_incidents.add(key)
                    try:
                        import winsound
                        winsound.MessageBeep(winsound.MB_ICONHAND)
                    except Exception:
                        self.root.bell()
                    self.show_halt_window(
                        c,
                        f"{incident['title']}\n{incident['reason']}\n발표 시각: {incident['announced_at'] or '미기재'}\n공식 출처: {incident['source_url']}",
                        title="공식 메인넷 중단 발표",
                        footer="프로젝트 공식 발표에 따른 별도 상태입니다. RPC 제공자 합의 판정과는 구분됩니다. 새 블록이 관측되면 블록 재개 관측으로 표시하지만, 공식 해제 발표를 뜻하지는 않습니다.",
                    )
                if kind=="error" and c:
                    # Keep an existing halt popup visible while RPC evidence is unavailable.
                    pass
                elif kind=="halt" and c:
                    now=time.time()
                    stage1=detail.startswith("STAGE1|")
                    stage2=detail.startswith("STAGE2|")
                    if stage1 or stage2:
                        alert_stage = 1 if stage1 else 2
                        chain_key = c["chain_id"]
                        if claim_halt_alert_stage(self.displayed_halt_stages, chain_key, alert_stage):
                            detail=detail.split("|",1)[1]
                            title=halt_alert_window_title("STAGE1|" + detail if stage1 else "STAGE2|" + detail)
                            self.last_alert[chain_key]=now
                            try:
                                import winsound
                                winsound.MessageBeep(winsound.MB_ICONHAND)
                            except Exception:
                                self.root.bell()
                            self.show_halt_window(c,detail,title=title,footer="새 블록이 확인되면 경보 단계가 초기화됩니다. 같은 정체 구간에서는 각 단계별 알림을 한 번만 표시합니다.")
                    else:
                        exchange_alert=key.startswith(("Upbit:","Bithumb:"))
                        if exchange_alert:
                            self.show_halt_window(c,detail,title="거래소 보고 네트워크 지연/비활성",footer="거래소의 지갑/인덱서 관측치이며 체인 전체 장애 확정은 아닙니다.")
                elif kind=="복구" and c:
                    self.displayed_halt_stages.pop(c["chain_id"], None)
                    had_alert=self.close_halt_window(c["chain_id"])
                    if had_alert:
                        try:
                            import winsound
                            winsound.MessageBeep(winsound.MB_OK)
                        except Exception:
                            self.root.bell()
                        messagebox.showinfo("블록 생성 복구",f"{c['name']} ({c['ticker']})\n{detail}")
        except queue.Empty: pass
        self.root.after(300,self.drain)
    def show_notice_window(self, notice):
        win = tk.Toplevel(self.root)
        win.title(f"{notice.kind or '네트워크 업그레이드'} · {notice.exchange}")
        win.geometry("520x230")
        win.attributes("-topmost", True)
        ttk.Label(win, text=f"{notice.kind or '네트워크 업그레이드'}  |  {notice.exchange}", font=("맑은 고딕", 12, "bold")).pack(anchor="w", padx=16, pady=(16, 6))
        ttk.Label(win, text=notice.title, wraplength=480, justify="left").pack(anchor="w", padx=16, pady=8)
        buttons = ttk.Frame(win); buttons.pack(side="bottom", fill="x", padx=12, pady=12)
        ttk.Button(buttons, text="공지 원문 열기", command=lambda: webbrowser.open(notice.url)).pack(side="left")
        ttk.Button(buttons, text="확인", command=win.destroy).pack(side="right")
        win.protocol("WM_DELETE_WINDOW", win.destroy)

    def close(self):
        self.stop.set(); self.root.destroy()

if __name__=="__main__":
    logging.basicConfig(level=logging.INFO)
    root=tk.Tk(); App(root); root.mainloop()

# CI trigger: validate the Bittensor 92-network adapter and live RPC.

# CI trigger: rebuild ChainPulse with orange suspected-halt highlight.

# CI: verify transaction-activity gating for PayProtocol PCI.
