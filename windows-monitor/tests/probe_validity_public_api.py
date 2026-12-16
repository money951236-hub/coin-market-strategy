from __future__ import annotations

"""Read-only discovery of public DigiByte and Validity explorer APIs.

This probe is diagnostic only. A third-party explorer response is not treated as
an independent RPC quorum or proof of chain health.
"""
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

BASE = "https://api.kissmyhash.com/api/v1/explorer/compat"
CHAINS = {"DGB": "dgb", "VAL": "val"}
HEADERS = {
    "Accept": "text/plain, application/json",
    "User-Agent": "ChainPulse-read-only-public-explorer-discovery/1.0",
}
TIMEOUT = httpx.Timeout(8.0, connect=5.0)
CHAINZ_ROOT = "https://chainz.cryptoid.info/{ticker}/api.dws"
DIGIEXPLORER_BLOCK = "https://digiexplorer.info/api/block"


def parse_compat_integer(body: str) -> int:
    """Parse a chainz-compatible integer response, rejecting HTML/errors."""
    value = str(body).strip()
    if not value or not value.isdecimal():
        raise ValueError(f"Expected a non-negative integer response, got {value[:120]!r}")
    return int(value)


def probe_chain(client: httpx.Client, ticker: str, chain_slug: str) -> dict:
    base = f"{BASE}/{chain_slug}"
    result = {"ticker": ticker, "chain_slug": chain_slug, "results": []}
    height = None
    response_item = {"method": "getblockcount", "params": {"q": "getblockcount"}}
    try:
        response = client.get(base, params=response_item["params"])
        response_item.update({
            "url": str(response.url),
            "status_code": response.status_code,
            "content_type": response.headers.get("content-type", ""),
            "retry_after": response.headers.get("retry-after"),
        })
        response.raise_for_status()
        height = parse_compat_integer(response.text)
        response_item.update({"height": height, "ok": True})
    except Exception as exc:
        response_item.update({"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:180]}"})
    result["results"].append(response_item)

    if height is not None:
        item = {"method": "getblocktime", "params": {"q": "getblocktime", "a": str(height)}}
        try:
            response = client.get(base, params=item["params"])
            item.update({
                "url": str(response.url),
                "status_code": response.status_code,
                "content_type": response.headers.get("content-type", ""),
            })
            response.raise_for_status()
            item.update({"unix_timestamp": parse_compat_integer(response.text), "ok": True})
        except Exception as exc:
            item.update({"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:180]}"})
        result["results"].append(item)
    result["usable_candidate"] = bool(result["results"] and result["results"][0].get("ok"))
    return result



def probe_chainz_and_digiexplorer(client: httpx.Client, ticker: str) -> dict:
    """Read Chainz height/time and, for DGB, cross-check the tip block at DigiExplorer."""
    base = CHAINZ_ROOT.format(ticker=ticker.lower())
    result = {
        "ticker": ticker,
        "provider": "Chainz CryptoID",
        "steps": [],
        "usable_candidate": False,
    }

    def chainz_query(params: dict) -> str:
        # Chainz asks clients to limit Query API calls to one every ten seconds.
        # Sleep before every request, including the first request for each ticker.
        time.sleep(10)
        response = client.get(base, params=params)
        response.raise_for_status()
        return response.text.strip()

    height = None
    try:
        height = parse_compat_integer(chainz_query({"q": "getblockcount"}))
        result["steps"].append({
            "method": "getblockcount",
            "height": height,
            "ok": True,
        })
        result["usable_candidate"] = True
    except Exception as exc:
        result["steps"].append({
            "method": "getblockcount",
            "ok": False,
            "error": f"{type(exc).__name__}: {str(exc)[:180]}",
        })
        return result

    try:
        block_time = parse_compat_integer(chainz_query({"q": "getblocktime", "height": str(height)}))
        result["steps"].append({
            "method": "getblocktime",
            "height": height,
            "unix_timestamp": block_time,
            "ok": True,
        })
    except Exception as exc:
        result["steps"].append({
            "method": "getblocktime",
            "height": height,
            "ok": False,
            "error": f"{type(exc).__name__}: {str(exc)[:180]}",
        })

    if ticker == "DGB":
        block_hash = None
        try:
            block_hash = chainz_query({"q": "getblockhash", "height": str(height)}).strip('"')
            if len(block_hash) != 64 or any(ch not in "0123456789abcdefABCDEF" for ch in block_hash):
                raise ValueError(f"Unexpected block hash response: {block_hash[:100]!r}")
            result["steps"].append({
                "method": "getblockhash",
                "height": height,
                "block_hash": block_hash,
                "ok": True,
            })
        except Exception as exc:
            result["steps"].append({
                "method": "getblockhash",
                "height": height,
                "ok": False,
                "error": f"{type(exc).__name__}: {str(exc)[:180]}",
            })
            return result

        try:
            response = client.get(f"{DIGIEXPLORER_BLOCK}/{block_hash}")
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or not payload:
                raise ValueError(f"Unexpected DigiExplorer block response: {str(payload)[:180]}")
            result["steps"].append({
                "source": "DigiExplorer.info",
                "method": "block_by_hash",
                "status_code": response.status_code,
                "requested_height": height,
                "requested_hash": block_hash,
                "response": payload,
                "ok": True,
            })
        except Exception as exc:
            result["steps"].append({
                "source": "DigiExplorer.info",
                "method": "block_by_hash",
                "requested_height": height,
                "requested_hash": block_hash,
                "ok": False,
                "error": f"{type(exc).__name__}: {str(exc)[:180]}",
            })
    return result


def main() -> int:
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "purpose": "Read-only public explorer discovery; not used as chain-health evidence",
        "providers": ["KissMyHash Explorer", "Chainz CryptoID", "DigiExplorer.info (DGB block cross-check only)"],
        "api_key_required": False,
        "chains": [],
        "chainz_cross_checks": [],
        "limitation": (
            "Explorer sources are discovery/cross-check candidates, not independent node quorum. "
            "Do not map to an exchange network or issue halt alerts until repeated block "
            "progression and independent source agreement are validated."
        ),
    }
    with httpx.Client(headers=HEADERS, timeout=TIMEOUT, follow_redirects=True) as client:
        for ticker, slug in CHAINS.items():
            report["chains"].append(probe_chain(client, ticker, slug))
        for ticker in ("DGB", "VAL"):
            report["chainz_cross_checks"].append(probe_chainz_and_digiexplorer(client, ticker))

    output = Path(__file__).resolve().parents[1] / "public_explorer_api_probe.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
