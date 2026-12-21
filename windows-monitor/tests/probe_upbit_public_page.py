from __future__ import annotations

"""Probe Upbit's public wallet-status page without credentials or account access.

This diagnostic only checks whether the public page exposes usable network/block
status data. It does not call private APIs, inspect account data, or infer mappings.
"""
import json
import re
import os
import shutil
import subprocess
import tempfile
import sys
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app
from upbit_public_status import parse_wallet_status_dom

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



class WalletTableParser(HTMLParser):
    """Extract visible table cells from the rendered public wallet-status page."""
    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None:
            value = " ".join(" ".join(self.cell).split())
            self.row.append(value)
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if self.row:
                self.rows.append(self.row)
            self.row = None
            self.cell = None


def find_edge_executable():
    candidates = [
        shutil.which("msedge"),
        os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("PROGRAMFILES", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
    ]
    return next((path for path in candidates if path and os.path.isfile(path)), None)


def parse_wallet_rows(html):
    """Use the same tested parser as the Windows app; keep probe counts consistent."""
    return parse_wallet_status_dom(html)


def render_public_page_with_edge(url):
    edge = find_edge_executable()
    if not edge:
        return {"edge_browser_found": False, "error": "Microsoft Edge executable not found"}
    with tempfile.TemporaryDirectory(prefix="chainpulse-upbit-edge-") as profile:
        command = [
            edge, "--headless=new", "--disable-gpu", "--disable-extensions",
            "--no-first-run", "--no-default-browser-check", "--disable-background-networking",
            f"--user-data-dir={profile}", "--virtual-time-budget=15000", "--dump-dom", url,
        ]
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=50,
                encoding="utf-8", errors="replace",
            )
            dom = result.stdout or ""
            rows = parse_wallet_rows(dom)
            raw_tickers = {
                str(row.get("currency") or "").strip().upper()
                for row in rows if str(row.get("currency") or "").strip()
            }
            raw_pairs = {
                (str(row.get("currency") or "").strip().upper(),
                 str(row.get("network_name") or "").strip())
                for row in rows
                if str(row.get("currency") or "").strip()
                and str(row.get("network_name") or "").strip()
            }
            return {
                "edge_browser_found": True,
                "return_code": result.returncode,
                "dom_bytes": len(dom.encode("utf-8", errors="replace")),
                "stderr_preview": (result.stderr or "")[-1200:],
                "rendered_row_count": len(rows),
                "raw_unique_ticker_count": len(raw_tickers),
                "raw_unique_asset_network_pair_count": len(raw_pairs),
                "rendered_rows": rows[:500],
                "usable_public_data_found": len(rows) >= 100,
            }
        except Exception as exc:
            return {
                "edge_browser_found": True,
                "error": f"{type(exc).__name__}: {str(exc)[:240]}",
            }



def summarize_upbit_advisories(chains):
    """Return compact exchange-page advisory rows without treating them as RPC halt proof."""
    advisories = []
    for chain in chains:
        status = chain.get("upbit_public_status")
        if not isinstance(status, dict) or status.get("status") in {"normal", "unknown"}:
            continue
        advisories.append({
            "chain_id": chain.get("chain_id"),
            "name": chain.get("name"),
            "status": status.get("status"),
            "network_names": status.get("network_names", []),
            "currencies": status.get("currencies", []),
            "inactive_currencies": status.get("inactive_currencies", []),
            "delayed_currencies": status.get("delayed_currencies", []),
            "heights": status.get("heights", []),
            "elapsed_minutes_max": status.get("elapsed_minutes_max"),
            "wallet_states": status.get("wallet_states", []),
            "source": status.get("source", "Upbit official public wallet-status page"),
            "meaning": "Exchange-page advisory only; not independent proof of blockchain halt.",
        })
    return sorted(advisories, key=lambda item: (str(item.get("name") or "").casefold(), str(item.get("chain_id") or "")))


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
        # The official page is client-rendered; try the Windows Edge already present
        # on GitHub-hosted Windows runners. This uses only the public webpage.
        report["headless_edge_public_page_probe"] = render_public_page_with_edge(URL)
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
                                    r"""["']((?:https?://[^"'\s]+)?/[^"'\s]{1,240})["']""",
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
            re.findall(r"""https?[^"'\s<>]+(?:wallet|status|asset|currency)[^"'\s<>]*""", html, re.I)
        ))[:40]
        edge_probe = report.get("headless_edge_public_page_probe", {})
        report["usable_public_data_found"] = bool(
            edge_probe.get("usable_public_data_found")
            or (report["has_block_status_terms"] and any(report["ticker_markers"].values()))
        )
        # End-to-end check the exact same mapping function used by the desktop app.
        # Upbit's public page exposes display network names, not net_type identifiers.
        # The app therefore uses only its curated exact-name alias table and leaves
        # unsupported or ambiguous labels unresolved.
        report["runtime_network_mapping"] = None
        if edge_probe.get("usable_public_data_found"):
            try:
                with httpx.Client(headers=HEADERS, timeout=TIMEOUT, follow_redirects=True) as client:
                    markets_response = client.get(
                        "https://api.upbit.com/v1/market/all",
                        headers={"Accept": "application/json"},
                    )
                    markets_response.raise_for_status()
                    markets = markets_response.json()
                market_tickers = {
                    str(item.get("market", "")).split("-", 1)[-1].upper()
                    for item in markets if isinstance(item, dict) and item.get("market")
                }
                page_rows = edge_probe.get("rendered_rows", [])
                page_tickers = {
                    str(row.get("currency") or "").strip().upper()
                    for row in page_rows if str(row.get("currency") or "").strip()
                }
                page_pairs = {
                    (str(row.get("currency") or "").strip().upper(),
                     str(row.get("network_name") or "").strip())
                    for row in page_rows
                    if str(row.get("currency") or "").strip()
                    and str(row.get("network_name") or "").strip()
                }
                matching_pairs = {
                    pair for pair in page_pairs if pair[0] in market_tickers
                }
                report["upbit_market_intersection"] = {
                    "current_market_unique_ticker_count": len(market_tickers),
                    "raw_page_unique_ticker_count": len(page_tickers),
                    "raw_page_unique_asset_network_pair_count": len(page_pairs),
                    "raw_page_tickers_not_in_current_market_count": len(page_tickers - market_tickers),
                    "raw_page_pairs_matching_current_market_count": len(matching_pairs),
                    "raw_page_pairs_outside_current_market_count": len(page_pairs) - len(matching_pairs),
                    "meaning": (
                        "Raw page rows may include assets outside the current market list. "
                        "Only exact ticker intersections are passed to the desktop app's mapping function."
                    ),
                }
                chains = json.loads((ROOT / "chains.json").read_text(encoding="utf-8"))["chains"]
                report["runtime_network_mapping"] = app.apply_upbit_public_wallet_status(
                    page_rows, market_tickers, chains
                )
                report["runtime_network_advisories"] = summarize_upbit_advisories(chains)
            except Exception as exc:
                report["runtime_network_mapping_error"] = (
                    f"{type(exc).__name__}: {str(exc)[:240]}"
                )
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {str(exc)[:300]}"
    output = Path(__file__).resolve().parents[1] / "upbit_public_page_probe.json"
    output.write_text(
        json.dumps(
            report,
            ensure_ascii=False,
            indent=2,
            default=lambda value: sorted(value, key=repr) if isinstance(value, set) else str(value),
        ),
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=True, indent=2, default=lambda value: sorted(value, key=repr) if isinstance(value, set) else str(value)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
