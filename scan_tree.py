"""
scan_tree.py - 資料夾掃描結果樹狀圖 (永久記錄 + 危險檔案警告)
====================================================
功能
  1. 掃描完後以「資料夾分支圖」顯示整棵樹 (排版沿用 tree_layout.py = 你的第一份分支圖程式)
  2. 掃描結果永久存檔 (scan_records.json)，下次開啟程式自動載入上次結果
  3. 危險檔案換色 (紅色)；含危險檔案的資料夾以紅框 + ⚠數量標示
  4. 滑鼠停在節點上 -> 浮動視窗顯示該節點所有危險資訊 (資料夾 = 底下全部危險檔案)
  5. 點資料夾 = 進入該資料夾 (只顯示它的子樹，可按「上一層」)；點檔案 = 右側顯示詳細資訊，雙擊開啟
  6. 之後若危險檔案被「開啟」或「複製」 -> 跳警告訊息 (並寫進記錄，節點外框變橘色)
     * 掃描期間 / 掃描剛結束 3 秒內，即使掃到危險檔案也不跳警告 (只有換色)
偵測方式 (Windows 的 watchdog 看不到「開啟」，所以多管齊下)
  - 複製到剪貼簿 : 每 0.4 秒看剪貼簿序號，是檔案時比對危險清單 (含資料夾內的危險檔案)
  - 複製到別處   : watchdog 看到新檔案，大小+檔名 (或大小+修改時間) 與危險檔案相同
  - 被程式開啟   : psutil 每 2 秒查哪個程式握著危險檔案的 handle (需 pip install psutil)
  - 移動/改名/修改/刪除 : watchdog，預設不警告 (改 ALERT_KINDS 即可)
需要：pip install watchdog psutil
"""
import ctypes
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext, font as tkfont

import tree_layout as TL            # 第一份程式 (資料夾分支圖) 存成 tree_layout.py，只用它的排版與繪圖函式

try:
    from watchdog.observers import Observer
    from watchdog.events import FileSystemEventHandler
except ImportError:                  # 沒裝 watchdog 就只剩剪貼簿 / psutil 偵測
    Observer = None
    FileSystemEventHandler = object

RECORD_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scan_records.json")

DANGER_COLOR = "#e5484d"             # 危險檔案底色
ALERT_OUTLINE = "#ff9f1c"            # 曾被開啟/複製過的檔案外框
SELECT_OUTLINE = "#444"
ALERT_KINDS = {"opened", "copied"}   # 要跳警告的事件；想加 "moved" / "modified" / "deleted" 自己加
EXTRA_WATCH_DIRS = []                # 額外監控的資料夾 (例如備份資料夾，用來抓檔案被複製過去)；r"D:\H\Backup_PNG"
IGNORE_PROCS = {"system", "searchindexer.exe", "msmpeng.exe", "searchprotocolhost.exe"}  # 索引 / 防毒不算「被開啟」
KIND_TEXT = {"opened": "被開啟", "copied": "被複製", "moved": "被移動/改名",
             "modified": "被修改", "deleted": "被刪除"}
GRACE_AFTER_SCAN = 3.0               # 掃描結束後幾秒內不警告


def fmt_size(n):
    if n is None:
        return "?"
    n = float(n)
    for u in ("B", "KB", "MB"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} GB"


def _clip_seq():
    try:
        return ctypes.windll.user32.GetClipboardSequenceNumber()
    except Exception:
        return None


def _key(path):
    return os.path.normcase(os.path.abspath(path))


# =====================================================================
# 永久記錄
# =====================================================================
class RecordStore:
    """scan_records.json：{last_root, scans:{root_key:{root, scanned_at, files:{rel:{unsafe,reasons,size,mtime,alerts[]}}}}}"""

    def __init__(self, path=RECORD_FILE):
        self.path = path
        self.lock = threading.RLock()
        self.data = {"last_root": None, "scans": {}}
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                self.data.update(d)
        except (OSError, ValueError):
            pass

    def _flush(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def save_scan(self, root, results):
        """results: [{"path": 絕對路徑, "unsafe": bool, "reasons": [str, ...]}, ...] (安全的檔案也要給，才會畫在樹上)"""
        with self.lock:
            k = _key(root)
            old = self.data["scans"].get(k, {}).get("files", {})
            files = {}
            for r in results:
                rel = os.path.relpath(r["path"], root)
                try:
                    st = os.stat(r["path"])
                    size, mtime = st.st_size, st.st_mtime
                except OSError:
                    size = mtime = None
                files[rel] = {"unsafe": bool(r.get("unsafe")), "reasons": list(r.get("reasons") or []),
                              "size": size, "mtime": mtime, "alerts": old.get(rel, {}).get("alerts", [])}
            self.data["scans"][k] = {"root": os.path.abspath(root), "files": files,
                                     "scanned_at": time.strftime("%Y-%m-%d %H:%M:%S")}
            self.data["last_root"] = k
            self._flush()

    def get(self, root=None):
        with self.lock:
            k = _key(root) if root else self.data.get("last_root")
            return self.data["scans"].get(k)

    def add_alert(self, root, rel, record):
        with self.lock:
            rec = self.data["scans"].get(_key(root))
            info = rec["files"].get(rel) if rec else None
            if info is None:
                return
            info.setdefault("alerts", []).append(record)
            del info["alerts"][:-50]
            self._flush()


# =====================================================================
# 樹：由記錄建出節點 (格式與 tree_layout 相同)
# =====================================================================
def build_tree(root, files):
    top = {"name": os.path.basename(root.rstrip("\\/")) or root, "path": "", "children": [],
           "color": TL.LEVEL_COLORS[0]}
    index = {"": top}

    def folder(rel):
        if rel in index:
            return index[rel]
        parent = folder(os.path.dirname(rel))
        depth = rel.count(os.sep) + 1
        n = {"name": os.path.basename(rel), "path": rel, "children": [],
             "color": TL.LEVEL_COLORS[min(depth, len(TL.LEVEL_COLORS) - 1)]}
        parent["children"].append(n)
        index[rel] = n
        return n

    for rel in sorted(files, key=lambda r: (os.path.dirname(r).lower(), os.path.basename(r).lower())):
        info = files[rel]
        parent = folder(os.path.dirname(rel))
        n = {"name": os.path.basename(rel), "path": rel, "is_file": True, "info": info,
             "color": DANGER_COLOR if info["unsafe"] else TL.FILE_COLOR,
             "_alert": bool(info.get("alerts"))}
        parent["children"].append(n)
        index[rel] = n

    def tally(n):
        if n.get("is_file"):
            bad = n["info"]["unsafe"]
            n["_total"], n["_bad"] = 1, int(bad)
            n["_badlist"] = [(n["path"], n["info"].get("reasons") or [])] if bad else []
            return
        t = b = 0
        lst = []
        for k in n["children"]:
            tally(k)
            t += k["_total"]
            b += k["_bad"]
            lst += k["_badlist"]
        n["_total"], n["_bad"], n["_badlist"] = t, b, lst
        if not n["children"]:
            del n["children"]

    tally(top)
    return top, index


# =====================================================================
# 監控：開啟 / 複製
# =====================================================================
class _Handler(FileSystemEventHandler):
    def __init__(self, w):
        self.w = w

    def _src(self, p):
        return self.w.danger.get(_key(p))

    def on_modified(self, ev):
        s = None if ev.is_directory else self._src(ev.src_path)
        if s:
            self.w.emit("modified", s, "檔案內容被修改")

    def on_deleted(self, ev):
        s = None if ev.is_directory else self._src(ev.src_path)
        if s:
            self.w.emit("deleted", s, "檔案被刪除")

    def on_moved(self, ev):
        s = None if ev.is_directory else self._src(ev.src_path)
        if s:
            self.w.emit("moved", s, f"被移動/改名為：{ev.dest_path}")

    def on_opened(self, ev):                       # watchdog 只有 Linux 會送這個事件，Windows 靠 psutil
        s = None if ev.is_directory else self._src(ev.src_path)
        if s:
            self.w.emit("opened", s, "檔案被開啟")

    def on_created(self, ev):
        if ev.is_directory or self._src(ev.src_path):
            return
        threading.Timer(1.5, self.w.check_copy, args=(ev.src_path,)).start()   # 等複製寫完再比對大小


class DangerWatcher:
    COOLDOWN = 8                                    # 同一檔案同一種事件幾秒內只通知一次

    def __init__(self, on_alert):
        self.on_alert = on_alert
        self.root = None
        self.danger, self.sig_name, self.sig_time = {}, {}, {}
        self.observer = None
        self.paused = False
        self.paused_until = 0.0
        self._last = {}
        self._stop = threading.Event()

    def set_targets(self, root, files):
        self.root = root
        self.danger, self.sig_name, self.sig_time = {}, {}, {}
        for rel, info in files.items():
            if not info.get("unsafe"):
                continue
            ap = os.path.join(root, rel)
            self.danger[_key(ap)] = ap
            if info.get("size"):
                self.sig_name[(os.path.basename(rel).lower(), info["size"])] = ap
                if info.get("mtime"):
                    self.sig_time[(info["size"], int(info["mtime"]))] = ap

    def active(self):
        return not self.paused and time.time() >= self.paused_until

    def emit(self, kind, src, detail=""):
        if kind not in ALERT_KINDS or not self.active():
            return
        k = (kind, _key(src))
        now = time.time()
        if now - self._last.get(k, 0) < self.COOLDOWN:
            return
        self._last[k] = now
        self.on_alert(kind, src, detail)

    def match_paths(self, paths):
        """剪貼簿裡的路徑 -> 其中屬於危險檔案的 (資料夾則找底下的危險檔案)"""
        hits = []
        for p in paths:
            k = _key(p)
            if k in self.danger:
                hits.append(self.danger[k])
            elif os.path.isdir(p):
                pre = k + os.sep
                hits += [v for kk, v in self.danger.items() if kk.startswith(pre)]
        return hits

    def check_copy(self, path):
        try:
            st = os.stat(path)
        except OSError:
            return
        src = (self.sig_name.get((os.path.basename(path).lower(), st.st_size))
               or self.sig_time.get((st.st_size, int(st.st_mtime))))
        if src and _key(src) != _key(path) and st.st_size > 0:
            self.emit("copied", src, f"疑似被複製到：{path}")

    def start(self):
        self.stop()
        if not self.root or not self.danger:
            return
        self._stop = threading.Event()
        if Observer is not None:
            self.observer = Observer()
            h = _Handler(self)
            self.observer.schedule(h, self.root, recursive=True)
            for d in EXTRA_WATCH_DIRS:
                if os.path.isdir(d):
                    self.observer.schedule(h, d, recursive=False)
            self.observer.start()
        else:
            print("[警告] 未安裝 watchdog，無法偵測複製到別的資料夾 (pip install watchdog)")
        try:
            import psutil                           # noqa: F401
            threading.Thread(target=self._poll_open, args=(self._stop,), daemon=True).start()
        except ImportError:
            print("[警告] 未安裝 psutil，無法偵測「被程式開啟」 (pip install psutil)")

    def stop(self):
        self._stop.set()
        if self.observer is not None:
            try:
                self.observer.stop()
                self.observer.join(timeout=2)
            except Exception:
                pass
            self.observer = None

    def _poll_open(self, stop):
        import psutil
        me = os.getpid()
        while not stop.wait(2.0):
            if not self.active() or not self.danger:
                continue
            for p in psutil.process_iter(["pid", "name"]):
                if stop.is_set():
                    return
                if p.info["pid"] == me or (p.info["name"] or "").lower() in IGNORE_PROCS:
                    continue
                try:
                    files = p.open_files()
                except (psutil.Error, OSError):
                    continue
                for f in files:
                    s = self.danger.get(os.path.normcase(f.path))
                    if s:
                        self.emit("opened", s, f"被程式開啟：{p.info['name']} (PID {p.info['pid']})")


# =====================================================================
# 介面
# =====================================================================
class ScanTreeView(ttk.Frame):
    """用法：v = ScanTreeView(parent, app); v.pack(fill='both', expand=True)
       掃描前 v.begin_scan()；掃描後 v.set_results(root, results)；結束時 v.close()"""

    def __init__(self, parent, app=None, store=None):
        super().__init__(parent)
        self.app = app
        self.store = store or RecordStore()
        self.font = tkfont.Font(family=TL.FONT_FAMILY, size=TL.BASE_FONT)
        self._wcache = {}
        self.root_dir, self.files, self.index, self.top, self.cur = None, {}, {}, None, ""
        self.scale, self.world, self.ready, self.gen = 1.0, (1, 1), False, 0
        self.sel = None
        self.item_node = {}
        self._drawn = (0, 0, 0, 0)
        self._redraw_job = self._cull_job = None
        self._press, self._moved = (0, 0), False
        self._layout_lock = threading.Lock()
        self._tip, self._tip_node = None, None
        self.scanning, self._dialog = False, False
        self.alert_q = queue.Queue()
        self.watcher = DangerWatcher(lambda k, s, d: self.alert_q.put((k, s, d)))
        self.monitor = tk.BooleanVar(value=True)
        self._clip_seq = _clip_seq()
        self._build_ui()
        self.after(300, self.load)
        self.after(400, self._pump)

    # ---------- 介面 ----------
    def _build_ui(self):
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=4, pady=4)
        ttk.Button(bar, text="⬆ 上一層", command=self.up).pack(side="left")
        ttk.Button(bar, text="＋", width=3, command=lambda: self.zoom_center(1.25)).pack(side="left", padx=(8, 0))
        ttk.Button(bar, text="－", width=3, command=lambda: self.zoom_center(0.8)).pack(side="left", padx=2)
        ttk.Button(bar, text="適合視窗", command=self.fit).pack(side="left", padx=2)
        ttk.Checkbutton(bar, text="監控開啟/複製", variable=self.monitor,
                        command=self._toggle_monitor).pack(side="left", padx=10)
        self.zoom_var = tk.StringVar()
        ttk.Label(bar, textvariable=self.zoom_var).pack(side="left", padx=6)
        self.info_var = tk.StringVar(value="尚無掃描記錄，請先掃描資料夾")
        ttk.Label(bar, textvariable=self.info_var, foreground="#b45309").pack(side="left", padx=6)

        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True)
        left = ttk.Frame(pw)
        c = self.canvas = tk.Canvas(left, bg="white", highlightthickness=0)
        hs = ttk.Scrollbar(left, orient="horizontal", command=c.xview)
        vs = ttk.Scrollbar(left, orient="vertical", command=c.yview)
        c.configure(xscrollcommand=lambda a, b: (hs.set(a, b), self._check_cull()),
                    yscrollcommand=lambda a, b: (vs.set(a, b), self._check_cull()))
        hs.pack(side="bottom", fill="x")
        vs.pack(side="right", fill="y")
        c.pack(fill="both", expand=True)
        pw.add(left, weight=4)

        right = ttk.Frame(pw)
        self.crumb_var = tk.StringVar()
        ttk.Label(right, textvariable=self.crumb_var, wraplength=360).pack(anchor="w", padx=6, pady=6)
        self.detail = scrolledtext.ScrolledText(right, width=44, wrap="word", state="disabled",
                                                font=(TL.FONT_FAMILY, 10))
        self.detail.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        pw.add(right, weight=1)

        c.bind("<ButtonPress-1>", self._on_press)
        c.bind("<B1-Motion>", self._on_drag)
        c.bind("<Motion>", self._on_motion)
        c.bind("<Leave>", lambda e: self._hide_tip())
        c.bind("<MouseWheel>", lambda e: self.zoom_at(1.1 if e.delta > 0 else 1 / 1.1, e.x, e.y))
        c.bind("<Button-4>", lambda e: self.zoom_at(1.1, e.x, e.y))
        c.bind("<Button-5>", lambda e: self.zoom_at(1 / 1.1, e.x, e.y))
        c.bind("<Configure>", lambda e: self._schedule_redraw(150))
        c.tag_bind("node", "<ButtonRelease-1>", self._on_release)
        c.tag_bind("node", "<Double-Button-1>", self._on_double)

    # ---------- 載入 / 掃描 ----------
    def begin_scan(self):
        """掃描開始：暫停警告 (掃描本身會讀檔案)"""
        self.scanning = True
        self.watcher.paused = True
        self.watcher.stop()

    def end_scan(self):
        self.scanning = False
        self.watcher.paused = False
        self.watcher.paused_until = time.time() + GRACE_AFTER_SCAN

    def set_results(self, root, results):
        """掃描完成：存檔 -> 顯示。有危險檔案只換色，不跳警告。"""
        root = os.path.abspath(root)
        try:
            self.store.save_scan(root, results)
        finally:
            self.end_scan()                 # 一定要先解除掃描狀態：load() 只在 scanning=False 時才會重新啟動監控
        self.load(root)
        show = getattr(self.app, "show_tree_tab", None)
        if callable(show):                  # 掃描完自動切到「掃描樹狀圖」分頁
            show()

    def load(self, root=None):
        rec = self.store.get(root)
        if not rec:
            return
        self.root_dir, self.files = rec["root"], rec["files"]
        self.top, self.index = build_tree(self.root_dir, self.files)
        self._assign(self.top)
        bad = self.top["_bad"]
        self.info_var.set(f"{self.root_dir}　掃描於 {rec['scanned_at']}　檔案 {self.top['_total']}　"
                          f"⚠ 危險 {bad}" if bad else
                          f"{self.root_dir}　掃描於 {rec['scanned_at']}　檔案 {self.top['_total']}　未發現危險檔案")
        self.watcher.set_targets(self.root_dir, self.files)
        if self.monitor.get() and not self.scanning:
            self.watcher.start()
        self._show("")

    def _assign(self, n):
        name = n["name"]
        label = name if len(name) <= TL.MAX_LABEL else name[:TL.MAX_LABEL - 1] + "…"
        if not n.get("is_file") and n.get("_bad"):
            label += f" ⚠{n['_bad']}"
        n["_label"] = label
        w = self._wcache.get(label)
        if w is None:
            w = self._wcache[label] = max(TL.MIN_W, self.font.measure(label) + TL.PAD_X * 2)
        n["_nw"] = w
        for k in n.get("children", ()):
            self._assign(k)

    def _toggle_monitor(self):
        if self.monitor.get():
            self.watcher.start()
            print("[監控] 已開啟：危險檔案被開啟/複製時會警告")
        else:
            self.watcher.stop()
            print("[監控] 已關閉")

    def close(self):
        self.watcher.stop()

    # ---------- 排版 (背景執行緒) ----------
    def _show(self, rel):
        node = self.index.get(rel)
        if node is None:
            return
        self.cur, self.ready = rel, False
        self._hide_tip()
        self.canvas.delete("all")
        self.item_node.clear()
        self.gen += 1
        gen = self.gen
        self.crumb_var.set("📁 " + (os.path.join(self.root_dir, rel) if rel else self.root_dir))
        box = {}

        def work():
            with self._layout_lock:
                try:
                    box["wh"] = TL.analyze_layout(node, True, True, verbose=False)
                except Exception as ex:              # noqa: BLE001
                    box["e"] = ex

        th = threading.Thread(target=work, daemon=True)
        th.start()

        def poll():
            if th.is_alive():
                self.after(60, poll)
                return
            if gen != self.gen:
                return
            if "e" in box:
                messagebox.showerror("排版失敗", str(box["e"]))
                return
            self.world, self.ready = box["wh"], True
            self.fit()

        self.after(60, poll)

    def up(self):
        if self.cur:
            self._show(os.path.dirname(self.cur))

    # ---------- 繪圖 ----------
    def _tx(self, v):
        return v * self.scale + TL.MARGIN

    def _set_region(self):
        c, s = self.canvas, self.scale
        rw = max(self.world[0] * s + 2 * TL.MARGIN, c.winfo_width())
        rh = max(self.world[1] * s + 2 * TL.MARGIN, c.winfo_height())
        self._region = (rw, rh)
        c.configure(scrollregion=(0, 0, rw, rh))

    def _view_world(self):
        c, s, m = self.canvas, self.scale, TL.MARGIN
        return ((c.canvasx(0) - m) / s, (c.canvasy(0) - m) / s,
                (c.canvasx(c.winfo_width()) - m) / s, (c.canvasy(c.winfo_height()) - m) / s)

    def draw(self):
        if not self.ready:
            return
        c = self.canvas
        c.delete("all")
        self.item_node.clear()
        self._set_region()
        vx0, vy0, vx1, vy1 = self._view_world()
        pw, ph = vx1 - vx0, vy1 - vy0
        self._drawn = (vx0 - pw, vy0 - ph, vx1 + pw, vy1 + ph)
        self._draw_tree(self.index[self.cur])
        self.zoom_var.set(f"縮放 {int(self.scale * 100)}%")

    def _hit(self, x0, y0, x1, y1):
        d = self._drawn
        return x0 < d[2] and x1 > d[0] and y0 < d[3] and y1 > d[1]

    def _draw_tree(self, n):
        if not self._hit(n["_bx"] - 20, n["_by"] - 20, n["_bx"] + n["_w"] + 20, n["_by"] + n["_h"] + 20):
            return
        self._draw_node(n)
        lw = max(1, round(2 * self.scale))
        curved = self.scale >= TL.LOD_NO_ROUND
        for pts, r in n["_lines"]:
            if curved and r > 0:
                pts = TL._round_poly(pts, r)
            flat = []
            for x, y in pts:
                flat += (self._tx(x), self._tx(y))
            self.canvas.create_line(*flat, fill=TL.LINE_COLOR, width=lw, capstyle="round", joinstyle="round")
        for k in n["_kids"]:
            self._draw_tree(k)

    def _draw_node(self, n):
        s, c = self.scale, self.canvas
        is_file = n.get("is_file")
        bad_file = is_file and n["info"]["unsafe"]
        if is_file and s < TL.LOD_NO_FILES and not (bad_file or n.get("_alert")):
            return                                      # 縮很小時危險檔案仍要畫出來
        x, y, w = n["_x"], n["_y"], n["_dw"]
        if not self._hit(x - w / 2, y - TL.NODE_H / 2, x + w / 2, y + TL.NODE_H / 2):
            return
        x1, y1, x2, y2 = (self._tx(x - w / 2), self._tx(y - TL.NODE_H / 2),
                          self._tx(x + w / 2), self._tx(y + TL.NODE_H / 2))
        if n["path"] == self.sel:
            outline, ow = SELECT_OUTLINE, 2
        elif n.get("_alert"):
            outline, ow = ALERT_OUTLINE, 3
        elif not is_file and n.get("_bad"):
            outline, ow = DANGER_COLOR, 2
        else:
            outline, ow = "", 1
        if s >= TL.LOD_NO_ROUND:
            item = TL.rounded_rect(c, x1, y1, x2, y2, 6 * s, fill=n["color"], outline=outline,
                                   width=ow, tags=("node",))
        else:
            item = c.create_rectangle(x1, y1, x2, y2, fill=n["color"], outline=outline,
                                      width=ow, tags=("node",))
        self.item_node[item] = n
        fsize = round(TL.BASE_FONT * s)
        if fsize >= 5:
            t = c.create_text(self._tx(x), self._tx(y), text=n["_label"], font=(TL.FONT_FAMILY, fsize),
                              fill="white" if bad_file else "#333", tags=("node",))
            self.item_node[t] = n

    def _schedule_redraw(self, ms=120):
        if self._redraw_job is not None:
            self.after_cancel(self._redraw_job)
        self._redraw_job = self.after(ms, self._do_redraw)

    def _do_redraw(self):
        self._redraw_job = None
        self.draw()

    def _check_cull(self):
        if self.ready and self._cull_job is None and self._redraw_job is None:
            self._cull_job = self.after(80, self._cull_now)

    def _cull_now(self):
        self._cull_job = None
        vx0, vy0, vx1, vy1 = self._view_world()
        d = self._drawn
        if vx0 < d[0] or vy0 < d[1] or vx1 > d[2] or vy1 > d[3]:
            self.draw()

    # ---------- 縮放 / 平移 ----------
    def zoom_at(self, factor, ex, ey):
        if not self.ready:
            return
        self._hide_tip()
        old = self.scale
        new = max(TL.MIN_SCALE, min(TL.MAX_SCALE, old * factor))
        if abs(new - old) < 1e-9:
            return
        c, m = self.canvas, TL.MARGIN
        wx, wy = (c.canvasx(ex) - m) / old, (c.canvasy(ey) - m) / old
        self.scale = new
        c.scale("all", m, m, new / old, new / old)
        self._set_region()
        rw, rh = self._region
        c.xview_moveto(max(0, wx * new + m - ex) / rw)
        c.yview_moveto(max(0, wy * new + m - ey) / rh)
        self.zoom_var.set(f"縮放 {int(new * 100)}%")
        self._schedule_redraw(120)

    def zoom_center(self, factor):
        self.zoom_at(factor, self.canvas.winfo_width() / 2, self.canvas.winfo_height() / 2)

    def fit(self):
        if not self.ready:
            return
        self.update_idletasks()
        c = self.canvas
        w, h = self.world
        s = min((c.winfo_width() - 2 * TL.MARGIN) / max(w, 1), (c.winfo_height() - 2 * TL.MARGIN) / max(h, 1), 1.0)
        self.scale = max(TL.MIN_SCALE, s)
        self._set_region()
        c.xview_moveto(0)
        c.yview_moveto(0)
        self.draw()

    def _on_press(self, e):
        self._press, self._moved = (e.x, e.y), False
        self._hide_tip()
        self.canvas.scan_mark(e.x, e.y)

    def _on_drag(self, e):
        if abs(e.x - self._press[0]) + abs(e.y - self._press[1]) > 4:
            self._moved = True
        self.canvas.scan_dragto(e.x, e.y, gain=1)

    # ---------- 滑鼠停留 / 點擊 ----------
    def _node_under_cursor(self):
        ids = self.canvas.find_withtag("current")
        return self.item_node.get(ids[0]) if ids else None

    def _describe(self, n, full=False):
        rel = n["path"]
        ab = os.path.join(self.root_dir, rel) if rel else self.root_dir
        if n.get("is_file"):
            info = n["info"]
            out = [f"📄 {ab}", "狀態：" + ("⚠ 危險" if info["unsafe"] else "✔ 安全")]
            if info["unsafe"]:
                out.append("危險資訊：")
                out += [f"  • {r}" for r in (info.get("reasons") or ["(未提供原因)"])]
            out.append(f"大小：{fmt_size(info.get('size'))}")
            if info.get("mtime"):
                out.append("修改時間：" + time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(info["mtime"])))
            al = info.get("alerts") or []
            if al:
                out.append(f"被開啟/複製紀錄 ({len(al)} 筆)：")
                for a in reversed(al[-(50 if full else 5):]):
                    out.append(f"  [{a['t']}] {KIND_TEXT.get(a['kind'], a['kind'])}　{a.get('detail', '')}")
            return "\n".join(out)
        out = [f"📁 {ab}", f"檔案 {n['_total']} 個，⚠ 危險 {n['_bad']} 個"]
        lst = n["_badlist"]
        if not lst:
            return "\n".join(out)
        if full:
            limit = 5000
        else:                                           # 浮動視窗：盡量列出全部，但不能超出螢幕
            limit = max(12, (self.winfo_screenheight() - 260) // 20)
            cnt = {}
            for _r, reasons in lst:
                for x in (reasons or ["(未提供原因)"]):
                    cnt[x] = cnt.get(x, 0) + 1
            top = sorted(cnt.items(), key=lambda kv: -kv[1])
            out.append("危險類型：" + "、".join(f"{k} ×{v}" for k, v in top[:8]) +
                       (f"…(共 {len(top)} 種)" if len(top) > 8 else ""))
        for r, reasons in lst[:limit]:
            why = "；".join(reasons) if reasons else "(未提供原因)"
            out.append(f"⚠ {r}\n     {why}" if full else f"⚠ {r}　｜　{why}")
        if len(lst) > limit:
            out.append(f"…另有 {len(lst) - limit} 個危險檔案 (點擊節點，右側可看完整清單)")
        return "\n".join(out)

    def _place_tip(self, x_root, y_root):
        tw = self._tip
        if tw is None:
            return
        tw.update_idletasks()
        w, h = tw.winfo_reqwidth(), tw.winfo_reqheight()
        sw, sh = tw.winfo_screenwidth(), tw.winfo_screenheight()
        x, y = x_root + 16, y_root + 14
        if x + w > sw:
            x = max(0, x_root - w - 8)
        if y + h > sh:
            y = max(0, sh - h - 8)
        tw.wm_geometry(f"+{x}+{y}")

    def _on_motion(self, e):
        n = self._node_under_cursor() if self.ready else None
        if n is None:
            self._hide_tip()
            return
        if n is self._tip_node and self._tip is not None:
            self._place_tip(e.x_root, e.y_root)
            return
        self._hide_tip()
        self._tip_node = n
        tw = self._tip = tk.Toplevel(self)
        tw.wm_overrideredirect(True)
        tw.wm_attributes("-topmost", True)
        bad = (n["info"]["unsafe"] if n.get("is_file") else n["_bad"] > 0)
        tk.Label(tw, text=self._describe(n), justify="left", anchor="w", wraplength=640,
                 bg="#fff1f0" if bad else "#f8fafc", fg="#222", relief="solid", bd=1,
                 padx=8, pady=6, font=(TL.FONT_FAMILY, 10)).pack()
        self._place_tip(e.x_root, e.y_root)

    def _hide_tip(self):
        if self._tip is not None:
            self._tip.destroy()
        self._tip, self._tip_node = None, None

    def _set_detail(self, text):
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", text)
        self.detail.configure(state="disabled")

    def _on_release(self, _):
        if self._moved or not self.ready:
            return
        n = self._node_under_cursor()
        if n is None:
            return
        self._hide_tip()
        self.sel = n["path"]
        self._set_detail(self._describe(n, full=True))
        if not n.get("is_file") and n["path"] != self.cur and n.get("children"):
            self._show(n["path"])                      # 點資料夾 = 進入
        else:
            self.draw()

    def _on_double(self, _):
        n = self._node_under_cursor()
        if n is not None and n.get("is_file"):
            try:
                os.startfile(os.path.join(self.root_dir, n["path"]))
            except Exception as ex:                    # noqa: BLE001
                messagebox.showerror("開啟失敗", str(ex))

    # ---------- 警告 ----------
    def _check_clipboard(self):
        seq = _clip_seq()
        if seq is None or seq == self._clip_seq:
            return
        self._clip_seq = seq
        try:
            import core
            kind, content = core.get_clipboard_content()
        except Exception:                              # noqa: BLE001
            return
        if kind == "FILES":
            for src in self.watcher.match_paths(content)[:20]:
                self.watcher.emit("copied", src, "已複製到剪貼簿")

    def _pump(self):
        try:
            if self.scanning or not self.monitor.get():
                while not self.alert_q.empty():
                    self.alert_q.get_nowait()          # 掃描中 / 沒開監控：丟掉，不警告
            elif not self._dialog and self.root_dir:
                self._check_clipboard()
                items = []
                while True:
                    try:
                        items.append(self.alert_q.get_nowait())
                    except queue.Empty:
                        break
                if items:
                    self._handle_alerts(items)
        finally:
            self.after(400, self._pump)

    def _handle_alerts(self, items):
        lines = []
        for kind, src, detail in items:
            rel = os.path.relpath(src, self.root_dir)
            self.store.add_alert(self.root_dir, rel, {"t": time.strftime("%Y-%m-%d %H:%M:%S"),
                                                      "kind": kind, "detail": detail})
            node = self.index.get(rel)
            if node is not None:
                node["_alert"] = True                  # info 與記錄是同一個物件，alerts 已由 store 加入
            if len(lines) < 10:
                lines.append(f"• {KIND_TEXT.get(kind, kind)}：{rel}\n    {detail}")
            print(f"[警告] 危險檔案{KIND_TEXT.get(kind, kind)}：{src}　{detail}")
        if len(items) > 10:
            lines.append(f"…另有 {len(items) - 10} 筆")
        self.draw()
        self._dialog = True
        try:
            messagebox.showwarning("危險檔案警告", "\n".join(lines), parent=self.winfo_toplevel())
        finally:
            self._dialog = False


# =====================================================================
# 單獨測試： python scan_tree.py D:\某資料夾   (檔名含 secret/password/密/身分證 的視為危險)
# =====================================================================
if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
    win = tk.Tk()
    win.title("掃描樹狀圖 (示範)")
    win.geometry("1300x740")

    def demo_scan():
        view.begin_scan()
        res = []
        for dp, _dirs, fs in os.walk(target):
            for f in fs:
                bad = any(k in f.lower() for k in ("secret", "password", "密", "身分證"))
                res.append({"path": os.path.join(dp, f), "unsafe": bad,
                            "reasons": ["檔名含敏感關鍵字"] if bad else []})
        view.set_results(target, res)

    ttk.Button(win, text=f"示範掃描：{target}", command=demo_scan).pack(anchor="w", padx=6, pady=4)
    view = ScanTreeView(win)
    view.pack(fill="both", expand=True)
    win.protocol("WM_DELETE_WINDOW", lambda: (view.close(), win.destroy()))
    win.mainloop()
