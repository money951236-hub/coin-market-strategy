from __future__ import annotations

"""Read-only discovery of a possible public Validity block-height source.

This probe is diagnostic only. A third-party explorer response is not treated as
an independent RPC quorum or proof of chain health.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx

BASE = "https://api.kissmyhash.com/api/v1/explorer/compat/val-validity"
HEADERS = {
    "Accept": "text/plain, application/json",
    "User-Agent": "ChainPulse-read-only-validity-discovery/1.0",
}
TIMEOUT = httpx.Timeout(8.0, connect=5.0)


def parse_compat_integer(body: str) -> int:
    """Parse a chainz-compatible integer response, rejecting HTML/errors."""
    value = str(body).strip()
    if not value or not value.isdecimal():
        raise ValueError(f"Expected a non-negative integer response, got {value[:120]!r}")
    return int(value)


def main() -> int:
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "purpose": "Read-only public explorer endpoint discovery; not used as chain-health evidence",
        "provider": "KissMyHash Explorer",
        "api_key_required": False,
        "chain_slug": "val-validity",
        "results": [],
    }
    with httpx.Client(headers=HEADERS, timeout=TIMEOUT, follow_redirects=True) as client:
        height = None
        for name, params in (
            ("getblockcount", {"q": "getblockcount"}),
        ):
            item = {"method": name, "params": params}
            try:
                response = client.get(BASE, params=params)
                item["url"] = str(response.url)
                item["status_code"] = response.status_code
                item["content_type"] = response.headers.get("content-type", "")
                item["retry_after"] = response.headers.get("retry-after")
                response.raise_for_status()
                height = parse_compat_integer(response.text)
                item["height"] = height
                item["ok"] = True
            except Exception as exc:
                item["ok"] = False
                item["error"] = f"{type(exc).__name__}: {str(exc)[:180]}"
            report["results"].append(item)

        if height is not None:
            params = {"q": "getblocktime", "a": str(height)}
            item = {"method": "getblocktime", "params": params}
            try:
                response = client.get(BASE, params=params)
                item["url"] = str(response.url)
                item["status_code"] = response.status_code
                item["content_type"] = response.headers.get("content-type", "")
                response.raise_for_status()
                item["unix_timestamp"] = parse_compat_integer(response.text)
                item["ok"] = True
            except Exception as exc:
                item["ok"] = False
                item["error"] = f"{type(exc).__name__}: {str(exc)[:180]}"
            report["results"].append(item)

    report["usable_candidate"] = bool(report["results"] and report["results"][0].get("ok"))
    report["limitation"] = (
        "Single third-party explorer source only. Do not map to Validity or issue halt alerts "
        "until endpoint behavior and repeated block progression are independently validated."
    )
    output = Path(__file__).resolve().parents[1] / "validity_public_api_probe.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
