from __future__ import annotations

"""Exploratory, read-only probe for the public Grofty Scan API.

This does not feed ChainPulse alerts. It only discovers whether documented
/api/v1 routes expose a machine-readable latest-update record.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx

BASE = "https://ccscan.grofty.cc"
CANDIDATES = [
    "/api/v1",
    "/api/v1/updates?limit=1",
    "/api/v1/updates?per_page=1",
    "/api/v1/updates?page=1&page_size=1",
    "/api/v1/status",
    "/api/v1/health",
    "/openapi.json",
    "/api/v1/openapi.json",
]
HEADERS = {
    "Accept": "application/json",
    "User-Agent": "ChainPulse-read-only-api-discovery/1.0",
}
TIMEOUT = httpx.Timeout(8.0, connect=5.0)


def describe_response(response: httpx.Response) -> dict:
    content_type = response.headers.get("content-type", "")
    result = {
        "url": str(response.url),
        "status_code": response.status_code,
        "content_type": content_type,
        "retry_after": response.headers.get("retry-after"),
    }
    try:
        payload = response.json()
        result["json_type"] = type(payload).__name__
        if isinstance(payload, dict):
            result["top_level_keys"] = list(payload.keys())[:40]
            for key, value in payload.items():
                if isinstance(value, list) and value and isinstance(value[0], dict):
                    result["first_list_key"] = key
                    result["first_item_keys"] = list(value[0].keys())[:40]
                    break
                if isinstance(value, dict):
                    result["nested_keys"] = list(value.keys())[:40]
        elif isinstance(payload, list):
            result["list_length_sample"] = len(payload)
            if payload and isinstance(payload[0], dict):
                result["first_item_keys"] = list(payload[0].keys())[:40]
    except Exception:
        result["body_preview"] = response.text[:240].replace("\\n", " ")
    return result


def main() -> int:
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "purpose": "API discovery only; never used as chain-health evidence",
        "results": [],
    }
    with httpx.Client(headers=HEADERS, timeout=TIMEOUT, follow_redirects=True) as client:
        for path in CANDIDATES:
            item = {"path": path}
            try:
                response = client.get(BASE + path)
                item.update(describe_response(response))
            except Exception as exc:
                item["error"] = f"{type(exc).__name__}: {str(exc)[:180]}"
            report["results"].append(item)

    output = Path(__file__).resolve().parents[1] / "grofty_api_probe.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
