import json
import re
from datetime import datetime, timezone

import httpx

URL = "https://api.bithumb.com/public/network-info"
SENSITIVE_KEY = re.compile(r"(status|deposit|withdraw|wallet|maintenance|available|enabled|support|suspend|service)", re.I)


def safe_value(value, depth=0):
    if depth > 4:
        return "<max-depth>"
    if isinstance(value, dict):
        return {
            str(k): ("<omitted: operational/status field>" if SENSITIVE_KEY.search(str(k)) else safe_value(v, depth + 1))
            for k, v in list(value.items())[:80]
        }
    if isinstance(value, list):
        return [safe_value(v, depth + 1) for v in value[:8]]
    if isinstance(value, str):
        return value[:180]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(type(value).__name__)


def main():
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "endpoint": URL,
        "purpose": "network identifier discovery only; no deposit/withdrawal or chain-health use",
    }
    try:
        response = httpx.get(URL, headers={"accept": "application/json"}, timeout=20)
        report["http_status"] = response.status_code
        report["content_type"] = response.headers.get("content-type", "")
        response.raise_for_status()
        payload = response.json()
        report["json_type"] = type(payload).__name__
        data = payload.get("data") if isinstance(payload, dict) else payload
        identifiers = []
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    net_type = item.get("net_type")
                    net_name = item.get("net_name")
                    if isinstance(net_type, str) and isinstance(net_name, str):
                        identifiers.append({"net_type": net_type[:80], "net_name": net_name[:180]})
        report["network_identifiers_only"] = identifiers
        report["network_identifier_count"] = len(identifiers)
        report["usable_for_mapping"] = bool(identifiers)
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
        report["usable_for_mapping"] = False
    with open("windows-monitor/bithumb_network_info_probe.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
