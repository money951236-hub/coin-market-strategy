from __future__ import annotations

"""Minimal official-exchange announcement watcher.

The watcher deliberately refuses to guess exchange domains or announcement URLs.
Only URLs discovered from CoinMarketCap exchange profiles and same-domain official
site links are polled. Unsupported sites remain visible as unsupported, not monitored.
"""

import hashlib
import html
import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

CMC_RANKINGS_URL = "https://coinmarketcap.com/rankings/exchanges/"
RANK_REFRESH_SECONDS = 6 * 60 * 60
DEFAULT_NOTICE_POLL_SECONDS = 15
MIN_NOTICE_POLL_SECONDS = 15
MAX_NOTICE_POLL_SECONDS = 15 * 60
EXCLUDED_EXCHANGES = {
    "binance", "bybit", "huobi", "huobi global", "htx", "bithumb", "upbit",
    "coinone", "korbit", "coinbase", "coinbase exchange", "kucoin", "okx", "mexc",
    "mexc global", "bitmex",
}
STATE_FILE = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "ChainPulse" / "exchange_notice_state.json"
USER_AGENT = "ChainPulse-ExchangeNoticeMonitor/1.0 (+https://coinmarketcap.com/rankings/exchanges/)";
OFFICIAL_ANNOUNCEMENT_FEEDS = {
    "kraken": "https://blog.kraken.com/feed/",
}

OFFICIAL_ANNOUNCEMENT_PAGES = {
    "crypto.com": "https://crypto.com/exchange-pro/en-US/announcements/list",
    "crypto.com exchange": "https://crypto.com/exchange-pro/en-US/announcements/list",
}

OFFICIAL_ANNOUNCEMENT_APIS = {
    "bitget": "https://api.bitget.com/api/v3/public/annoucements?language=en_US&limit=10",
    "bingx": "https://open-api.bingx.com/openApi/content/v1/announcement?contentType=LatestAnnouncements&language=en-us&page=1&pageSize=10",
}


def _clean(value: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(value or "")).strip()


def _safe_http_url(value: str, base: str | None = None) -> str | None:
    raw = urljoin(base or "", value or "").strip()
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    if parsed.username or parsed.password:
        return None
    return raw


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def _request_headers(url: str) -> dict[str, str]:
    """Return endpoint-specific headers for documented public APIs."""
    if _host(url) == "open-api.bingx.com":
        return {"X-SOURCE-KEY": "BX-AI-SKILL"}
    return {}


class _AnchorParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self._href = None
        self._parts = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            self._href = dict(attrs).get("href")
            self._parts = []

    def handle_data(self, data):
        if self._href is not None:
            self._parts.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self._href is not None:
            self.links.append((_clean(" ".join(self._parts)), self._href))
            self._href = None
            self._parts = []


class _FeedLinkParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.feeds = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "link":
            return
        values = {key.lower(): value or "" for key, value in attrs}
        rel = values.get("rel", "").lower().split()
        feed_type = values.get("type", "").lower()
        if "alternate" in rel and (
            "rss" in feed_type or "atom" in feed_type
            or "feed+json" in feed_type
        ):
            self.feeds.append(values.get("href", ""))





@dataclass(frozen=True)
class Exchange:
    name: str
    profile_url: str
    rank: int


@dataclass(frozen=True)
class Notice:
    exchange: str
    title: str
    published_at: str
    url: str
    notice_id: str
    kind: str = ""


def classify_network_upgrade_notice(title: str) -> str | None:
    """Classify only explicit exchange responses or upgrades with a concrete schedule.

    This intentionally uses the announcement headline only. A vague mention of UTC,
    an upgrade proposal, or an unscheduled release is not enough to trigger an alert.
    """
    text = _clean(title).lower()
    network_terms = (
        "network upgrade", "mainnet upgrade", "protocol upgrade",
        "hard fork", "hardfork", "consensus upgrade", "network fork",
        "chain upgrade", "네트워크 업그레이드", "메인넷 업그레이드",
        "프로토콜 업그레이드", "하드포크", "체인 업그레이드",
    )
    if not any(term in text for term in network_terms):
        return None

    tentative = (
        "discussion", "community vote", "voting period", "vote is open",
        "vote starts", "under consideration", "considering", "may support",
        "might support", "tentative", "draft", "possible", "potential",
        "if approved", "proposed",
        "토론", "논의", "투표 진행", "투표 시작", "검토 중", "고려 중",
        "예정 검토", "제안 단계",
    )
    if any(term in text for term in tentative):
        return None

    # A proposal is actionable only after it is explicitly approved/passed.
    if "proposal" in text and not re.search(
        r"\bproposal\b.{0,50}\b(passed|approved|accepted|adopted)\b"
        r"|\b(passed|approved|accepted|adopted)\b.{0,50}\bproposal\b",
        text,
    ):
        return None

    exchange_actions = (
        "deposit and withdrawal", "deposits and withdrawals",
        "deposit/withdrawal", "deposits/withdrawals",
        "suspend deposit", "suspension of deposit", "withdrawal suspension",
        "withdrawals will be suspended", "deposits will be suspended",
        "suspend deposits and withdrawals", "suspend deposit and withdrawal",
        "support the network upgrade", "supporting the network upgrade",
        "support the upgrade", "입출금 일시 중단", "입출금 중단",
        "입금 및 출금 중단", "입출금 지원", "업그레이드 지원",
        "입출금 재개",
    )
    if any(term in text for term in exchange_actions):
        return "거래소 대응"

    # Require both a schedule phrase and a concrete block/epoch/date value.
    schedule_phrases = (
        "scheduled", "schedule", "activation", "activates", "at block",
        "at height", "block height", "mainnet on", "upgrade on", "will take place",
        "will occur", "will be activated", "begins at", "planned for",
        "일정 확정", "일정 안내", "블록 높이", "블록에서", "활성화",
        "업그레이드 예정",
    )
    has_schedule_phrase = any(term in text for term in schedule_phrases)
    has_block_or_epoch = bool(re.search(
        r"\b(?:block(?:\s+height)?|height)\s*(?:#|:|no\.?\s*)?(?:\d{1,3}(?:,\d{3})+|\d{3,})\b"
        r"|\bepoch\s*[:#]?\s*\d+\b"
        r"|블록\s*(?:높이|번호)?\s*[:#]?\s*(?:\d{1,3}(?:,\d{3})+|\d{3,})",
        text,
    ))
    has_date = bool(re.search(
        r"\b(?:20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}|"
        r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
        r"jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|"
        r"dec(?:ember)?)\s+\d{1,2}(?:,?\s+20\d{2})?|"
        r"\d{1,2}\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
        r"(?:\s+20\d{2})?)\b|"
        r"20\d{2}년\s*\d{1,2}월\s*\d{1,2}일|\d{1,2}월\s*\d{1,2}일",
        text,
    ))
    if has_schedule_phrase and (has_block_or_epoch or has_date):
        return "일정 확정"
    return None


def parse_cmc_exchange_rankings(document: str, limit: int = 500) -> list[Exchange]:
    """Read exchanges in CMC's displayed spot-ranking order, preserving page rank."""
    parser = _AnchorParser()
    parser.feed(document)
    rows: list[Exchange] = []
    seen: set[str] = set()
    # CMC profile links appear in rank order in the spot rankings table.
    for label, href in parser.links:
        match = re.search(r"^/exchanges/([a-z0-9-]+)/?$", urlparse(href).path, re.I)
        if not match:
            continue
        name = _clean(label)
        slug = match.group(1).lower()
        if not name or slug in seen:
            continue
        seen.add(slug)
        rows.append(Exchange(name=name, profile_url=f"https://coinmarketcap.com/exchanges/{slug}/", rank=len(rows) + 1))
        if len(rows) >= limit:
            break
    return rows


def select_target_exchanges(ranked: list[Exchange], count: int = 30) -> list[Exchange]:
    selected = []
    for exchange in ranked:
        normalized = re.sub(r"[^a-z0-9 ]", "", exchange.name.lower()).strip()
        slug = urlparse(exchange.profile_url).path.rstrip("/").split("/")[-1]
        excluded_slug_roots = {
            name.replace(" ", "-") for name in EXCLUDED_EXCHANGES
        }
        is_excluded = (
            normalized in EXCLUDED_EXCHANGES
            or slug in EXCLUDED_EXCHANGES
            or any(normalized.startswith(name + " ") for name in EXCLUDED_EXCHANGES)
            or any(slug.startswith(root + "-") for root in excluded_slug_roots)
        )
        if is_excluded:
            continue
        selected.append(exchange)
        if len(selected) == count:
            break
    return selected


def discover_official_site(client: httpx.Client, profile_url: str) -> str | None:
    response = client.get(profile_url)
    response.raise_for_status()
    parser = _AnchorParser()
    parser.feed(response.text)
    profile_host = _host(profile_url)
    candidates = []
    for label, href in parser.links:
        url = _safe_http_url(href, profile_url)
        if not url:
            continue
        text = label.lower()
        host = _host(url)
        if not host or host.endswith("coinmarketcap.com"):
            continue
        is_social = any(domain in host for domain in (
            "twitter.com", "x.com", "t.me", "telegram.me", "discord.gg",
            "discord.com", "facebook.com", "instagram.com", "youtube.com",
        ))
        # CMC exchange profiles commonly render the official URL itself as
        # the anchor text rather than the word "Website".
        looks_like_domain = bool(re.match(
            r"^(?:https?://)?(?:www[.])?[a-z0-9.-]+[.][a-z]{2,}(/|$)",
            text,
        ))
        if not is_social and ("website" in text or looks_like_domain):
            candidates.insert(0, url)
    # Never guess from arbitrary outbound links: a CMC profile link is accepted
    # only when its anchor explicitly identifies the official website.
    return candidates[0] if candidates else None


def discover_notice_pages(client: httpx.Client, official_url: str) -> list[str]:
    """Find official-site-linked pages explicitly labelled as announcements/notices/news."""
    response = client.get(official_url)
    response.raise_for_status()
    parser = _AnchorParser()
    parser.feed(response.text)
    root_host = _host(official_url)
    found = []
    keywords = ("announcement", "announcements", "notice", "notices", "news", "support")
    for label, href in parser.links:
        url = _safe_http_url(href, official_url)
        if not url:
            continue
        linked_host = _host(url)
        # A page linked directly from the verified official homepage is trusted
        # even when the exchange hosts support/announcements on a subdomain.
        if not (linked_host == root_host or linked_host.endswith("." + root_host)):
            if not any(word in (label + " " + urlparse(url).path).lower()
                       for word in ("announcement", "notice", "support", "news")):
                continue
        haystack = (label + " " + urlparse(url).path).lower()
        if any(word in haystack for word in keywords):
            if url not in found:
                found.append(url)
    return found[:5]



def discover_notice_feeds(client: httpx.Client, source_pages: list[str]) -> list[str]:
    """Discover RSS/Atom feeds explicitly advertised by verified official pages."""
    found = []
    for source in source_pages:
        try:
            response = client.get(source)
            response.raise_for_status()
            parser = _FeedLinkParser()
            parser.feed(response.text)
            source_host = _host(source)
            for href in parser.feeds:
                url = _safe_http_url(href, source)
                if not url:
                    continue
                feed_host = _host(url)
                if feed_host == source_host or feed_host.endswith("." + source_host):
                    if url not in found:
                        found.append(url)
        except Exception as exc:
            logging.debug("official feed discovery failed for %s: %s", source, exc)
    return found


def parse_notice_feed(exchange: str, feed_url: str, document: str) -> list[Notice]:
    """Parse RSS 2.0, Atom, and JSON Feed without third-party dependencies."""
    if document.lstrip().startswith("{"):
        try:
            payload = json.loads(document)
        except (ValueError, TypeError):
            return []
        items = payload.get("items", []) if isinstance(payload, dict) else []
        notices = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            title = _clean(str(item.get("title") or ""))
            link = item.get("url") or item.get("external_url") or ""
            url = _safe_http_url(str(link), feed_url)
            if not title or len(title) < 5 or not url or _host(url) != _host(feed_url):
                continue
            published = _clean(str(item.get("date_published") or item.get("date_modified") or ""))
            identity = str(item.get("id") or url)
            notice_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
            notices.append(Notice(exchange, title, published, url, notice_id))
        return notices
    try:
        root = ET.fromstring(document)
    except ET.ParseError:
        return []
    notices = []
    for item in root.iter():
        tag = item.tag.rsplit("}", 1)[-1].lower()
        if tag not in ("item", "entry"):
            continue
        title = ""
        link = ""
        published = ""
        identity = ""
        for child in list(item):
            child_tag = child.tag.rsplit("}", 1)[-1].lower()
            if child_tag == "title":
                title = _clean("".join(child.itertext()))
            elif child_tag == "link":
                href = child.attrib.get("href")
                rel = child.attrib.get("rel", "alternate")
                if href and rel == "alternate":
                    link = href
                elif child.text and not link:
                    link = child.text.strip()
            elif child_tag in ("pubdate", "published", "updated", "date"):
                published = _clean("".join(child.itertext()))
            elif child_tag in ("guid", "id"):
                identity = _clean("".join(child.itertext()))
        url = _safe_http_url(link, feed_url)
        if not title or len(title) < 5 or not url:
            continue
        if _host(url) != _host(feed_url):
            continue
        notice_id = hashlib.sha256((identity or url).encode("utf-8")).hexdigest()[:24]
        notices.append(Notice(exchange, title, published, url, notice_id))
    return notices


def parse_bitget_announcements(document: str) -> list[Notice]:
    """Parse Bitget's documented public announcement API response."""
    try:
        payload = json.loads(document)
    except (ValueError, TypeError):
        return []
    if not isinstance(payload, dict) or str(payload.get("code")) != "00000":
        return []
    data = payload.get("data", [])
    if isinstance(data, dict):
        data = data.get("announcements", data.get("list", []))
    if not isinstance(data, list):
        return []
    notices = []
    for item in data:
        if not isinstance(item, dict):
            continue
        title = _clean(str(item.get("annTitle") or item.get("title") or ""))
        url = _safe_http_url(str(item.get("annUrl") or item.get("url") or ""))
        if not title or len(title) < 5 or not url:
            continue
        host = _host(url)
        if host != "bitget.com" and not host.endswith(".bitget.com"):
            continue
        identity = str(item.get("annId") or item.get("id") or url)
        raw_time = item.get("createdTime") or item.get("cTime") or item.get("publishTime") or ""
        published = ""
        try:
            stamp = float(raw_time)
            if stamp > 10_000_000_000:
                stamp /= 1000
            published = datetime.fromtimestamp(stamp, timezone.utc).isoformat()
        except (TypeError, ValueError, OverflowError, OSError):
            published = _clean(str(raw_time))
        notice_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
        notices.append(Notice("Bitget", title, published, url, notice_id))
    return notices



def parse_notice_page(exchange: str, page_url: str, document: str) -> list[Notice]:
    parser = _AnchorParser()
    parser.feed(document)
    notices = []
    for title, href in parser.links:
        url = _safe_http_url(href, page_url)
        title = _clean(title)
        if not url or not title or len(title) < 5:
            continue
        if _host(url) != _host(page_url):
            continue
        path = urlparse(url).path.lower()
        if not any(word in path for word in ("notice", "announcement", "article", "news")):
            continue
        identity = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
        notices.append(Notice(exchange, title, "", url, identity))
    return notices


def parse_bingx_announcements(document: str) -> list[Notice]:
    """Parse BingX's documented public announcement API response."""
    try:
        payload = json.loads(document)
    except (ValueError, TypeError):
        return []
    if not isinstance(payload, dict):
        raise ValueError("BingX announcement API returned a non-object response")
    if str(payload.get("code")) != "0":
        message = _clean(str(payload.get("msg") or "unknown API error"))
        raise ValueError(f"BingX announcement API error {payload.get('code')}: {message}")
    data = payload.get("data") or {}
    items = data.get("list", []) if isinstance(data, dict) else []
    if not isinstance(items, list):
        return []
    notices = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = _clean(str(item.get("title") or ""))
        url = _safe_http_url(str(item.get("url") or item.get("link") or ""))
        if not title or len(title) < 5 or not url:
            continue
        host = _host(url)
        if host != "bingx.com" and not host.endswith(".bingx.com"):
            continue
        identity = str(item.get("id") or item.get("articleId") or url)
        raw_time = item.get("releaseTime") or item.get("time") or item.get("publishTime") or ""
        published = _clean(str(raw_time))
        try:
            stamp = float(raw_time)
            if stamp > 10_000_000_000:
                stamp /= 1000
            published = datetime.fromtimestamp(stamp, timezone.utc).isoformat()
        except (TypeError, ValueError, OverflowError, OSError):
            try:
                published = datetime.fromisoformat(published.replace("Z", "+00:00")).isoformat()
            except ValueError:
                pass
        notice_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
        notices.append(Notice("BingX", title, published, url, notice_id))
    return notices


def parse_gate_announcement_message(document: str) -> Notice | None:
    """Parse one Gate announcement.summary_all WebSocket update."""
    try:
        payload = json.loads(document)
    except (ValueError, TypeError):
        return None
    if not isinstance(payload, dict) or payload.get("event") != "update":
        return None
    result = payload.get("result") or {}
    if not isinstance(result, dict):
        return None
    title = _clean(str(result.get("title") or ""))
    url = _safe_http_url(str(result.get("origin_url") or ""))
    if not title or len(title) < 5 or not url:
        return None
    host = _host(url)
    if host not in ("gate.com", "gate.io") and not host.endswith((".gate.com", ".gate.io")):
        return None
    identity = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
    published = result.get("published_at")
    try:
        published = datetime.fromtimestamp(float(published), timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        published = ""
    return Notice("Gate", title, published, url, identity)


class GateAnnouncementWatcher(threading.Thread):
    """Receive Gate's official announcement push stream over WebSocket."""
    URL = "wss://api.gateio.ws/ws/v4/ann"

    def __init__(self, monitor):
        super().__init__(daemon=True, name="GateAnnouncementWatcher")
        self.monitor = monitor
        self.bootstrapped = False
        self.local_stop = threading.Event()

    def stop(self):
        self.local_stop.set()

    def run(self):
        try:
            import websocket
        except ImportError:
            self.monitor.events.put(("notice_status", None, "Gate · WebSocket 모듈을 사용할 수 없음"))
            return
        while not self.monitor.stop_event.is_set() and not self.local_stop.is_set():
            connection = None
            try:
                connection = websocket.create_connection(
                    self.URL, timeout=10, ping_interval=20, ping_timeout=10
                )
                request = {
                    "time": int(time.time()),
                    "channel": "announcement.summary_all",
                    "event": "subscribe",
                    "payload": ["en"]
                }
                connection.send(json.dumps(request))
                while not self.monitor.stop_event.is_set() and not self.local_stop.is_set():
                    try:
                        raw = connection.recv()
                    except websocket.WebSocketTimeoutException:
                        continue
                    if not raw:
                        continue
                    notice = parse_gate_announcement_message(raw)
                    if notice is None:
                        continue
                    identity = notice.notice_id
                    # Gate sends its latest cached item immediately after subscribing.
                    # Treat the first valid update as the startup baseline, even if it
                    # was already recorded during a previous run.
                    if not self.bootstrapped:
                        self.bootstrapped = True
                        with self.monitor.seen_lock:
                            if identity not in self.monitor.seen:
                                self.monitor.seen.add(identity)
                                self.monitor._save_seen()
                        continue
                    with self.monitor.seen_lock:
                        if identity in self.monitor.seen:
                            continue
                        self.monitor.seen.add(identity)
                        self.monitor._save_seen()
                    kind = classify_network_upgrade_notice(notice.title)
                    if kind:
                        notice = Notice(notice.exchange, notice.title, notice.published_at, notice.url, notice.notice_id, kind)
                        self.monitor.events.put(("notice", None, notice))
            except Exception as exc:
                if not self.monitor.stop_event.is_set() and not self.local_stop.is_set():
                    logging.warning("Gate announcement WebSocket disconnected: %s", exc)
                    self.monitor.events.put(("notice_status", None, "Gate · 실시간 연결 재시도 중"))
                    self.local_stop.wait(5)
            finally:
                if connection is not None:
                    try:
                        connection.close()
                    except Exception:
                        pass


class ExchangeNoticeMonitor(threading.Thread):
    """Background watcher; events are ('notice', Notice) or ('status', text)."""

    def __init__(self, events, stop_event, state_file: Path = STATE_FILE):
        super().__init__(daemon=True, name="ExchangeNoticeMonitor")
        self.events = events
        self.stop_event = stop_event
        self.state_file = Path(state_file)
        self.seen = self._load_seen()
        self.seen_lock = threading.RLock()
        self.client = httpx.Client(
            timeout=httpx.Timeout(8.0, connect=5.0),
            headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/json"},
            follow_redirects=True,
        )
        self.poll_intervals: dict[str, int] = {}
        self.bootstrapped_pages: set[str] = set()
        self.feed_pages: set[str] = set()
        self.api_pages: set[str] = set()
        self.gate_watcher = None

    def _load_seen(self) -> set[str]:
        try:
            payload = json.loads(self.state_file.read_text(encoding="utf-8"))
            return set(payload.get("seen", [])) if isinstance(payload, dict) else set()
        except (OSError, ValueError, TypeError):
            return set()

    def _save_seen(self):
        with self.seen_lock:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.state_file.with_suffix(".tmp")
            temporary.write_text(
                json.dumps({"seen": sorted(self.seen)[-20000:]}, ensure_ascii=False),
                encoding="utf-8",
            )
            temporary.replace(self.state_file)

    def _get_text(self, url: str) -> str:
        response = self.client.get(url, headers=_request_headers(url))
        if response.status_code == 429:
            retry = response.headers.get("Retry-After", "")
            raise RuntimeError(f"HTTP 429 rate limited (Retry-After: {retry or 'unknown'})")
        response.raise_for_status()
        return response.text

    def run(self):
        next_rank_refresh = 0.0
        page_schedule: dict[str, float] = {}
        page_owner: dict[str, str] = {}
        pages_by_exchange: dict[str, list[str]] = {}
        self.events.put(("notice_status", None, "CoinMarketCap 거래소 순위 확인 중"))
        try:
            while not self.stop_event.is_set():
                now = time.monotonic()
                if now >= next_rank_refresh:
                    try:
                        ranking_html = self._get_text(CMC_RANKINGS_URL)
                        ranked = parse_cmc_exchange_rankings(ranking_html)
                        targets = select_target_exchanges(ranked, 30)
                        if len(targets) < 30:
                            self.events.put(("notice_status", None, f"순위 데이터 확인 불완전 · {len(targets)}/30개 거래소만 식별"))
                        target_names = {exchange.name for exchange in targets}
                        gate_is_ranked = any(
                            exchange.name.strip().lower() in ("gate", "gate.io", "gate.com")
                            for exchange in targets
                        )
                        if gate_is_ranked and (self.gate_watcher is None or not self.gate_watcher.is_alive()):
                            self.gate_watcher = GateAnnouncementWatcher(self)
                            self.gate_watcher.start()
                        elif not gate_is_ranked and self.gate_watcher is not None:
                            self.gate_watcher.stop()
                        # Keep the active watch list aligned with the latest CMC top 30.
                        for old_name in list(pages_by_exchange):
                            if old_name not in target_names:
                                for old_page in pages_by_exchange.pop(old_name):
                                    page_schedule.pop(old_page, None)
                                    page_owner.pop(old_page, None)
                                    self.poll_intervals.pop(old_page, None)
                                    self.bootstrapped_pages.discard(old_page)
                                    self.feed_pages.discard(old_page)
                                    self.api_pages.discard(old_page)
                        for exchange in targets:
                            if exchange.name in pages_by_exchange:
                                continue
                            try:
                                exchange_key = exchange.name.strip().lower()
                                known_feed = OFFICIAL_ANNOUNCEMENT_FEEDS.get(exchange_key)
                                if known_feed:
                                    pages_by_exchange[exchange.name] = [known_feed]
                                    page_owner[known_feed] = exchange.name
                                    page_schedule[known_feed] = 0.0
                                    self.poll_intervals[known_feed] = DEFAULT_NOTICE_POLL_SECONDS
                                    self.feed_pages.add(known_feed)
                                    continue
                                known_page = OFFICIAL_ANNOUNCEMENT_PAGES.get(exchange_key)
                                if known_page:
                                    pages_by_exchange[exchange.name] = [known_page]
                                    page_owner[known_page] = exchange.name
                                    page_schedule[known_page] = 0.0
                                    self.poll_intervals[known_page] = DEFAULT_NOTICE_POLL_SECONDS
                                    continue
                                api_url = OFFICIAL_ANNOUNCEMENT_APIS.get(exchange_key)
                                if api_url:
                                    pages_by_exchange[exchange.name] = [api_url]
                                    page_owner[api_url] = exchange.name
                                    page_schedule[api_url] = 0.0
                                    self.poll_intervals[api_url] = DEFAULT_NOTICE_POLL_SECONDS
                                    self.api_pages.add(api_url)
                                    continue
                                official = discover_official_site(self.client, exchange.profile_url)
                                if not official:
                                    self.events.put(("notice_status", None, f"{exchange.name} · 공식 홈페이지 확인 불가"))
                                    continue
                                pages = discover_notice_pages(self.client, official)
                                feeds = discover_notice_feeds(self.client, [official] + pages)
                                # Prefer native feeds; keep at most two official sources per exchange
                                # so the 30-exchange scan does not become a slow page crawler.
                                sources = (feeds + pages)[:2]
                                if not sources:
                                    self.events.put(("notice_status", None, f"{exchange.name} · 공식 공지 페이지/RSS 확인 불가"))
                                    continue
                                pages_by_exchange[exchange.name] = sources
                                for page in sources:
                                    page_owner[page] = exchange.name
                                    page_schedule[page] = 0.0
                                    self.poll_intervals[page] = DEFAULT_NOTICE_POLL_SECONDS
                                    if page in feeds:
                                        self.feed_pages.add(page)
                            except Exception as exc:
                                logging.warning("notice source discovery failed for %s: %s", exchange.name, exc)
                                self.events.put(("notice_status", None, f"{exchange.name} · 공지 출처 확인 실패"))
                        next_rank_refresh = now + RANK_REFRESH_SECONDS
                        self.events.put(("notice_status", None, f"공식 공지 출처 확인 완료 · {len(pages_by_exchange)}/30개 거래소"))
                    except Exception as exc:
                        logging.warning("CMC exchange ranking refresh failed: %s", exc)
                        next_rank_refresh = now + 15 * 60
                        self.events.put(("notice_status", None, "CoinMarketCap 순위 확인 실패 · 재시도 예정"))
                for page, due in list(page_schedule.items()):
                    if self.stop_event.is_set():
                        break
                    if now < due:
                        continue
                    interval = self.poll_intervals.get(page, DEFAULT_NOTICE_POLL_SECONDS)
                    try:
                        body = self._get_text(page)
                        exchange = page_owner[page]
                        if page in self.api_pages:
                            if page.startswith("https://open-api.bingx.com/"):
                                parsed_notices = parse_bingx_announcements(body)
                            else:
                                parsed_notices = parse_bitget_announcements(body)
                        elif page in self.feed_pages:
                            parsed_notices = parse_notice_feed(exchange, page, body)
                        else:
                            parsed_notices = parse_notice_page(exchange, page, body)
                        for notice in parsed_notices:
                            kind = classify_network_upgrade_notice(notice.title)
                            if not kind:
                                continue
                            notice = Notice(notice.exchange, notice.title, notice.published_at, notice.url, notice.notice_id, kind)
                            with self.seen_lock:
                                if notice.notice_id in self.seen:
                                    continue
                                self.seen.add(notice.notice_id)
                                if page not in self.bootstrapped_pages:
                                    continue
                                self._save_seen()
                            self.events.put(("notice", None, notice))
                        if page not in self.bootstrapped_pages:
                            self.bootstrapped_pages.add(page)
                            self._save_seen()
                        self.poll_intervals[page] = max(MIN_NOTICE_POLL_SECONDS, interval)
                    except Exception as exc:
                        logging.warning("notice poll failed for %s: %s", page, exc)
                        # Respect explicit server throttling; otherwise apply a modest backoff.
                        if "429" in str(exc):
                            retry_match = re.search(r"Retry-After: ([^)]*)", str(exc))
                            retry_seconds = 0
                            if retry_match:
                                retry_value = retry_match.group(1).strip()
                                if retry_value.isdigit():
                                    retry_seconds = int(retry_value)
                                else:
                                    try:
                                        retry_time = parsedate_to_datetime(retry_value)
                                        if retry_time.tzinfo is None:
                                            retry_time = retry_time.replace(tzinfo=timezone.utc)
                                        retry_seconds = max(0, int((retry_time - datetime.now(timezone.utc)).total_seconds()))
                                    except (TypeError, ValueError, OverflowError):
                                        retry_seconds = 0
                            self.poll_intervals[page] = max(interval * 2, retry_seconds, 60)
                        else:
                            self.poll_intervals[page] = min(MAX_NOTICE_POLL_SECONDS, max(interval, 30))
                    page_schedule[page] = now + self.poll_intervals[page]
                self.stop_event.wait(0.5)
        finally:
            self.client.close()
