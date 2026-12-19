from __future__ import annotations

"""Read Upbit's public wallet-status webpage without API credentials.

The official webpage is client-rendered and refreshes block status periodically.
This helper uses the Windows Microsoft Edge installation in headless mode.
It does not sign in, use API keys, or call private exchange endpoints.
"""

import os
import re
import shutil
import subprocess
import tempfile
from html.parser import HTMLParser


UPBIT_WALLET_STATUS_URL = "https://www.upbit.com/service_center/wallet_status"


class _WalletTableParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self._row = None
        self._cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cell is not None:
            self._row.append(" ".join(" ".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None
            self._cell = None


def parse_elapsed_minutes(value: str) -> int | None:
    """Convert explicit elapsed-time units to minutes; never guess a bare number."""
    text = (value or "").strip().lower().replace(",", "").replace(" ", "")
    if not text or text in {"-", "—", "없음", "방금", "방금전", "justnow"}:
        return 0 if text in {"방금", "방금전", "justnow"} else None

    units = [
        (r"(\d+)일|(?:\d+)days?", 1440),
        (r"(\d+)시간|(?:\d+)hours?", 60),
        (r"(\d+)분|(?:\d+)minutes?|(?:\d+)mins?", 1),
        (r"(\d+)초|(?:\d+)seconds?|(?:\d+)secs?", 1 / 60),
        (r"(\d+)주|(?:\d+)weeks?", 10080),
    ]
    total = 0.0
    found = False
    for pattern, multiplier in units:
        for match in re.finditer(pattern, text):
            number = re.search(r"\d+", match.group(0))
            if number:
                total += int(number.group(0)) * multiplier
                found = True
    return max(0, int(total)) if found else None


def parse_wallet_status_dom(html: str) -> list[dict]:
    """Parse official visible wallet-status table rows; never infer a chain from a ticker."""
    parser = _WalletTableParser()
    parser.feed(html)
    state_map = {
        "정상": "normal",
        "지연": "delayed",
        "비활성": "inactive",
        "대기중": "waiting",
        "normal": "normal",
        "delayed": "delayed",
        "inactive": "inactive",
        "waiting": "waiting",
    }
    wallet_map = {
        "입출금": "working",
        "입금가능": "deposit_only",
        "출금가능": "withdraw_only",
        "일시중단": "paused",
        "준비중": "unsupported",
    }
    rows = []
    for cells in parser.rows:
        if len(cells) < 6:
            continue
        currency_text = cells[1].strip()
        match = re.search(r"([A-Z0-9_]{1,20})\s*$", currency_text.upper())
        currency = match.group(1) if match else ""
        network_name = cells[2].strip()
        if not currency or not network_name or currency in {"COIN", "CURRENCY"}:
            continue
        state_text = cells[3].strip()
        # Accept only an unsigned integer, optionally comma-grouped. Stripping
        # every non-digit would turn malformed values such as "1.2" or "-1"
        # into plausible but incorrect heights.
        height_text = cells[4].strip()
        # Accept either plain digits or correctly comma-grouped thousands.
        # Do not remove arbitrary separators: "1 2" and "1,23" are malformed.
        valid_height = bool(re.fullmatch(r"(?:\\d+|[1-9]\\d{0,2}(?:,\\d{3})+)", height_text))
        block_height = int(height_text.replace(",", "")) if valid_height else None
        elapsed_minutes = parse_elapsed_minutes(cells[5])
        wallet_label = cells[0].strip()
        rows.append({
            "currency": currency,
            "currency_label": currency_text,
            "network_name": network_name,
            "block_state": state_map.get(state_text, "unknown"),
            "block_height": block_height,
            "block_elapsed_minutes": elapsed_minutes,
            "wallet_state": wallet_map.get(wallet_label, "unknown"),
            "wallet_state_label": wallet_label,
            "notice": cells[6].strip() if len(cells) > 6 else "",
        })
    return rows


def _find_edge_executable() -> str | None:
    candidates = [
        shutil.which("msedge"),
        os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("PROGRAMFILES", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
    ]
    return next((path for path in candidates if path and os.path.isfile(path)), None)


def fetch_upbit_public_wallet_status(timeout_seconds: int = 60) -> list[dict]:
    """Render Upbit's public page with installed Edge and return parsed table rows."""
    edge = _find_edge_executable()
    if not edge:
        raise RuntimeError("Microsoft Edge를 찾을 수 없어 업비트 공개 페이지를 읽지 못했습니다.")
    with tempfile.TemporaryDirectory(prefix="chainpulse-upbit-") as profile:
        command = [
            edge,
            "--headless=new",
            "--disable-gpu",
            "--disable-extensions",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            f"--user-data-dir={profile}",
            "--virtual-time-budget=15000",
            "--dump-dom",
            UPBIT_WALLET_STATUS_URL,
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                encoding="utf-8",
                errors="replace",
            )
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("업비트 공개 페이지 렌더링 시간이 초과되었습니다.") from exc
        if result.returncode != 0 and not result.stdout:
            detail = (result.stderr or "Edge 실행 실패")[-300:]
            raise RuntimeError(f"업비트 공개 페이지 렌더링 실패: {detail}")
        rows = parse_wallet_status_dom(result.stdout or "")
        # The live page normally contains hundreds of asset/network rows.
        # Reject a partially rendered table so a transient browser failure cannot
        # erase a previously complete exchange-to-chain mapping.
        if len(rows) < 100:
            raise RuntimeError(
                f"업비트 공개 페이지 표가 일부만 렌더링된 것으로 보여 갱신을 보류합니다. 추출 행: {len(rows)}"
            )
        return rows
