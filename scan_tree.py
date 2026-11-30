"""
scan_tree.py - 資料夾掃描結果樹狀圖 (永久記錄 + 危險檔案警告)
====================================================
功能
  1. 掃描完後以「資料夾分支圖」顯示整棵樹 (排版沿用 tree_layout.py = 你的第一份分支圖程式)
  2. 掃描結果 (樹狀圖 + 每個檔案的 PII 危險原因) 永久存檔到 presidio/fake/scan_records.json，開啟程式自動載入
  3. 危險檔案換色 (紅色)；含危險檔案的資料夾以紅框 + ⚠數量標示
  4. 滑鼠停在節點上 -> 浮動視窗顯示該節點所有危險資訊 (資料夾 = 底下全部危險檔案)
  5. 點資料夾 = 進入該資料夾 (只顯示它的子樹，可按「上一層」)；點檔案 = 左側顯示詳細資訊：
     圖片 -> 左側上下對照「修改前 (原檔) / 修改後 (遮蔽後)」；文字檔 -> 直接開啟 (危險檔案會跳警告)；雙擊 = 用預設程式開啟
  6. 之後若危險檔案被「開啟」或「複製」 -> 跳警告訊息 (並寫進記錄，節點外框變橘色)
     * 掃描期間 / 掃描剛結束 3 秒內，即使掃到危險檔案也不跳警告 (只有換色)
偵測方式 (Windows 的 watchdog 看不到「開啟」，所以多管齊下)
  - 從檔案總管開啟 : 每秒看「最近使用的項目」(Recent) 資料夾，危險檔案的捷徑被建立/更新就警告
                    (在檔案總管雙擊、用「開啟檔案」對話框開啟，Windows 都會留下捷徑)
  - 複製到剪貼簿 : 每 0.4 秒看剪貼簿序號，是檔案時比對危險清單 (含資料夾內的危險檔案)
  - 複製到別處   : watchdog 看到新檔案，大小+檔名 (或大小+修改時間) 與危險檔案相同
  - 被程式開啟   : psutil 每 2 秒查哪個程式握著危險檔案的 handle (需 pip install psutil)
  - 移動/改名/修改/刪除 : watchdog，預設不警告 (改 ALERT_KINDS 即可)
需要：pip install watchdog psutil pillow (pillow 用來顯示修改前後圖片)
"""
import ctypes
import json
import os
import queue
import shutil
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, scrolledtext, font as tkfont

import tree_layout as TL            # 第一份程式 (資料夾分支圖) 存成 tree_layout.py，只用它的排版與繪圖函式

try:
    from PIL import Image, ImageTk
    _HAS_PIL = True
except ImportError:                  # 沒裝 pillow 就無法顯示圖片對照
    Image = ImageTk = None
    _HAS_PIL = False

try:
    from watchdog.observers import Observer
    from watchdog.events import FileSystemEventHandler
except ImportError:                  # 沒裝 watchdog 就只剩剪貼簿 / psutil 偵測
    Observer = None
    FileSystemEventHandler = object

# ---- 樹狀圖方框放大 (UI_SCALE=1.0 為原本大小；tree_layout 的尺寸常數是呼叫時才讀，所以在這裡整體放大即可) ----
UI_SCALE = 1.0                       # 方框尺寸已直接放大在 tree_layout.py；想再放大就調這個倍率 (例如 1.3)
FIT_MAX_SCALE = 2.2                  # 「適合視窗」最多放大到幾倍 (原本上限是 1.0，樹小時會留一大片空白)
if not getattr(TL, "_enlarged", False):
    for _name in ("NODE_H", "MIN_W", "PAD_X", "H_GAP", "V_GAP", "GR", "SP", "IN_GAP", "CURVE_R"):
        setattr(TL, _name, round(getattr(TL, _name) * UI_SCALE))
    TL.BASE_FONT = round(TL.BASE_FONT * UI_SCALE)
    TL._enlarged = True

IMG_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff"}
TEXT_EXTS = {".txt", ".md", ".csv", ".tsv", ".log", ".json", ".xml", ".html", ".htm", ".ini", ".cfg",
             ".yaml", ".yml", ".py", ".js", ".sql", ".bat", ".conf", ".properties"}


def _is_text(path):
    """文字檔判斷：已知副檔名直接算；未知副檔名就看前 4KB 有沒有 NUL 且能解成 utf-8 / big5"""
    ext = os.path.splitext(path)[1].lower()
    if ext in TEXT_EXTS:
        return True
    if ext in IMG_EXTS:
        return False
    try:
        with open(path, "rb") as f:
            b = f.read(4096)
    except OSError:
        return False
    if not b or b"\0" in b:
        return False
    for enc in ("utf-8", "cp950"):
        for cut in range(4):                         # 讀到一半的多位元組字元不算錯
            try:
                b[:len(b) - cut].decode(enc)
                return True
            except UnicodeDecodeError:
                continue
    return False


_TL_DEFAULT = (TL.PREFS, TL.L_STEPS, TL.LEAF_STEPS, TL.K_KEEP, TL.ROOT_KEEP)
TIP_DELAY = 150                      # 滑鼠在節點上停多久 (毫秒) 才顯示浮動視窗，掠過不顯示 (避免一直建立/銷毀視窗)
POLL_OPEN_SEC = 4.0                  # psutil 檢查「被開啟」的間隔 (秒)；越小越即時但越吃 CPU
MAX_ROUND_NODES = 700                # 一次重畫最多畫幾個圓角節點，超過改畫直角 (圓角多邊形很慢)

def _fake_dir():
    """樹狀圖與 PII 記錄的存放資料夾：<專案>/presidio/fake (本檔若本來就在 presidio 資料夾裡，就用同層的 fake)"""
    base = os.path.dirname(os.path.abspath(__file__))
    if os.path.basename(base).lower() != "presidio":
        base = os.path.join(base, "presidio")
    return os.path.join(base, "fake")


FAKE_DIR = _fake_dir()
RECORD_FILE = os.path.join(FAKE_DIR, "scan_records.json")
_OLD_RECORD_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "scan_records.json")   # 舊位置：第一次會搬過來

DANGER_COLOR = "#e5484d"             # 危險檔案底色
ALERT_OUTLINE = "#ff9f1c"            # 曾被開啟/複製過的檔案外框
SELECT_OUTLINE = "#1f2937"
ALERT_KINDS = {"opened", "copied"}   # 要跳警告的事件；想加 "moved" / "modified" / "deleted" 自己加
EXTRA_WATCH_DIRS = []                # 額外監控的資料夾 (例如備份資料夾，用來抓檔案被複製過去)；r"D:\H\Backup_PNG"
IGNORE_PROCS = {"system", "searchindexer.exe", "msmpeng.exe", "searchprotocolhost.exe"}  # 索引 / 防毒不算「被開啟」
KIND_TEXT = {"opened": "被開啟", "copied": "被複製", "moved": "被移動/改名",
             "modified": "被修改", "deleted": "被刪除"}
GRACE_AFTER_SCAN = 3.0               # 掃描結束後幾秒內不警告
RECENT_DIR = os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows", "Recent")   # 檔案總管開啟檔案時 Windows 會在這裡留捷徑
RECENT_POLL_SEC = 1.0                # 檢查「最近使用的項目」的間隔 (秒)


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
        if path == RECORD_FILE and not os.path.exists(path) and os.path.exists(_OLD_RECORD_FILE):
            try:                                    # 舊版存在程式旁邊：第一次自動搬到 presidio/fake
                os.makedirs(os.path.dirname(path), exist_ok=True)
                shutil.copyfile(_OLD_RECORD_FILE, path)
            except OSError:
                pass
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            if isinstance(d, dict):
                self.data.update(d)
        except (OSError, ValueError):
            pass

    def _flush(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def save_scan(self, root, results, dest=None):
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
                                     "dest": os.path.abspath(dest) if dest else None,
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
def _lnk_target(path):
    """解析 Windows 捷徑 (.lnk) 的目標路徑 (純 Python，不需 pywin32)；失敗回傳 None。"""
    try:
        with open(path, "rb") as f:
            b = f.read()
        if len(b) < 0x4C or b[:4] != b"L\x00\x00\x00":
            return None
        flags = struct.unpack_from("<I", b, 0x14)[0]
        off = 0x4C
        if flags & 0x1:                                    # HasLinkTargetIDList：跳過
            off += 2 + struct.unpack_from("<H", b, off)[0]
        if not flags & 0x2:                                # 沒有 LinkInfo：讀不到路徑
            return None
        base = off
        _size, hdr, lflags, _vol, local_off, _net, suffix_off = struct.unpack_from("<7I", b, base)
        if not lflags & 0x1:
            return None

        def u16(o):
            i = o
            while i + 1 < len(b) and b[i:i + 2] != b"\x00\x00":
                i += 2
            return b[o:i].decode("utf-16-le", "replace")

        def ansi(o):
            i = b.find(b"\x00", o)
            return b[o:i if i >= 0 else len(b)].decode("mbcs" if sys.platform == "win32" else "utf-8", "replace")

        if hdr >= 0x24:                                    # 有 Unicode 路徑 (中文資料夾名稱才不會變問號)
            local_u, suffix_u = struct.unpack_from("<2I", b, base + 0x1C)
            if local_u:
                return u16(base + local_u) + (u16(base + suffix_u) if suffix_u else "")
        return ansi(base + local_off) + (ansi(base + suffix_off) if suffix_off else "")
    except (OSError, struct.error):
        return None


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
        self.names = {}                             # 小寫檔名 -> [危險檔案路徑]，用來快速比對「最近使用的項目」
        self.observer = None
        self.paused = False
        self.paused_until = 0.0
        self._last = {}
        self._stop = threading.Event()

    def set_targets(self, root, files):
        self.root = root
        self.danger, self.sig_name, self.sig_time, self.names = {}, {}, {}, {}
        for rel, info in files.items():
            if not info.get("unsafe"):
                continue
            ap = os.path.join(root, rel)
            self.danger[_key(ap)] = ap
            self.names.setdefault(os.path.basename(rel).lower(), []).append(ap)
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

    def check_recent(self, lnk):
        """「最近使用的項目」裡的捷徑被建立 / 更新 = 檔案剛被開啟 (檔案總管雙擊、開啟檔案對話框)"""
        cands = self.names.get(os.path.basename(lnk)[:-4].lower())   # 捷徑檔名 = 原檔名 + .lnk
        if not cands:
            return
        target = _lnk_target(lnk)
        if target:
            src = self.danger.get(_key(target))
        else:                                       # 解析不出目標：同檔名只有一個危險檔案時才採信
            src = cands[0] if len(cands) == 1 else None
        if src:
            self.emit("opened", src, "從檔案總管 / 開啟檔案對話框開啟 (最近使用的項目)")

    def _poll_recent(self, stop):
        def snap():
            out = {}
            try:
                with os.scandir(RECENT_DIR) as it:
                    for e in it:
                        if e.name.lower().endswith(".lnk"):
                            try:
                                out[e.name] = e.stat().st_mtime_ns
                            except OSError:
                                pass
            except OSError:
                pass
            return out

        seen = snap()                                # 先記下現況，啟動前已存在的不算
        while not stop.wait(RECENT_POLL_SEC):
            cur = snap()
            if self.active() and self.danger:
                for name, m in cur.items():
                    if seen.get(name) != m:
                        self.check_recent(os.path.join(RECENT_DIR, name))
            seen = cur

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
        if os.path.isdir(RECENT_DIR):                # 檔案總管開啟：不需要 watchdog / psutil
            threading.Thread(target=self._poll_recent, args=(self._stop,), daemon=True).start()

    def stop(self):
        self._stop.set()
        obs, self.observer = self.observer, None
        if obs is not None:                         # 收尾放到背景執行緒：join 最多等 2 秒，不能卡住畫面
            def _kill():
                try:
                    obs.stop()
                    obs.join(timeout=2)
                except Exception:                   # noqa: BLE001
                    pass
            threading.Thread(target=_kill, daemon=True).start()

    def _poll_open(self, stop):
        import psutil
        me = os.getpid()
        denied = set()                              # 沒權限讀的程序 (多半是系統程序) 記起來，之後不再浪費時間
        while not stop.wait(POLL_OPEN_SEC):
            if not self.active() or not self.danger:
                continue
            for p in psutil.process_iter(["pid", "name"]):
                if stop.is_set():
                    return
                pid = p.info["pid"]
                if pid == me or pid in denied or (p.info["name"] or "").lower() in IGNORE_PROCS:
                    continue
                try:
                    files = p.open_files()
                except (psutil.AccessDenied, psutil.ZombieProcess):
                    denied.add(pid)
                    continue
                except (psutil.Error, OSError):
                    continue
                for f in files:
                    s = self.danger.get(os.path.normcase(f.path))
                    if s:
                        self.emit("opened", s, f"被程式開啟：{p.info['name']} (PID {pid})")
                time.sleep(0.003)                   # 每個程序之間讓出一下，畫面才不會被拖住
            if len(denied) > 5000:
                denied.clear()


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
        self.font_b = tkfont.Font(family=TL.FONT_FAMILY, size=TL.BASE_FONT, weight="bold")   # 資料夾用粗體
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
        self._tip_job, self._tip_pos, self._tip_size, self._n_draw = None, (0, 0), (0, 0), 0
        self.scanning, self._dialog = False, False
        self.dest_dir = None                    # 遮蔽後的資料夾 (沒產生檔案時為 None)
        self._pv, self._pv_tk, self._pv_gen, self._pv_job = {}, {}, 0, None
        self._last_open = ("", 0.0)
        try:                                    # 背景執行緒 (排版 / psutil) 吃 CPU 時，讓畫面執行緒更快拿回執行權
            sys.setswitchinterval(0.001)
        except Exception:                       # noqa: BLE001
            pass
        self.alert_q = queue.Queue()
        self.watcher = DangerWatcher(lambda k, s, d: self.alert_q.put((k, s, d)))
        self.monitor = tk.BooleanVar(value=True)
        self._clip_seq = _clip_seq()
        self._build_ui()
        self.after(50, self.load)               # 開啟程式就載入上次的樹狀圖與 PII 記錄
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

        # 左：點選節點後的內容 (圖片 = 修改前/後對照；其他 = 文字資訊)
        left = ttk.Frame(pw, width=460)
        left.pack_propagate(False)
        self.crumb_var = tk.StringVar()
        ttk.Label(left, textvariable=self.crumb_var, wraplength=440).pack(side="top", anchor="w", padx=6, pady=6)
        self.detail = scrolledtext.ScrolledText(left, width=44, height=9, wrap="word", state="disabled",
                                                font=(TL.FONT_FAMILY, 10))
        self.detail.pack(side="bottom", fill="both", expand=True, padx=6, pady=(0, 6))
        self.img_frame = ttk.Frame(left)
        self.img_frame.columnconfigure(0, weight=1)
        self.img_frame.rowconfigure(1, weight=1, uniform="pv")
        self.img_frame.rowconfigure(3, weight=1, uniform="pv")
        ttk.Label(self.img_frame, text="修改前 (原檔)", font=(TL.FONT_FAMILY, 10, "bold")).grid(row=0, column=0, sticky="w")
        self.pv_b = tk.Canvas(self.img_frame, bg="#f3f4f6", height=120, highlightthickness=1, highlightbackground="#d1d5db")
        self.pv_b.grid(row=1, column=0, sticky="nsew", pady=(0, 6))
        ttk.Label(self.img_frame, text="修改後 (遮蔽後)", font=(TL.FONT_FAMILY, 10, "bold")).grid(row=2, column=0, sticky="w")
        self.pv_a = tk.Canvas(self.img_frame, bg="#f3f4f6", height=120, highlightthickness=1, highlightbackground="#d1d5db")
        self.pv_a.grid(row=3, column=0, sticky="nsew")
        for cv in (self.pv_b, self.pv_a):
            cv.bind("<Configure>", lambda e: self._schedule_preview())
        pw.add(left, weight=1)

        # 右：樹狀圖
        right = ttk.Frame(pw)
        c = self.canvas = tk.Canvas(right, bg="#f8fafc", highlightthickness=0)
        hs = ttk.Scrollbar(right, orient="horizontal", command=c.xview)
        vs = ttk.Scrollbar(right, orient="vertical", command=c.yview)
        c.configure(xscrollcommand=lambda a, b: (hs.set(a, b), self._check_cull()),
                    yscrollcommand=lambda a, b: (vs.set(a, b), self._check_cull()))
        hs.pack(side="bottom", fill="x")
        vs.pack(side="right", fill="y")
        c.pack(fill="both", expand=True)
        pw.add(right, weight=5)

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

    def set_results(self, root, results, dest=None):
        """掃描完成：存檔 -> 顯示。有危險檔案只換色，不跳警告。"""
        root = os.path.abspath(root)
        try:
            self.store.save_scan(root, results, dest)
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
        self.dest_dir = rec.get("dest")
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
        bold = not n.get("is_file")
        w = self._wcache.get((label, bold))
        if w is None:
            f = self.font_b if bold else self.font
            w = self._wcache[(label, bold)] = max(TL.MIN_W, f.measure(label) + TL.PAD_X * 2)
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

        total = node.get("_total", 0)

        def work():
            with self._layout_lock:
                try:
                    if total > 3000:                 # 檔案很多：少試幾種形狀，排版快很多 (形狀略不精細)
                        TL.PREFS, TL.L_STEPS, TL.LEAF_STEPS, TL.K_KEEP, TL.ROOT_KEEP = (2.2,), 10, 8, 8, 30
                    elif total > 1000:
                        TL.PREFS, TL.L_STEPS, TL.LEAF_STEPS, TL.K_KEEP, TL.ROOT_KEEP = (1.4, 4.0), 16, 10, 12, 50
                    else:
                        TL.PREFS, TL.L_STEPS, TL.LEAF_STEPS, TL.K_KEEP, TL.ROOT_KEEP = _TL_DEFAULT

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
        self._n_draw = 0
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
        curved = self.scale >= TL.LOD_NO_ROUND and self._n_draw < MAX_ROUND_NODES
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
            outline, ow = SELECT_OUTLINE, 3
        elif n.get("_alert"):
            outline, ow = ALERT_OUTLINE, 3
        elif not is_file and n.get("_bad"):
            outline, ow = DANGER_COLOR, 3
        else:
            outline, ow = TL.shade(n["color"], 0.8), 1          # 外框用底色加深，邊緣比較俐落
        self._n_draw += 1
        rounded = s >= TL.LOD_NO_ROUND and self._n_draw <= MAX_ROUND_NODES
        if rounded and not is_file and s >= 0.5:                 # 資料夾加一層淡淡的陰影 (沒有 node 標籤，不會被點到)
            TL.rounded_rect(c, x1 + 2, y1 + 3, x2 + 2, y2 + 3, TL.CURVE_R * s, fill="#e2e8f0", outline="")
        if rounded:
            item = TL.rounded_rect(c, x1, y1, x2, y2, TL.CURVE_R * s, fill=n["color"], outline=outline,
                                   width=ow, tags=("node",))
        else:
            item = c.create_rectangle(x1, y1, x2, y2, fill=n["color"], outline=outline,
                                      width=ow, tags=("node",))
        self.item_node[item] = n
        fsize = round(TL.BASE_FONT * s)
        if fsize >= 5:
            font = (TL.FONT_FAMILY, fsize) if is_file else (TL.FONT_FAMILY, fsize, "bold")
            t = c.create_text(self._tx(x), self._tx(y), text=n["_label"], font=font,
                              fill="white" if bad_file else "#1f2937", tags=("node",))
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
        s = min((c.winfo_width() - 2 * TL.MARGIN) / max(w, 1), (c.winfo_height() - 2 * TL.MARGIN) / max(h, 1), FIT_MAX_SCALE)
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
            out.append(f"…另有 {len(lst) - limit} 個危險檔案 (點擊節點，左側可看完整清單)")
        return "\n".join(out)

    def _place_tip(self, x_root, y_root, measure=False):
        tw = self._tip
        if tw is None:
            return
        if measure:                             # 只在剛建立時量一次大小；之後移動只算座標，不重排版
            tw.update_idletasks()
            self._tip_size = (tw.winfo_reqwidth(), tw.winfo_reqheight())
        w, h = self._tip_size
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
        if n is self._tip_node:
            self._tip_pos = (e.x_root, e.y_root)
            if self._tip is not None:
                self._place_tip(e.x_root, e.y_root)
            return
        self._hide_tip()
        self._tip_node = n
        self._tip_pos = (e.x_root, e.y_root)
        self._tip_job = self.after(TIP_DELAY, self._show_tip)     # 停一下才顯示

    def _show_tip(self):
        self._tip_job = None
        n = self._tip_node
        if n is None or not self.ready:
            return
        tw = self._tip = tk.Toplevel(self)
        tw.wm_overrideredirect(True)
        tw.wm_attributes("-topmost", True)
        bad = (n["info"]["unsafe"] if n.get("is_file") else n["_bad"] > 0)
        tk.Label(tw, text=self._describe(n), justify="left", anchor="w", wraplength=640,
                 bg="#fff1f0" if bad else "#f8fafc", fg="#222", relief="solid", bd=1,
                 padx=8, pady=6, font=(TL.FONT_FAMILY, 10)).pack()
        self._place_tip(*self._tip_pos, measure=True)

    def _hide_tip(self):
        if self._tip_job is not None:
            self.after_cancel(self._tip_job)
            self._tip_job = None
        if self._tip is not None:
            self._tip.destroy()
        self._tip, self._tip_node = None, None

    def _set_detail(self, text):
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", text)
        self.detail.configure(state="disabled")

    def _show_images(self, on):
        """左側：on=True 顯示上下對照的圖片區 (文字資訊縮到下方)；False 則文字資訊佔滿"""
        if on:
            self.detail.pack_configure(expand=False, fill="x")
            self.detail.configure(height=7)
            self.img_frame.pack(side="top", fill="both", expand=True, padx=6, pady=(0, 6))
        else:
            self._pv_gen += 1                       # 作廢還在載入的圖片
            self.img_frame.pack_forget()
            self.detail.pack_configure(expand=True, fill="both")
            self.detail.configure(height=9)

    def _on_release(self, _):
        if self._moved or not self.ready:
            return
        n = self._node_under_cursor()
        if n is None:
            return
        self._hide_tip()
        self.sel = n["path"]
        self._set_detail(self._describe(n, full=True))
        if n.get("is_file"):
            self._on_file_click(n)
            self.draw()
            return
        self._show_images(False)
        if n["path"] != self.cur and n.get("children"):
            self._show(n["path"])                      # 點資料夾 = 進入
        else:
            self.draw()

    def _on_file_click(self, n):
        ab = os.path.join(self.root_dir, n["path"])
        ext = os.path.splitext(ab)[1].lower()
        self._mute(ab)
        if ext in IMG_EXTS:                            # 圖片：左側上下對照 修改前 / 修改後
            self._show_images(True)
            self._load_preview(n)
            return
        self._show_images(False)
        if _is_text(ab):                               # 文字檔：直接開啟 (危險檔案會跳警告)
            self._open_file(n)

    def _on_double(self, _):
        n = self._node_under_cursor()
        if n is not None and n.get("is_file"):
            self._open_file(n)

    def _mute(self, path):
        """本程式自己讀檔 (預覽圖片、判斷是不是文字檔) 不算「被開啟」：讓這個檔案暫時不觸發警告"""
        self.watcher._last[("opened", _key(path))] = time.time()

    def _open_file(self, n):
        """用預設程式開啟檔案；若是危險檔案，開啟後跳警告 (並寫進記錄、節點外框變橘色)"""
        ab = os.path.join(self.root_dir, n["path"])
        now = time.time()
        if self._last_open[0] == ab and now - self._last_open[1] < 1.5:
            return                                      # 雙擊會連送兩次放開事件，只開一次
        self._last_open = (ab, now)
        try:
            if hasattr(os, "startfile"):
                os.startfile(ab)
            else:
                subprocess.Popen(["xdg-open", ab])
        except Exception as ex:                        # noqa: BLE001
            messagebox.showerror("開啟失敗", str(ex))
            return
        if n["info"]["unsafe"] and not self.scanning:
            self.watcher._last[("opened", _key(ab))] = now      # 避免 psutil 又對同一次開啟重複警告
            self.after(300, lambda: self._warn_opened(ab))

    def _warn_opened(self, ab):
        if self._dialog or not self.root_dir:
            return
        self._handle_alerts([("opened", ab, "從樹狀圖點擊開啟")])

    # ---------- 修改前 / 修改後 圖片 ----------
    @staticmethod
    def _read_image(path, missing):
        try:
            if not os.path.isfile(path):
                return missing
            im = Image.open(path)
            try:
                im.draft("RGB", (1800, 1800))          # JPEG 先縮小再解碼，大圖快很多
            except Exception:                          # noqa: BLE001
                pass
            im.thumbnail((1800, 1800))
            return im if im.mode in ("RGB", "RGBA") else im.convert("RGBA" if "A" in im.mode else "RGB")
        except Exception as ex:                        # noqa: BLE001
            return f"無法讀取圖片：{ex}"

    def _load_preview(self, n):
        rel = n["path"]
        if not _HAS_PIL:
            self._pv = {"b": "需要安裝 pillow 才能顯示圖片\n(pip install pillow)", "a": ""}
            self._render_preview()
            return
        ab = os.path.join(self.root_dir, rel)
        mk = os.path.join(self.dest_dir, rel) if self.dest_dir else None
        self._mute(ab)
        self._pv_gen += 1
        gen = self._pv_gen
        self._pv = {"b": "載入中…", "a": "載入中…"}
        self._render_preview()
        box = {}

        def work():
            box["b"] = self._read_image(ab, "找不到原檔")
            if not mk:
                box["a"] = "未產生遮蔽後的檔案\n(掃描時沒有勾選「產生遮蔽後的檔案」)"
            else:
                box["a"] = self._read_image(mk, "找不到遮蔽後的檔案\n" + mk)

        th = threading.Thread(target=work, daemon=True)
        th.start()

        def poll():
            if th.is_alive():
                self.after(50, poll)
                return
            if gen != self._pv_gen:                    # 已經點了別的節點
                return
            self._pv = box
            self._render_preview()

        self.after(50, poll)

    def _schedule_preview(self):
        if self._pv_job is not None:
            self.after_cancel(self._pv_job)
        self._pv_job = self.after(80, self._render_preview)

    def _render_preview(self):
        self._pv_job = None
        for key, cv in (("b", self.pv_b), ("a", self.pv_a)):
            cv.delete("all")
            w, h = cv.winfo_width(), cv.winfo_height()
            if w < 24 or h < 24:
                continue
            v = self._pv.get(key)
            if v is None or isinstance(v, str):
                self._pv_tk[key] = None
                cv.create_text(w / 2, h / 2, text=v or "", width=w - 24, fill="#6b7280",
                               font=(TL.FONT_FAMILY, 10), justify="center")
                continue
            r = min((w - 4) / v.width, (h - 4) / v.height, 2.0)        # 依面板大小縮放 (小圖最多放大 2 倍)
            size = (max(1, int(v.width * r)), max(1, int(v.height * r)))
            im = v if size == v.size else v.resize(size, Image.LANCZOS)
            self._pv_tk[key] = ImageTk.PhotoImage(im)                  # 要留著參照，否則不顯示
            cv.create_image(w / 2, h / 2, image=self._pv_tk[key])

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
        top = self.winfo_toplevel()
        try:                                       # 使用者在檔案總管時，視窗可能在背景或縮小：拉到最上層才看得到
            top.deiconify()
            top.lift()
            top.attributes("-topmost", True)
        except tk.TclError:
            pass
        try:
            import winsound
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        except Exception:                          # noqa: BLE001
            pass
        self._dialog = True
        try:
            messagebox.showwarning("危險檔案警告", "\n".join(lines), parent=top)
        finally:
            self._dialog = False
            try:
                top.attributes("-topmost", False)
            except tk.TclError:
                pass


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
