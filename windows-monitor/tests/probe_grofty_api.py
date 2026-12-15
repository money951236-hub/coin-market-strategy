from __future__ import annotations

"""Read-only Grofty Scan API discovery; never used as chain-health evidence."""
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx

BASE = "https://ccscan.grofty.cc"
CANDIDATES = [
    "/api/v1/updates?per_page=3",
    "/api/v1/status",
    "/api/v1/health",
]
HEADERS = {
    "Accept": "application/json",
    "User-Agent": "ChainPulse-read-only-api-discovery/1.1",
}
TIMEOUT = httpx.Timeout(8.0, connect=5.0)


def scalar_sample(value: dict, limit: int = 30) -> dict:
    """Keep only scalar fields; avoid dumping large or sensitive payloads."""
    sample = {}
    for key, item in list(value.items())[:limit]:
        if item is None or isinstance(item, (bool, int, float)):
            sample[key] = item
        elif isinstance(item, str):
            sample[key] = item[:180]
        elif isinstance(item, list):
            sample[key] = {"type": "list", "length": len(item)}
        elif isinstance(item, dict):
            sample[key] = {"type": "object", "keys": list(item.keys())[:20]}
    return sample


def describe_response(response: httpx.Response) -> dict:
    result = {
        "url": str(response.url),
        "status_code": response.status_code,
        "content_type": response.headers.get("content-type", ""),
        "retry_after": response.headers.get("retry-after"),
    }
    try:
        payload = response.json()
        result["json_type"] = type(payload).__name__
        if isinstance(payload, dict):
            result["top_level_keys"] = list(payload.keys())[:40]
            result["scalar_fields"] = scalar_sample(payload)
            for key, value in payload.items():
                if isinstance(value, list) and value and isinstance(value[0], dict):
                    result["first_list_key"] = key
                    result["first_item_keys"] = list(value[0].keys())[:40]
                    result["first_item_sample"] = scalar_sample(value[0])
                    if len(value) > 1 and isinstance(value[1], dict):
                        result["second_item_sample"] = scalar_sample(value[1])
                    break
                if isinstance(value, dict):
                    result["nested_" + key] = scalar_sample(value)
        elif isinstance(payload, list):
            result["list_length_sample"] = len(payload)
            if payload and isinstance(payload[0], dict):
                result["first_item_keys"] = list(payload[0].keys())[:40]
                result["first_item_sample"] = scalar_sample(payload[0])
    except Exception:
        result["body_preview"] = response.text[:240].replace("\n", " ")
    return result


def main() -> int:
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "purpose": "Read-only API schema/timestamp discovery only; never used as chain-health evidence",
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
