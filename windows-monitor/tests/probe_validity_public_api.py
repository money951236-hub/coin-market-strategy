from __future__ import annotations

"""Read-only discovery of public DigiByte and Validity explorer APIs.

This probe is diagnostic only. A third-party explorer response is not treated as
an independent RPC quorum or proof of chain health.
"""
import json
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


def main() -> int:
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "purpose": "Read-only public explorer discovery; not used as chain-health evidence",
        "provider": "KissMyHash Explorer",
        "api_key_required": False,
        "chains": [],
        "limitation": (
            "Single third-party explorer source only. Do not map to an exchange network or issue "
            "halt alerts until endpoint behavior and repeated block progression are independently validated."
        ),
    }
    with httpx.Client(headers=HEADERS, timeout=TIMEOUT, follow_redirects=True) as client:
        for ticker, slug in CHAINS.items():
            report["chains"].append(probe_chain(client, ticker, slug))

    output = Path(__file__).resolve().parents[1] / "public_explorer_api_probe.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
