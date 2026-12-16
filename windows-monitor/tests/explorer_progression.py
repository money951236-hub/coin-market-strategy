"""Thirty-minute repeated public explorer height observations for DGB and VAL.

Diagnostic only: explorer agreement/progression is not a consensus-level halt verdict
and this script does not modify ChainPulse chain mappings.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "explorer_progression_report.json"
CHAINS = {"DGB": "dgb", "VAL": "val"}
KISSMYHASH = "https://api.kissmyhash.com/api/v1/explorer/compat/{slug}"
CHAINZ = "https://chainz.cryptoid.info/{ticker}/api.dws"
HEADERS = {"User-Agent": "ChainPulse-read-only-explorer-progression/1.0", "Accept": "text/plain"}
TIMEOUT = httpx.Timeout(8.0, connect=5.0)
SAMPLES = 31
INTERVAL = 60
CHAINZ_MIN_INTERVAL = 10.0


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_height(body: str) -> int:
    value = str(body).strip()
    if not value.isdecimal():
        raise ValueError(f"Expected non-negative integer, got {value[:100]!r}")
    return int(value)


def fetch_height(client: httpx.Client, url: str, params: dict | None = None) -> dict:
    item = {"url": url, "params": params or {}, "sampled_at_utc": now()}
    try:
        response = client.get(url, params=params)
        item.update({"status_code": response.status_code, "retry_after": response.headers.get("retry-after")})
        response.raise_for_status()
        item.update({"height": parse_height(response.text), "ok": True})
    except Exception as exc:
        item.update({"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:160]}"})
    return item


def summarize_progression(samples: list[dict]) -> dict:
    """Summarize repeated heights without treating explorer data as consensus proof."""
    summaries = {}
    for ticker in CHAINS:
        summaries[ticker] = {}
        for provider in ("kissmyhash", "chainz"):
            heights = [
                sample.get("sources", {}).get(ticker, {}).get(provider, {}).get("height")
                for sample in samples
                if sample.get("sources", {}).get(ticker, {}).get(provider, {}).get("ok")
            ]
            summaries[ticker][provider] = {
                "successful_samples": len(heights),
                "first_height": heights[0] if heights else None,
                "last_height": heights[-1] if heights else None,
                "height_delta": heights[-1] - heights[0] if len(heights) >= 2 else None,
                "height_increased": bool(len(heights) >= 2 and heights[-1] > heights[0]),
            }
        a = summaries[ticker]["kissmyhash"]["last_height"]
        b = summaries[ticker]["chainz"]["last_height"]
        summaries[ticker]["final_source_height_delta"] = (
            a - b if a is not None and b is not None else None
        )
        summaries[ticker]["both_explorers_confirm_progression"] = all(
            summaries[ticker][provider]["successful_samples"] >= 2
            and summaries[ticker][provider]["height_increased"]
            for provider in ("kissmyhash", "chainz")
        )
    return summaries


def main() -> int:
    report = {
        "started_at_utc": now(),
        "purpose": "30-minute read-only repeated explorer height sampling; not an automated halt verdict",
        "sample_interval_seconds": INTERVAL,
        "planned_samples": SAMPLES,
        "providers": ["KissMyHash Explorer", "Chainz CryptoID"],
        "chainz_rate_limit_seconds": CHAINZ_MIN_INTERVAL,
        "chains": {ticker: [] for ticker in CHAINS},
        "limitation": "Third-party explorers are not independent full-node RPC quorum. Do not auto-map or issue halt alerts from this report alone.",
    }
    last_chainz_request = 0.0
    with httpx.Client(headers=HEADERS, timeout=TIMEOUT, follow_redirects=True) as client:
        start = time.monotonic()
        for sample_no in range(SAMPLES):
            sample = {"sample_number": sample_no, "sampled_at_utc": now(), "sources": {}}
            # First provider: one height request per chain.
            for ticker, slug in CHAINS.items():
                sample["sources"].setdefault(ticker, {})["kissmyhash"] = fetch_height(
                    client, f"{KISSMYHASH.format(slug=slug)}", {"q": "getblockcount"}
                )
            # Chainz requires at least ten seconds between Query API requests, globally.
            for ticker in CHAINS:
                wait = CHAINZ_MIN_INTERVAL - (time.monotonic() - last_chainz_request)
                if last_chainz_request and wait > 0:
                    time.sleep(wait)
                result = fetch_height(client, CHAINZ.format(ticker=ticker.lower()), {"q": "getblockcount"})
                last_chainz_request = time.monotonic()
                sample["sources"][ticker]["chainz"] = result
            for ticker in CHAINS:
                report["chains"][ticker].append(sample)
            report["updated_at_utc"] = now()
            OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            parts = []
            for ticker in CHAINS:
                sources = sample["sources"][ticker]
                a = sources["kissmyhash"].get("height")
                b = sources["chainz"].get("height")
                parts.append(f"{ticker}: KHM={a if a is not None else 'ERR'} Chainz={b if b is not None else 'ERR'}")
            print(f"[{sample_no + 1}/{SAMPLES}] {sample['sampled_at_utc']} | " + " | ".join(parts), flush=True)
            if sample_no < SAMPLES - 1:
                remaining = INTERVAL - (time.monotonic() - start - sample_no * INTERVAL)
                if remaining > 0:
                    time.sleep(remaining)

    all_samples = report["chains"].get("DGB", [])
    summaries = summarize_progression(all_samples)
    report["summaries"] = summaries
    report["completed_at_utc"] = now()
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summaries, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
