from __future__ import annotations
import csv, json, os, queue, threading, time, logging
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
TIMEOUT = 8.0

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
        r.raise_for_status(); return int(r.json()["result"])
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
    raise ValueError("지원하지 않는 RPC 방식: " + kind)

class Monitor(threading.Thread):
    def __init__(self, events, stop):
        super().__init__(daemon=True); self.events=events; self.stop=stop
        self.state={}
        self.chains=json.loads(CONFIG.read_text(encoding="utf-8"))["chains"]
        self.client=httpx.Client(timeout=TIMEOUT, headers={"User-Agent":"ChainPulse-Windows/0.1"})
    def emit(self, kind, chain, detail):
        self.events.put((kind, chain, detail))
        try:
            new = not LOGFILE.exists()
            with LOGFILE.open("a", newline="", encoding="utf-8-sig") as f:
                w=csv.writer(f)
                if new: w.writerow(["time_utc","event","chain","ticker","detail"])
                w.writerow([datetime.now(timezone.utc).isoformat(),kind,chain["name"],chain["ticker"],detail])
        except Exception: logging.exception("event log write failed")
    def run(self):
        self.events.put(("info",None,f"{len(self.chains)}개 체인 감시 시작"))
        while not self.stop.is_set():
            started=time.monotonic()
            for c in self.chains:
                if self.stop.is_set(): break
                key=c["chain_id"]; urls=c.get("rpc_endpoints",[])
                good=[]; errors=[]
                for url in urls:
                    try: good.append(rpc_height(self.client,c["rpc_type"],url))
                    except Exception as e: errors.append(str(e)[:120])
                if not good:
                    self.events.put(("error",c,"RPC 응답 실패: " + (errors[0] if errors else "알 수 없는 오류")))
                    continue
                # Use the median height across configured independent endpoints.
                heights=sorted(good); height=heights[len(heights)//2]
                now=time.monotonic(); s=self.state.setdefault(key,{"height":height,"changed":now,"stalls":0,"halt":False})
                if height > s["height"]:
                    was=s["halt"]; downtime=now-s["changed"]
                    s.update(height=height,changed=now,stalls=0,halt=False)
                    if was: self.emit("복구",c,f"새 블록 확인: {height:,} / 관측 중단 {downtime:.0f}초")
                    self.events.put(("ok",c,f"정상 · 높이 {height:,} · RPC {len(good)}/{len(urls)}"))
                elif height < s["height"]:
                    s.update(height=height,changed=now,stalls=0,halt=False)
                    self.events.put(("warn",c,f"높이 역행 감지 · RPC 응답 재확인 필요 ({height:,})"))
                else:
                    s["stalls"] += 1
                    elapsed=now-s["changed"]
                    threshold=max(float(c.get("avg_block_time",5))*10,60)
                    enough_sources=len(good)>=2
                    if elapsed>=threshold and s["stalls"]>=3 and not s["halt"]:
                        s["halt"]=True
                        confidence="복수 RPC 확인" if enough_sources else "단일 RPC만 설정됨 — 체인 중단 확정 아님"
                        self.emit("중단 의심",c,f"높이 {height:,} 변화 없음 {elapsed:.0f}초 · {confidence}")
                        self.events.put(("halt",c,f"중단 의심 · {elapsed:.0f}초 · {confidence}"))
                    elif s["halt"]:
                        self.events.put(("halt",c,f"중단 의심 지속 · {elapsed:.0f}초 · 높이 {height:,}"))
                    else:
                        self.events.put(("warn",c,f"블록 높이 변화 대기 · {elapsed:.0f}초 · 높이 {height:,}"))
            self.stop.wait(max(1, POLL_SECONDS-(time.monotonic()-started)))
        self.client.close()
        self.events.put(("info",None,"감시가 중지되었습니다."))

class App:
    def __init__(self, root):
        self.root=root; root.title("ChainPulse · 블록 생성 감시"); root.geometry("1000x620")
        self.events=queue.Queue(); self.stop=threading.Event(); self.monitor=None
        self.rows={}; self.alerting=False; self.last_alert={}
        top=ttk.Frame(root,padding=10); top.pack(fill="x")
        ttk.Label(top,text="업비트·빗썸 상장 코인 기반 메인넷 블록 감시",font=("맑은 고딕",14,"bold")).pack(side="left")
        self.start_btn=ttk.Button(top,text="감시 시작",command=self.start); self.start_btn.pack(side="right",padx=4)
        self.stop_btn=ttk.Button(top,text="감시 중지",command=self.pause,state="disabled"); self.stop_btn.pack(side="right",padx=4)
        self.summary=ttk.Label(root,text="시작을 누르면 등록된 체인 감시를 시작합니다.",padding=(10,0)); self.summary.pack(anchor="w")
        cols=("chain","ticker","status","detail")
        self.tree=ttk.Treeview(root,columns=cols,show="headings",height=22)
        for col,title,width in [("chain","네트워크",220),("ticker","대표 티커",100),("status","상태",130),("detail","상세 정보",520)]:
            self.tree.heading(col,text=title); self.tree.column(col,width=width,anchor="w")
        self.tree.pack(fill="both",expand=True,padx=10,pady=10)
        self.tree.tag_configure("halt",foreground="#b00020"); self.tree.tag_configure("ok",foreground="#167c3a")
        bottom=ttk.Label(root,text=f"감시 간격 {POLL_SECONDS}초 · 기록 위치: {LOGFILE}",padding=8); bottom.pack(anchor="w")
        self.root.after(300,self.drain); self.root.protocol("WM_DELETE_WINDOW",self.close)
    def start(self):
        if self.monitor and self.monitor.is_alive(): return
        self.stop.clear(); self.monitor=Monitor(self.events,self.stop); self.monitor.start()
        self.start_btn.configure(state="disabled"); self.stop_btn.configure(state="normal")
    def pause(self):
        self.stop.set(); self.start_btn.configure(state="normal"); self.stop_btn.configure(state="disabled")
    def drain(self):
        try:
            while True:
                kind,c,detail=self.events.get_nowait()
                if c:
                    key=c["chain_id"]; values=(c["name"],c["ticker"],{"ok":"정상","halt":"중단 의심","error":"연결 오류","warn":"확인 중"}.get(kind,kind),detail)
                    if key in self.rows: self.tree.item(self.rows[key],values=values,tags=(kind if kind in ("ok","halt") else "",))
                    else: self.rows[key]=self.tree.insert("", "end",values=values,tags=(kind if kind in ("ok","halt") else "",))
                else: self.summary.configure(text=detail)
                if kind=="halt" and c:
                    now=time.time()
                    if now-self.last_alert.get(c["chain_id"],0)>=30:
                        self.last_alert[c["chain_id"]]=now
                        self.root.bell()
                        messagebox.showwarning("블록 생성 중단 의심",f"{c['name']} ({c['ticker']})\\n{detail}\\n\\nRPC 장애일 수도 있으므로 체인 중단 확정으로 단정하지 마세요.")
                elif kind=="복구" and c:
                    self.root.bell()
                    messagebox.showinfo("블록 생성 복구",f"{c['name']} ({c['ticker']})\\n{detail}")
        except queue.Empty: pass
        self.root.after(300,self.drain)
    def close(self):
        self.stop.set(); self.root.destroy()

if __name__=="__main__":
    logging.basicConfig(level=logging.INFO)
    root=tk.Tk(); App(root); root.mainloop()
