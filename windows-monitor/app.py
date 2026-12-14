from __future__ import annotations
import csv, json, os, queue, threading, time, logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
import tkinter as tk
from tkinter import ttk, messagebox
import httpx

APP_DIR = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "ChainPulse"
APP_DIR.mkdir(parents=True, exist_ok=True)
BASE = Path(getattr(__import__("sys"), "_MEIPASS", Path(__file__).parent))
CONFIG = BASE / "chains.json"
LOGFILE = APP_DIR / "events.csv"
POLL_SECONDS = 10
MARKET_REFRESH_SECONDS = 900
TIMEOUT = 4.5

def rpc_height(client, kind, url):
    url = url.rstrip("/")
    if kind == "evm":
        r = client.post(url, json={"jsonrpc":"2.0","method":"eth_blockNumber","params":[],"id":1})
        r.raise_for_status(); return int(r.json()["result"], 16)
    if kind == "tendermint":
        r = client.get(url + "/status"); r.raise_for_status()
        d = r.json(); d = d.get("result", d)
        return int(d["sync_info"]["latest_block_height"])
    if kind == "solana":
        r = client.post(url, json={"jsonrpc":"2.0","method":"getSlot","params":[{"commitment":"finalized"}],"id":1})
        r.raise_for_status(); return int(r.json()["result"])
    if kind == "sui":
        r = client.post(url, json={"jsonrpc":"2.0","method":"sui_getLatestCheckpointSequenceNumber","params":[],"id":1})
        r.raise_for_status()
        payload = r.json()
        if "error" in payload:
            error = payload["error"]
            raise RuntimeError(f"Sui RPC error {error.get('code', '')}: {error.get('message', str(error))}")
        result = payload.get("result")
        if result is None:
            raise ValueError(f"Sui RPC response missing result: {str(payload)[:180]}")
        return int(result)
    if kind == "aptos":
        base = url if url.endswith("/v1") else url + "/v1"
        r = client.get(base); r.raise_for_status(); return int(r.json()["block_height"])
    if kind == "tezos":
        r = client.get(url + "/chains/main/blocks/head/header"); r.raise_for_status()
        return int(r.json()["level"])
    if kind == "algorand":
        r = client.get(url + "/v2/status"); r.raise_for_status()
        return int(r.json()["last-round"])
    if kind == "cardano":
        r = client.get(url + "/tip"); r.raise_for_status()
        d = r.json(); d = d[0] if isinstance(d, list) else d
        return int(d["block_no"])
    if kind == "substrate":
        r = client.post(url, json={"jsonrpc":"2.0","method":"chain_getHeader","params":[],"id":1})
        r.raise_for_status(); return int(r.json()["result"]["number"], 16)
    if kind == "bitcoin_esplora":
        r = client.get(url + "/blocks/tip/height"); r.raise_for_status()
        return int(r.text.strip())
    if kind == "tron":
        r = client.post(url + "/wallet/getnowblock", json={}); r.raise_for_status()
        return int(r.json()["block_header"]["raw_data"]["number"])
    if kind == "xrpl":
        r = client.post(url, json={"method":"ledger","params":[{"ledger_index":"validated","transactions":False}]})
        r.raise_for_status()
        return int(r.json()["result"]["ledger_index"])
    if kind == "near":
        r = client.post(url, json={"jsonrpc":"2.0","id":"chainpulse","method":"block","params":{"finality":"final"}})
        r.raise_for_status(); return int(r.json()["result"]["header"]["height"])
    if kind == "stellar":
        r = client.get(url + "/ledgers", params={"order":"desc","limit":1})
        r.raise_for_status(); return int(r.json()["_embedded"]["records"][0]["sequence"])
    if kind == "hedera_mirror":
        r = client.get(url + "/api/v1/blocks", params={"limit":1,"order":"desc"})
        r.raise_for_status(); return int(r.json()["blocks"][0]["number"])
    raise ValueError("지원하지 않는 RPC 방식: " + kind)

def read_chain(client, chain):
    values=[]; errors=[]
    for endpoint in chain.get("rpc_endpoints", []):
        try: values.append(rpc_height(client, chain["rpc_type"], endpoint))
        except Exception as exc: errors.append(str(exc)[:100])
    return chain, values, errors

def load_exchange_markets(client):
    sources = {
        "업비트":"https://api.upbit.com/v1/market/all?isDetails=true",
        "빗썸":"https://api.bithumb.com/v1/market/all?isDetails=true",
    }
    all_markets=[]
    for exchange, url in sources.items():
        response=client.get(url); response.raise_for_status()
        for item in response.json():
            pair=item.get("market","")
            parts=[p.upper() for p in pair.split("-") if p]
            # A market pair can contain two crypto assets (for example BTC-ETH).
            # Keep both as listed assets; exclude fiat quote currencies only.
            for ticker in parts:
                if ticker not in ("KRW","USD"):
                    all_markets.append({"exchange":exchange,"ticker":ticker,"pair":pair,
                        "name":(item.get("korean_name") or item.get("english_name") or ticker)
                        if ticker == parts[-1] else ticker})
    return all_markets

class Monitor(threading.Thread):
    def __init__(self, events, stop):
        super().__init__(daemon=True); self.events=events; self.stop=stop
        self.state={}
        self.chains=json.loads(CONFIG.read_text(encoding="utf-8"))["chains"]
        self.client=httpx.Client(timeout=TIMEOUT, headers={"User-Agent":"ChainPulse-Windows/0.2"})
        self.last_market_sync=0
    def emit(self, kind, chain, detail):
        self.events.put((kind, chain, detail))
        try:
            new = not LOGFILE.exists()
            with LOGFILE.open("a", newline="", encoding="utf-8-sig") as f:
                w=csv.writer(f)
                if new: w.writerow(["time_utc","event","chain","ticker","detail"])
                w.writerow([datetime.now(timezone.utc).isoformat(),kind,chain["name"],chain["ticker"],detail])
        except Exception: logging.exception("event log write failed")
    def sync_markets(self):
        try:
            markets=load_exchange_markets(self.client)
            known={str(t).upper() for c in self.chains for t in c.get("tickers_affected",[c["ticker"]])}
            unique={}
            for m in markets:
                unique.setdefault((m["exchange"],m["ticker"]),m)
            unique_tickers={m["ticker"] for m in unique.values()}
            unknown=[m for m in unique.values() if m["ticker"] not in known]
            candidates=[m for m in unique.values() if m["ticker"] in known]
            self.events.put(("info",None,f"거래소 목록 갱신: {len(unique_tickers)}개 고유 티커 / {len(unique)}개 거래소별 티커 항목 · 티커 일치 후보 {len({m['ticker'] for m in candidates})}개 · 미매핑 {len({m['ticker'] for m in unknown})}개"))
            # Ticker matches are only candidates, not proof of the exchange's
            # supported deposit/withdrawal network. Keep that distinction visible.
            for m in candidates:
                row={"chain_id":"candidate-"+m["ticker"],"name":m["name"],"ticker":m["ticker"]}
                self.events.put(("candidate",row,f"{m['exchange']} {m['pair']} · 티커 일치 후보만 확인됨; 실제 입출금 네트워크는 미확인"))
            for m in unknown:
                row={"chain_id":"unmapped-"+m["ticker"],"name":m["name"],"ticker":m["ticker"]}
                self.events.put(("unmapped",row,f"{m['exchange']} {m['pair']} · 네트워크 연결 정보가 없어 블록 감시 불가"))
            self.last_market_sync=time.monotonic()
        except Exception as exc:
            self.events.put(("info",None,f"거래소 상장목록 조회 실패: {str(exc)[:160]}"))
    def run(self):
        self.events.put(("info",None,f"등록된 {len(self.chains)}개 네트워크 감시 시작"))
        with ThreadPoolExecutor(max_workers=12) as pool:
            while not self.stop.is_set():
                started=time.monotonic()
                if time.monotonic()-self.last_market_sync >= MARKET_REFRESH_SECONDS:
                    self.sync_markets()
                futures=[pool.submit(read_chain,self.client,c) for c in self.chains]
                for future in as_completed(futures):
                    if self.stop.is_set(): break
                    try: c,good,errors=future.result()
                    except Exception as exc:
                        self.events.put(("info",None,f"감시 작업 오류: {str(exc)[:120]}")); continue
                    if not good:
                        # A monitoring/API outage is not evidence that the chain stopped.
                        # Restart the no-new-block timer after the next successful observation.
                        previous=self.state.get(c["chain_id"])
                        if previous is not None:
                            previous["changed"]=time.monotonic()
                            previous["stalls"]=0
                        self.events.put(("error",c,"RPC 응답 실패: "+(errors[0] if errors else "알 수 없는 오류")+" · 연결 복구 후 다시 판정"))
                        continue
                    heights=sorted(good); height=heights[len(heights)//2]
                    now=time.monotonic(); key=c["chain_id"]
                    s=self.state.setdefault(key,{"height":height,"changed":now,"stalls":0,"halt":False})
                    if height>s["height"]:
                        was=s["halt"]; downtime=now-s["changed"]
                        s.update(height=height,changed=now,stalls=0,halt=False)
                        if was: self.emit("복구",c,f"새 블록 확인: {height:,} / 관측 중단 {downtime:.0f}초")
                        self.events.put(("ok",c,f"정상 · 높이 {height:,} · RPC {len(good)}/{len(c.get('rpc_endpoints',[]))}"))
                    elif height<s["height"]:
                        s.update(height=height,changed=now,stalls=0,halt=False)
                        self.events.put(("warn",c,f"높이 역행 감지 · 재확인 필요 ({height:,})"))
                    else:
                        s["stalls"]+=1; elapsed=now-s["changed"]
                        threshold=max(float(c.get("avg_block_time",5))*float(c.get("stall_multiplier",3)),float(c.get("minimum_stall_seconds",60)))
                        if elapsed>=threshold and s["stalls"]>=3 and not s["halt"]:
                            s["halt"]=True
                            confidence="복수 RPC 확인" if len(good)>=2 else "단일 RPC만 응답 — 공급자 장애 가능성 있음"
                            self.emit("중단 의심",c,f"높이 {height:,} 변화 없음 {elapsed:.0f}초 · {confidence}")
                            self.events.put(("halt",c,f"중단 의심 · {elapsed:.0f}초 · {confidence}"))
                        elif s["halt"]:
                            self.events.put(("halt",c,f"중단 의심 지속 · {elapsed:.0f}초 · 높이 {height:,}"))
                        else:
                            self.events.put(("warn",c,f"새 블록 대기 · {elapsed:.0f}초 · 높이 {height:,}"))
                self.stop.wait(max(1,POLL_SECONDS-(time.monotonic()-started)))
        self.client.close()
        self.events.put(("info",None,"감시가 중지되었습니다."))

class App:
    def __init__(self, root):
        self.root=root; root.title("ChainPulse · 블록 생성 감시"); root.geometry("1080x660")
        self.events=queue.Queue(); self.stop=threading.Event(); self.monitor=None
        self.rows={}; self.last_alert={}; self.alert_windows={}
        top=ttk.Frame(root,padding=10); top.pack(fill="x")
        ttk.Label(top,text="업비트·빗썸 상장 코인 블록 생성 감시",font=("맑은 고딕",14,"bold")).pack(side="left")
        self.start_btn=ttk.Button(top,text="감시 시작",command=self.start); self.start_btn.pack(side="right",padx=4)
        self.stop_btn=ttk.Button(top,text="감시 중지",command=self.pause,state="disabled"); self.stop_btn.pack(side="right",padx=4)
        self.summary=ttk.Label(root,text="시작을 누르면 감시를 시작합니다.",padding=(10,0)); self.summary.pack(anchor="w")
        cols=("chain","ticker","status","detail")
        self.tree=ttk.Treeview(root,columns=cols,show="headings",height=24)
        for col,title,width in [("chain","네트워크 / 자산",230),("ticker","티커",100),("status","상태",130),("detail","상세 정보",590)]:
            self.tree.heading(col,text=title); self.tree.column(col,width=width,anchor="w")
        self.tree.pack(fill="both",expand=True,padx=10,pady=10)
        self.tree.tag_configure("halt",foreground="#b00020"); self.tree.tag_configure("ok",foreground="#167c3a")
        self.tree.tag_configure("unmapped",foreground="#9a5b00")
        self.tree.tag_configure("candidate",foreground="#8a6d00")
        ttk.Label(root,text=f"10초 간격 조회 · 거래소 목록 15분마다 갱신 · 기록: {LOGFILE}",padding=8).pack(anchor="w")
        self.root.after(300,self.drain); self.root.protocol("WM_DELETE_WINDOW",self.close)
    def start(self):
        if self.monitor and self.monitor.is_alive(): return
        self.stop.clear(); self.monitor=Monitor(self.events,self.stop); self.monitor.start()
        self.start_btn.configure(state="disabled"); self.stop_btn.configure(state="normal")
    def pause(self):
        self.stop.set(); self.start_btn.configure(state="normal"); self.stop_btn.configure(state="disabled")
    def show_halt_window(self,c,detail):
        key=c["chain_id"]
        win=self.alert_windows.get(key)
        if win is not None and win.winfo_exists():
            for child in win.winfo_children():
                if isinstance(child,ttk.Label):
                    child.configure(text=f"{c['name']} ({c['ticker']})\n{detail}\n\nRPC 제공자 장애 가능성도 있습니다.")
            win.deiconify()
            win.lift()
            win.attributes("-topmost",True)
            return
        win=tk.Toplevel(self.root)
        win.title("블록 생성 중단 의심")
        win.attributes("-topmost",True)
        win.geometry("430x190")
        ttk.Label(win,text=f"{c['name']} ({c['ticker']})",font=("맑은 고딕",12,"bold")).pack(padx=16,pady=(16,6))
        ttk.Label(win,text=f"{detail}\n\nRPC 제공자 장애 가능성도 있습니다.",wraplength=390).pack(padx=16,pady=6)
        ttk.Button(win,text="확인 (감시는 계속)",command=win.withdraw).pack(pady=10)
        self.alert_windows[key]=win
    def close_halt_window(self,key):
        win=self.alert_windows.pop(key,None)
        if win is not None:
            try:
                if win.winfo_exists(): win.destroy()
            except tk.TclError:
                pass
    def drain(self):
        try:
            while True:
                kind,c,detail=self.events.get_nowait()
                if c:
                    key=c["chain_id"]
                    status={"ok":"정상","halt":"중단 의심","error":"연결 오류","warn":"확인 중","unmapped":"네트워크 미매핑","candidate":"티커 일치 후보"}.get(kind,kind)
                    values=(c["name"],c["ticker"],status,detail)
                    tag=kind if kind in ("ok","halt","unmapped","candidate") else ""
                    if key in self.rows: self.tree.item(self.rows[key],values=values,tags=(tag,))
                    else: self.rows[key]=self.tree.insert("","end",values=values,tags=(tag,))
                else: self.summary.configure(text=detail)
                if kind=="halt" and c:
                    now=time.time()
                    if now-self.last_alert.get(c["chain_id"],0)>=30:
                        self.last_alert[c["chain_id"]]=now
                        try:
                            import winsound
                            winsound.MessageBeep(winsound.MB_ICONHAND)
                        except Exception:
                            self.root.bell()
                        self.show_halt_window(c,detail)
                elif kind=="복구" and c:
                    self.close_halt_window(c["chain_id"])
                    try:
                        import winsound
                        winsound.MessageBeep(winsound.MB_OK)
                    except Exception:
                        self.root.bell()
                    messagebox.showinfo("블록 생성 복구",f"{c['name']} ({c['ticker']})\n{detail}")
        except queue.Empty: pass
        self.root.after(300,self.drain)
    def close(self):
        self.stop.set(); self.root.destroy()

if __name__=="__main__":
    logging.basicConfig(level=logging.INFO)
    root=tk.Tk(); App(root); root.mainloop()
