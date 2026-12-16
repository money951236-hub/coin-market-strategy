#!/usr/bin/env python3
"""Beginner-friendly Windows desktop interface for the existing chain monitor.

This UI monitors only networks configured in config/chains.json. It does not
claim that every exchange-listed asset is covered; unsupported networks must
be added to the registry before they can be monitored.
"""
from __future__ import annotations

import queue
import threading
import json
from dataclasses import asdict
import tkinter as tk
from tkinter import ttk, messagebox
from pathlib import Path

import httpx

from main import load_chains, poll_all, setup_logging
from src.chain_monitor import AnomalyLevel, ChainMonitor
from src.halt_detector import HaltDetector
from src.signal_emitter import SignalEmitter
from src.state_store import StateStore
from src.exchange_markets import discover_exchange_assets
from src.network_mapper import build_coverage_report, load_mapping
from src.app_paths import app_data_dir

POLL_SECONDS = 10


class DesktopMonitor:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("ChainPulse - 블록 생성 감시")
        self.root.geometry("900x560")
        self.root.minsize(760, 420)
        self.events: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self.client = httpx.Client(timeout=10.0)
        self.chains = load_chains()
        self.monitors = [ChainMonitor(c, client=self.client) for c in self.chains]
        self.halt_detector = HaltDetector()
        self.signal_emitter = SignalEmitter()
        self.state_store = StateStore()
        self.emitted_count = len(self.signal_emitter.get_emitted())
        self.coverage_text = "거래소 종목 목록 확인 중..."
        self.coverage_report = None
        self.coverage_refreshing = False

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(250, self._drain_events)
        self._refresh_coverage()
        self.worker = threading.Thread(target=self._monitor_loop, daemon=True)
        self.worker.start()

    def _build_ui(self):
        header = ttk.Frame(self.root, padding=12)
        header.pack(fill="x")
        ttk.Label(header, text="ChainPulse 블록 생성 감시", font=("Malgun Gothic", 17, "bold")).pack(anchor="w")
        self.summary = ttk.Label(header, text=f"등록된 네트워크 {len(self.chains)}개 | {POLL_SECONDS}초 간격 감시")
        self.summary.pack(anchor="w", pady=(5, 0))

        columns = ("chain", "ticker", "height", "elapsed", "rpc", "level", "status")
        self.table = ttk.Treeview(self.root, columns=columns, show="headings", height=18)
        labels = {"chain": "네트워크", "ticker": "코인", "height": "최근 블록 높이", "elapsed": "마지막 블록 경과", "rpc": "정상 RPC", "level": "이상 단계", "status": "상태"}
        widths = {"chain": 190, "ticker": 65, "height": 145, "elapsed": 125, "rpc": 75, "level": 90, "status": 145}
        for col in columns:
            self.table.heading(col, text=labels[col])
            self.table.column(col, width=widths[col], anchor="center")
        self.table.pack(fill="both", expand=True, padx=12, pady=8)

        footer = ttk.Frame(self.root, padding=(12, 0, 12, 12))
        footer.pack(fill="x")
        self.last_update = ttk.Label(footer, text="연결 확인 중...")
        self.last_update.pack(side="left")
        ttk.Button(footer, text="종목 목록 새로고침", command=self._refresh_coverage).pack(side="right", padx=(0, 8))
        ttk.Button(footer, text="거래소 종목 현황", command=self._open_coverage).pack(side="right", padx=(0, 8))
        ttk.Button(footer, text="종료", command=self.close).pack(side="right")

        self.table.tag_configure("ok", foreground="#16803c")
        self.table.tag_configure("warning", foreground="#b7791f")
        self.table.tag_configure("alert", foreground="#c05621")
        self.table.tag_configure("critical", foreground="#c53030")
        self.table.tag_configure("error", foreground="#666666")

    def _refresh_coverage(self):
        """Refresh public exchange listings without blocking the desktop UI."""
        if self.coverage_refreshing or self.stop_event.is_set():
            return
        self.coverage_refreshing = True
        self.coverage_text = "거래소 종목 목록 새로고침 중..."
        self.last_update.config(text=self.coverage_text)
        threading.Thread(target=self._coverage_refresh_worker, daemon=True).start()

    def _coverage_refresh_worker(self):
        # Public endpoints only; no private account API key is used.
        try:
            listed = discover_exchange_assets(self.chains)
            report = build_coverage_report(
                [asdict(asset) for asset in listed],
                load_mapping(),
                {str(chain.get("chain_id")) for chain in self.chains},
            )
            coverage_path = app_data_dir() / "exchange_coverage.json"
            coverage_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            self.events.put(("coverage", report))
        except Exception as exc:
            self.events.put(("coverage_error", str(exc)))
        finally:
            self.events.put(("coverage_refresh_done", None))

    def _monitor_loop(self):
        while not self.stop_event.is_set():
            try:
                statuses = poll_all(self.monitors, self.halt_detector, self.signal_emitter, self.state_store)
                emitted = self.signal_emitter.get_emitted()
                new_signals = emitted[self.emitted_count:]
                self.emitted_count = len(emitted)
                self.events.put(("status", statuses))
                for signal in new_signals:
                    self.events.put(("signal", signal))
            except Exception as exc:
                self.events.put(("error", str(exc)))
            self.stop_event.wait(POLL_SECONDS)

    def _drain_events(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "status":
                    self._show_status(payload)
                elif kind == "signal":
                    self._show_signal(payload)
                elif kind == "coverage":
                    self._show_coverage(payload)
                elif kind == "coverage_error":
                    self.coverage_text = f"거래소 종목 조회 실패: {payload}"
                    self.last_update.config(text=self.coverage_text)
                elif kind == "coverage_refresh_done":
                    self.coverage_refreshing = False
                elif kind == "error":
                    self.last_update.config(text=f"감시 오류: {payload}")
        except queue.Empty:
            pass
        if not self.stop_event.is_set():
            self.root.after(250, self._drain_events)

    def _show_status(self, statuses):
        for item in self.table.get_children():
            self.table.delete(item)
        errors = 0
        anomalies = 0
        for s in statuses:
            if s.rpc_success_count >= 2:
                rpc_state = f"{s.rpc_success_count}/{s.rpc_endpoint_count} " + ("일치" if s.rpc_heights_agree else "불일치")
            elif s.rpc_success_count == 1:
                rpc_state = f"1/{s.rpc_endpoint_count} 단일 응답"
            else:
                rpc_state = f"0/{s.rpc_endpoint_count} 응답 없음"
            if s.error:
                errors += 1
                values = (s.chain_name, s.ticker, "-", "-", rpc_state, "-", f"RPC 오류: {s.error[:55]}")
                tag = "error"
            else:
                if s.anomaly_level != AnomalyLevel.NONE:
                    anomalies += 1
                block = s.latest_block
                height = f"{block.height:,}" if block else "-"
                elapsed = f"{s.seconds_since_last_block:.1f}초" if block else "-"
                level = s.anomaly_level.value.upper()
                status = "정상" if s.anomaly_level == AnomalyLevel.NONE else "블록 지연 의심"
                values = (s.chain_name, s.ticker, height, elapsed, rpc_state, level, status)
                tag = s.anomaly_level.value if s.anomaly_level.value != "none" else "ok"
            self.table.insert("", "end", values=values, tags=(tag,))
        self.summary.config(text=f"등록 네트워크 {len(statuses)}개 | 이상 {anomalies}개 | RPC 오류 {errors}개 | {POLL_SECONDS}초 간격")
        self.last_update.config(text=f"최근 조회 완료 | {self.coverage_text}")

    def _show_coverage(self, report):
        self.coverage_report = report
        self.coverage_text = (
            f"거래 페어 {report['total_markets']}개 | "
            f"네트워크 매핑 {report['mapped']}개 | "
            f"미확인 {report['unmapped'] + report['ambiguous'] + report['needs_review'] + report['network_not_monitored']}개"
        )
        self.last_update.config(text=self.coverage_text)

    def _open_coverage(self):
        """Show every discovered market and its conservative network mapping state."""
        if not self.coverage_report:
            messagebox.showinfo(
                "거래소 종목 현황",
                "아직 거래소 종목 목록을 불러오지 못했습니다. 잠시 후 다시 눌러주세요.",
                parent=self.root,
            )
            return

        report = self.coverage_report
        window = tk.Toplevel(self.root)
        window.title("업비트·빗썸 거래소 종목 현황")
        window.geometry("900x520")
        window.transient(self.root)

        summary = (
            f"전체 {report['total_markets']}개 | 매핑 확인 {report['mapped']}개 | "
            f"미확인 {report['unmapped'] + report['ambiguous'] + report['needs_review'] + report['network_not_monitored']}개"
        )
        ttk.Label(window, text=summary, padding=10).pack(anchor="w")
        ttk.Label(
            window,
            text="미확인 종목은 블록 감시 대상에 포함되지 않습니다. 티커 이름만으로 네트워크를 추측하지 않습니다.",
            padding=(10, 0, 10, 8),
        ).pack(anchor="w")

        frame = ttk.Frame(window, padding=(10, 0, 10, 10))
        frame.pack(fill="both", expand=True)
        columns = ("exchange", "market", "ticker", "state", "network")
        table = ttk.Treeview(frame, columns=columns, show="headings")
        headings = {
            "exchange": "거래소",
            "market": "마켓 코드",
            "ticker": "코인",
            "state": "네트워크 확인",
            "network": "감시 네트워크",
        }
        widths = {"exchange": 110, "market": 150, "ticker": 90, "state": 150, "network": 300}
        for column in columns:
            table.heading(column, text=headings[column])
            table.column(column, width=widths[column], anchor="center")
        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=table.yview)
        table.configure(yscrollcommand=scrollbar.set)
        table.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        state_labels = {
            "mapped": "확인 완료",
            "needs_review": "추가 확인 필요",
            "ambiguous": "네트워크 불명확",
            "unmapped": "미매핑",
            "network_not_monitored": "감시망 미등록",
        }
        for item in report.get("markets", []):
            state = item.get("mapping_status", "unmapped")
            table.insert(
                "",
                "end",
                values=(
                    item.get("exchange", ""),
                    item.get("market", ""),
                    item.get("ticker", ""),
                    state_labels.get(state, state),
                    item.get("network_id") or "-",
                ),
            )

    def _show_signal(self, signal):
        ticker = signal.get("ticker", "알 수 없음")
        if signal.get("signal_type") == "block_halt":
            # Sound first so the alert is audible before the modal popup.
            try:
                self.root.bell()
            except tk.TclError:
                pass
            messagebox.showwarning(
                "블록 생성 중단 의심",
                f"{ticker} 네트워크에서 블록 생성 중단이 의심됩니다.\n"
                f"네트워크: {signal.get('chain')}\n"
                f"마지막 블록 높이: {signal.get('last_block_height')}\n"
                f"마지막 블록 이후: {signal.get('seconds_since_last_block')}초\n"
                f"정상 응답 RPC: {signal.get('rpc_success_count', 0)}/{signal.get('rpc_endpoint_count', 0)}개\n"
                f"RPC 블록 높이 비교: {'일치' if signal.get('rpc_heights_agree') else '비교 불가/불일치'}\n"
                f"판정 신뢰도: {signal.get('confidence', 'medium')}\n\n"
                "공개 RPC 장애 가능성도 있으므로 거래소 출금 공지와 다른 탐색기로 교차 확인하세요.",
                parent=self.root,
            )
        elif signal.get("signal_type") == "chain_resumed":
            messagebox.showinfo(
                "블록 생성 재개",
                f"{ticker} 네트워크의 블록 생성이 재개됐습니다.\n새 블록 높이: {signal.get('resumed_height')}",
                parent=self.root,
            )

    def close(self):
        self.stop_event.set()
        try:
            self.client.close()
        finally:
            self.root.destroy()


def main():
    setup_logging()
    root = tk.Tk()
    DesktopMonitor(root)
    root.mainloop()


if __name__ == "__main__":
    main()
