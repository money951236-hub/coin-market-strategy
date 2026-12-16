from __future__ import annotations

"""Probe Upbit's public wallet-status page without credentials or account access.

This diagnostic only checks whether the public page exposes usable network/block
status data. It does not call private APIs, inspect account data, or infer mappings.
"""
import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

import httpx

URL = "https://www.upbit.com/service_center/wallet_status"
HEADERS = {
    "Accept": "text/html,application/xhtml+xml",
    "User-Agent": "Mozilla/5.0 (compatible; ChainPulse-read-only-monitor/1.0)",
}
TIMEOUT = httpx.Timeout(20.0, connect=8.0)


class PageInspector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []
        self.current_script = None
        self.text_parts = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script":
            self.current_script = {
                "src": attrs.get("src", ""),
                "type": attrs.get("type", ""),
                "text": "",
            }
            self.scripts.append(self.current_script)
        elif tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])

    def handle_endtag(self, tag):
        if tag == "script":
            self.current_script = None

    def handle_data(self, data):
        if self.current_script is not None:
            self.current_script["text"] += data
        else:
            stripped = data.strip()
            if stripped:
                self.text_parts.append(stripped)


def main() -> int:
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "url": URL,
        "purpose": "public page discovery only; no API key, account data, or private API",
        "usable_public_data_found": False,
    }
    try:
        with httpx.Client(headers=HEADERS, timeout=TIMEOUT, follow_redirects=True) as client:
            response = client.get(URL)
        report["http_status"] = response.status_code
        report["final_url"] = str(response.url)
        report["content_type"] = response.headers.get("content-type", "")
        report["body_bytes"] = len(response.content)
        response.raise_for_status()
        html = response.text
        parser = PageInspector()
        parser.feed(html)
        page_text = " ".join(parser.text_parts)
        report["title"] = (re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S).group(1).strip()
                           if re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S) else "")
        report["visible_text_chars"] = len(page_text)
        report["visible_text_preview"] = page_text[:1800]
        report["ticker_markers"] = {
            ticker: bool(re.search(rf"(?<![A-Z0-9]){ticker}(?![A-Z0-9])", page_text, re.I))
            for ticker in ("BTC", "ETH", "XRP", "USDT", "1INCH", "AIOZ")
        }
        report["has_block_status_terms"] = any(term in page_text for term in ("블록 상태", "블록높이", "정상", "비활성"))
        report["script_sources"] = [item["src"] for item in parser.scripts if item["src"]][:40]
        # The page is a client-rendered shell. Inspect its first-party bundle for
        # read-only wallet/block-status data endpoints; never call private endpoints.
        bundle_results = []
        for script_url in report["script_sources"][:8]:
            try:
                bundle_response = httpx.get(
                    script_url, headers={"User-Agent": HEADERS["User-Agent"]},
                    timeout=TIMEOUT, follow_redirects=True,
                )
                bundle_response.raise_for_status()
                bundle = bundle_response.text
                # Capture wallet-status data-flow references, including API/query helpers.
                paths = sorted(set(re.findall(
                    r"""["']((?:https?://[^"'\s]+)?/[^"'\s]{1,220})["']""",
                    bundle, re.I,
                )))
                paths = [path for path in paths if re.search(
                    r"api|wallet|block|network|asset|currency|status|deposit|withdraw|service|graphql|query",
                    path, re.I,
                )][:300]
                api_paths = sorted(set(re.findall(
                    r"""["']((?:/api/|/v[0-9]/)[^"'\s]{1,220})["']""",
                    bundle, re.I,
                )))[:300]
                api_urls = sorted(set(re.findall(
                    r"""https?://[^"'\s<>]+""",
                    bundle, re.I,
                )))[:100]
                source_snippets = []
                markers = ("wallet_status", "walletStatus", "block_state", "blockState",
                           "block_height", "blockHeight", "blockElapsedMinutes",
                           "network_name", "networkName", "walletState")
                for marker in markers:
                    start_pos = 0
                    count = 0
                    while count < 8:
                        pos = bundle.find(marker, start_pos)
                        if pos < 0:
                            break
                        context = bundle[max(0, pos - 500):min(len(bundle), pos + 900)]
                        source_snippets.append({
                            "marker": marker,
                            "offset": pos,
                            "context": context,
                            "near_api_or_query": bool(re.search(
                                r"api|axios|fetch|query|request|endpoint|service|graphql",
                                context, re.I,
                            )),
                        })
                        start_pos = pos + len(marker)
                        count += 1
                bundle_results.append({
                    "url": script_url[:400],
                    "http_status": bundle_response.status_code,
                    "bytes": len(bundle_response.content),
                    "candidate_status_paths": paths[:100],
                    "candidate_api_paths": api_paths,
                    "candidate_api_hosts_or_urls": api_urls,
                    "source_snippets": source_snippets[:80],
                    "contains_wallet_status_text": "wallet_status" in bundle,
                    "contains_block_height_text": "block_height" in bundle,
                    "contains_network_name_text": "network_name" in bundle,
                })
            except Exception as exc:
                bundle_results.append({
                    "url": script_url[:400],
                    "error": f"{type(exc).__name__}: {str(exc)[:180]}",
                })
        # Capture the public wallet-status page's component/data-flow region.
        # This is static first-party JavaScript inspection only; do not call endpoints
        # discovered here until their public/no-auth contract is independently verified.
        wallet_contexts = []
        for bundle_item in bundle_results:
            script_url = bundle_item.get("url", "")
            if not script_url or "upbit-web-dist" not in script_url:
                continue
            try:
                bundle_response = httpx.get(
                    script_url, headers={"User-Agent": HEADERS["User-Agent"]},
                    timeout=TIMEOUT, follow_redirects=True,
                )
                bundle_response.raise_for_status()
                bundle = bundle_response.text
                markers = ("walletStatus", "blockState", "blockHeight", "blockElapsedMinutes", "networkName")
                seen = set()
                for marker in markers:
                    start = 0
                    while len(wallet_contexts) < 20:
                        pos = bundle.find(marker, start)
                        if pos < 0:
                            break
                        # Include a broad surrounding region so the calling hook/query
                        # can be identified, not just the display component.
                        left = max(0, pos - 3500)
                        right = min(len(bundle), pos + 8500)
                        key = (left, right)
                        if key not in seen:
                            context = bundle[left:right]
                            wallet_contexts.append({
                                "marker": marker,
                                "offset": pos,
                                "context": context,
                                "candidate_paths": sorted(set(re.findall(
                                    r"""["']((?:https?://[^"'\\s]+)?/[^"'\\s]{1,240})["']""",
                                    context, re.I,
                                )))[:100],
                            })
                            seen.add(key)
                        start = pos + len(marker)
                        if len(wallet_contexts) >= 20:
                            break
            except Exception as exc:
                report["wallet_context_inspection_error"] = f"{type(exc).__name__}: {str(exc)[:180]}"
        report["wallet_status_data_flow_contexts"] = wallet_contexts
        report["first_party_bundle_inspection"] = bundle_results
        report["inline_data_markers"] = {
            marker: marker in html
            for marker in ("__NEXT_DATA__", "__INITIAL_STATE__", "wallet_status", "block_height", "network_name")
        }
        interesting = []
        for item in parser.scripts:
            source = item["src"]
            body = item["text"]
            if source and any(term in source.lower() for term in ("wallet", "status", "service", "main", "index")):
                interesting.append({"src": source[:300], "type": item["type"][:80]})
            if body and any(term in body.lower() for term in ("wallet_status", "block_height", "network_name")):
                interesting.append({
                    "inline_script": True,
                    "chars": len(body),
                    "markers": [term for term in ("wallet_status", "block_height", "network_name") if term in body],
                    "preview": body[:500],
                })
        report["interesting_scripts"] = interesting[:30]
        report["candidate_api_urls"] = sorted(set(
            re.findall(r"""https?[^"'\\s<>]+(?:wallet|status|asset|currency)[^"'\\s<>]*""", html, re.I)
        ))[:40]
        report["usable_public_data_found"] = bool(
            report["has_block_status_terms"] and any(report["ticker_markers"].values())
        )
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
    output = Path(__file__).resolve().parents[1] / "upbit_public_page_probe.json"
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
