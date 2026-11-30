import math
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, font as tkfont

try:                                    # Windows 主控台遇到無法顯示的字元時不要報錯
    sys.stdout.reconfigure(errors="replace")
except Exception:
    pass

# ROOT = r"D:\0.perfect"      # 根目錄
ROOT = r"D:\HGame\千戀＊萬花"      # 根目錄
MAX_DEPTH = None            # 往下展開幾層 (None = 無限深度)
sys.setrecursionlimit(10000)
SHOW_FILES = True           # 預設：子節點也包含檔案 (工具列可切換)
PRINT_TREE = False           # 建好樹後先 print 出來
PRINT_MAX_LINES = 3000      # print 的行數上限 (避免巨量輸出拖慢)

LEVEL_COLORS = ["#c7d2fe", "#bfdbfe", "#a5d8f3", "#a7e3d4", "#b8e6c1"]   # 由根往深層：靛 → 藍 → 青 → 綠
FILE_COLOR = "#eef2f7"
MAX_LABEL = 28

FONT_FAMILY = "Microsoft JhengHei"
BASE_FONT = 14
# ---- 版面尺寸 ----
NODE_H = 40
MIN_W = 76
PAD_X = 14
H_GAP = 10                   # 同一列區塊之間的水平間距
V_GAP = 68                  # 標題列到第一列的垂直間距 (節點頂到節點頂)
GR = 18                     # 列與列之間的間距 (匯流線在正中間)
SP = 26                     # 子區塊相對父節點的縮排 (脊線放在縮排裡)
IN_GAP = 18                 # 資料夾名稱與它自己的檔案 (同一行) 之間的間距
CURVE_R = 12                 # 轉角圓弧半徑 (世界座標)
WORLD_PAD = 20
MARGIN = 30
LINE_COLOR = "#9aa5b4"#c3c3c3"
REORDER = True              # 依區塊高度重新排序 (空白最少)；False = 維持資料夾名稱順序
PREFS = (1.4, 2.2, 4.0)        # 每個資料夾用幾種「子區塊偏好寬高比」各排一次，留下最好的
FILL_WINDOW = 12            # 依大小重排時，列尾放不下就往後看幾個找放得下的
PREF_ASPECT = 2.0           # 子區塊盡量維持的寬高比範圍 (1/2 ~ 2)
SQUARE_TOL = 1.5            # 「接近方形」：寬高比在 1/1.5 ~ 1.5 內
LEAF_STEPS = 16             # 只有檔案的資料夾試幾種折行寬度 (形狀選擇少，不用試那麼多)
L_STEPS = 28                # 每個資料夾試幾種折行寬度
K_KEEP = 20                 # 每個資料夾最多保留幾種形狀
ROOT_KEEP = 80              # 根節點保留的形狀數
MIN_SCALE, MAX_SCALE = 0.03, 3.0
HOME_SCALE = 1.0            # 開啟/重新排版後的起始縮放 (1.0 = 100%，字看得清楚)
LOD_NO_FILES = 0.12         # 縮小到這個比例以下，不畫檔案節點
LOD_NO_ROUND = 0.30         # 縮小到這個比例以下，圓角/曲線改直角 (比較快)
INF = float("inf")


def log(msg):
    print(msg, flush=True)


# =====================================================================
# 階段 1：建立樹 (資料夾與檔案都是節點)
# =====================================================================
def build_from_disk(path, rel="", level=0, max_depth=MAX_DEPTH, _seen=None, show_files=True):
    """用 realpath 去重，避免捷徑/連接點造成無限迴圈。"""
    if _seen is None:
        _seen = set()
    _seen.add(os.path.normcase(os.path.realpath(path)))
    node = {
        "name": os.path.basename(path) or path,
        "path": rel,
        "color": LEVEL_COLORS[min(level, len(LEVEL_COLORS) - 1)],
    }
    if max_depth is None or level < max_depth:
        try:
            entries = list(os.scandir(path))
        except OSError:
            entries = []
        entries = [e for e in entries if not e.name.startswith(("$", ".", "~$"))]
        dirs = sorted((e for e in entries if e.is_dir(follow_symlinks=False)),
                      key=lambda e: e.name.lower())
        kids = []
        for e in dirs:
            real = os.path.normcase(os.path.realpath(e.path))
            if real in _seen:
                continue
            kids.append(build_from_disk(e.path, os.path.join(rel, e.name),
                                        level + 1, max_depth, _seen, show_files))
        if show_files:
            files = sorted((e for e in entries if e.is_file()), key=lambda e: e.name.lower())
            for e in files:
                kids.append({"name": e.name, "path": os.path.join(rel, e.name),
                             "color": FILE_COLOR, "is_file": True})
        if kids:
            node["children"] = kids
    return node


# =====================================================================
# 階段 2：print 樹 + 統計
# =====================================================================
def print_tree(root, max_lines=PRINT_MAX_LINES):
    count = [0]

    def rec(n, prefix):
        kids = n.get("children", [])
        for i, k in enumerate(kids):
            if count[0] >= max_lines:
                return True
            last = i == len(kids) - 1
            log(prefix + ("└─ " if last else "├─ ") + k["name"] + ("" if k.get("is_file") else "/"))
            count[0] += 1
            if rec(k, prefix + ("   " if last else "│  ")):
                return True
        return False

    log(root["name"] + "/")
    if rec(root, ""):
        log(f"... 已達列印上限 {max_lines} 行，其餘省略")


def tree_stats(root):
    st = {"folders": 1, "files": 0, "depth": 0, "fan": 0}

    def rec(n, d):
        kids = n.get("children", [])
        st["depth"] = max(st["depth"], d)
        st["fan"] = max(st["fan"], len(kids))
        for k in kids:
            if k.get("is_file"):
                st["files"] += 1
            else:
                st["folders"] += 1
                rec(k, d + 1)

    rec(root, 0)
    return st


def total_node_area(root):
    tot = 0
    stack = [root]
    while stack:
        n = stack.pop()
        tot += n["_nw"] * NODE_H
        stack.extend(n.get("children", []))
    return tot


# =====================================================================
# 階段 3：整體排版 (形狀曲線 + 逐層自適應)
#   每個資料夾保留「一整條形狀曲線」(多種 寬×高 的可行排法)，
#   父層依自己的折行寬度，替每個子區塊挑最合適的形狀 (而不是全域套同一個寬度)，
#   同一列的區塊再依列高重新挑形狀、依高度排序，把空白壓到最小。
#   連線只有水平/垂直線，轉角圓弧；每段線只畫一次，不重疊、不斜。
# =====================================================================
def _mk(node, ci):
    """排版用的項目：[節點, 形狀編號, 寬, 高]"""
    c = node["_cands"][ci]
    return [node, ci, c["w"], c["h"]]


def _set(it, ci):
    c = it[0]["_cands"][ci]
    it[1], it[2], it[3] = ci, c["w"], c["h"]


def _new_cand(w, h, inline, rows, L):
    return {"w": w, "h": h, "inline": inline, "rows": rows, "L": L,
            "e": abs(math.log(w / h)) if w > 0 and h > 0 else 0}


def _pareto(cands, keep):
    """去掉被支配的形狀 (寬較大且不比較矮)，剩下的依寬度遞增、高度遞減。太多時均勻抽樣並保留面積最小者。"""
    cands.sort(key=lambda c: (c["w"], c["h"]))
    out, best_h = [], INF
    for c in cands:
        if c["h"] < best_h - 1e-9:
            out.append(c)
            best_h = c["h"]
    if len(out) > keep:
        idx = {round(i * (len(out) - 1) / (keep - 1)) for i in range(keep)}
        idx.add(min(range(len(out)), key=lambda i: out[i]["w"] * out[i]["h"]))
        out = [out[i] for i in sorted(idx)]
    return out


def _choose_cap(cands, cap, pref=None):
    """寬度不超過 cap 的形狀中，優先選寬高比在 pref 內且面積最小者；
    沒有就選最接近方形者；都放不下就選最窄的。(避免子區塊被排成又細又長)"""
    if len(cands) == 1:
        return 0
    lim = math.log(pref or PREF_ASPECT)
    best = bi = None
    fb = fi = None
    for i, c in enumerate(cands):
        if c["w"] > cap:
            break                                   # cands 依寬度遞增，後面都放不下
        if c["e"] <= lim:
            a = c["w"] * c["h"]
            if best is None or a < best:
                best, bi = a, i
        if fb is None or c["e"] < fb:
            fb, fi = c["e"], i
    if bi is not None:
        return bi
    return fi if fi is not None else 0


def _pick_h(cands, hmax):
    """高度不超過 hmax 的形狀中最窄者 (cands 依寬遞增、高遞減)。"""
    for i, c in enumerate(cands):
        if c["h"] <= hmax + 1e-9:
            return i
    return len(cands) - 1


def _shelf(items, cap, window=1):
    """由左到右排成一列一列。window>1 時，下一個放不下會往後看 window 個找放得下的 (填滿列尾空白)。"""
    rem = items[::-1]                               # 從尾端取，pop() 是 O(1)
    rows = []
    while rem:
        it = rem.pop()
        row = [it]
        cw = it[2]
        while rem:
            lim = cap - cw - H_GAP
            k = len(rem) - 1
            if rem[k][2] <= lim:
                it = rem.pop()
                row.append(it)
                cw += H_GAP + it[2]
                continue
            hit = -1
            for d in range(1, min(window, len(rem))):
                if rem[k - d][2] <= lim:
                    hit = k - d
                    break
            if hit < 0:
                break
            it = rem.pop(hit)
            row.append(it)
            cw += H_GAP + it[2]
        rows.append(row)
    return rows


def _row_ext(row):
    t = H_GAP * (len(row) - 1)
    for it in row:
        t += it[2]
    return t


def _tighten(rows, width):
    """每一列還有多餘寬度時，把最高的區塊換成「更寬但更矮」的形狀，讓整列變矮 (用空白換高度)。"""
    for row in rows:
        slack = width - _row_ext(row)
        while slack > 0:
            hrow = max(it[3] for it in row)
            best = None
            for it in row:
                cands, j = it[0]["_cands"], it[1]
                if it[3] < hrow - 1e-9 or j + 1 >= len(cands):
                    continue
                dw = cands[j + 1]["w"] - cands[j]["w"]
                if dw <= slack and (best is None or dw < best[0]):
                    best = (dw, it)
            if best is None:
                break
            _set(best[1], best[1][1] + 1)
            slack -= best[0]


def _build_cand(n, L, reorder, pref=None):
    """折行寬度上限 L 時，節點 n 的一種排法。"""
    kids = n["children"]
    nw = n["_nw"]
    cap = L - SP
    blocks = [_mk(k, 0) for k in kids if k.get("children")]
    leaves = n.get("_leafit")
    if leaves is None:                              # 檔案項目 (寬高固定) 只建一次，之後各種 L 共用
        leaves = n["_leafit"] = [_mk(k, 0) for k in kids if not k.get("children")]
    win = FILL_WINDOW if reorder else 1
    if blocks:
        for it in blocks:
            _set(it, _choose_cap(it[0]["_cands"], cap, pref))
        if reorder:
            blocks.sort(key=lambda it: -it[3])      # 高的在前 → 同一列高度相近、空白少
        rows = _shelf(blocks + leaves, cap, win)
        # 依列高重新挑形狀：同一列內，每個區塊改用「不超過列高的最窄形狀」
        for row in rows:
            hrow = max(it[3] for it in row)
            for it in row:
                if len(it[0]["_cands"]) > 1:
                    _set(it, _pick_h(it[0]["_cands"], hrow))
        rows = _shelf([it for r in rows for it in r], cap, win)
    else:
        rows = _shelf(leaves, cap, win)
    # 資料夾自己的檔案：先塞進標題那一列 (跟在資料夾名稱後面)，標題列不再空著
    inline, head = [], nw
    if leaves:
        w0 = SP + max(_row_ext(r) for r in rows)
        take = 0
        for it in leaves:
            nh = head + (IN_GAP if take == 0 else H_GAP) + it[2]
            if nh > w0:
                break
            head, take = nh, take + 1
        if take:
            inline = leaves[:take]
            if blocks:
                ids = {id(it) for it in inline}
                rows = _shelf([it for r in rows for it in r if id(it) not in ids], cap, win)
            else:
                rows = _shelf(leaves[take:], cap, win) if take < len(leaves) else []
    g0 = V_GAP - NODE_H
    w = max(head, (SP + max(_row_ext(r) for r in rows)) if rows else 0)
    if blocks:
        _tighten(rows, w - SP)
    h = NODE_H
    if rows:
        h += g0 + sum(max(it[3] for it in r) for r in rows) + GR * (len(rows) - 1)
    return _new_cand(w, h, inline, rows, L)


def size_tree(root, reorder=True):
    def size(n, keep):
        kids = n.get("children")
        if not kids:
            n["_cands"] = [_new_cand(n["_nw"], NODE_H, [], [], 0)]
            return
        for k in kids:
            size(k, K_KEEP)
        lo = SP + max(k["_cands"][0]["w"] for k in kids)
        hi = SP + sum(k["_cands"][_choose_cap(k["_cands"], INF)]["w"] for k in kids) + H_GAP * (len(kids) - 1)
        hi = max(hi, lo)
        has_blocks = any(k.get("children") for k in kids)
        steps = L_STEPS if has_blocks else min(L_STEPS, LEAF_STEPS)
        if hi > lo * 1.01:
            r = (hi / lo) ** (1 / (steps - 1))
            Ls = [lo * r ** i for i in range(steps)]
        else:
            Ls = [lo]
        prefs = PREFS if has_blocks else (None,)            # 只有檔案的資料夾不需要多種偏好
        n["_cands"] = _pareto([_build_cand(n, L, reorder, p) for L in Ls for p in prefs], keep)
        n.pop("_leafit", None)

    size(root, ROOT_KEEP)


def place(n, ci, x0, y0):
    """依選定的形狀擺放；同時產生這個節點的連線 (世界座標折線，轉角半徑)。"""
    cand = n["_cands"][ci]
    nw = n["_nw"]
    n["_ci"] = ci
    n["_bx"], n["_by"], n["_w"], n["_h"] = x0, y0, cand["w"], cand["h"]
    n["_x"], n["_y"], n["_dw"] = x0 + nw / 2, y0 + NODE_H / 2, nw
    n["_lines"], n["_kids"] = [], []
    cy = y0 + NODE_H / 2
    inline, rows = cand["inline"], cand["rows"]
    if inline:
        x = x0 + nw + IN_GAP
        for node, j, iw, _ih in inline:
            place(node, j, x, y0)
            n["_kids"].append(node)
            x += iw + H_GAP
        n["_lines"].append(([(x0 + nw, cy), (inline[-1][0]["_x"], cy)], 0))   # 藏在檔案方塊後面的連線
    if rows:
        sx = x0 + SP / 2
        ybot = y0 + NODE_H
        g0 = V_GAP - NODE_H
        y, prev_bus, last_end = ybot + g0, ybot, ybot
        for i, row in enumerate(rows):
            gtop = g0 if i == 0 else GR
            bus = y - gtop / 2
            r = max(0, min(CURVE_R, bus - prev_bus, y - bus))
            x, xs = x0 + SP, []
            for node, j, iw, _ih in row:
                place(node, j, x, y)
                n["_kids"].append(node)
                xs.append(node["_x"])
                x += iw + H_GAP
            xl = xs[-1]
            n["_lines"].append(([(sx, bus - r), (sx, bus), (xl, bus), (xl, bus + r)], r))
            for xk in xs[:-1]:
                n["_lines"].append(([(xk, bus), (xk, y)], 0))
            if y - (bus + r) > 0.5:
                n["_lines"].append(([(xl, bus + r), (xl, y)], 0))
            last_end = bus - r
            prev_bus = bus
            y += max(it[3] for it in row) + GR
        n["_lines"].append(([(sx, ybot), (sx, last_end)], 0))                  # 脊線：只畫一次


def analyze_layout(root, square=True, reorder=True, verbose=True):
    """建立形狀曲線 → 在根的曲線上挑「接近方形且面積最小」的 → 往下擺放。"""
    t0 = time.time()
    node_area = total_node_area(root)
    size_tree(root, reorder)
    cands = root["_cands"]
    tol = math.log(SQUARE_TOL)
    for c in cands:
        c["err"] = abs(math.log(c["w"] / c["h"]))
        c["area"] = c["w"] * c["h"]
        c["density"] = node_area / c["area"]
    if square:
        ok = [c for c in cands if c["err"] <= tol]
        best = min(ok, key=lambda c: c["area"]) if ok else min(cands, key=lambda c: c["err"])
    else:
        best = min(cands, key=lambda c: c["area"])
    place(root, cands.index(best), WORLD_PAD, WORLD_PAD)
    w, h = best["w"] + 2 * WORLD_PAD, best["h"] + 2 * WORLD_PAD
    if verbose:
        log(f"[分析] 根節點共有 {len(cands)} 種可行形狀，條件：寬高比 1/{SQUARE_TOL}～{SQUARE_TOL} 內取面積最小")
        for c in sorted(cands, key=lambda c: c["area"])[:4]:
            log(f"[分析] {'→' if c is best else ' '} {c['w']:>7.0f}×{c['h']:<7.0f} 寬高比 {c['w']/c['h']:>5.2f}  密度 {c['density']*100:>5.1f}%")
        log(f"[分析] 採用 {best['w']:.0f}×{best['h']:.0f}，密度 {best['density']*100:.1f}%，耗時 {time.time()-t0:.2f}s")
    return w, h


def _round_poly(pts, r, steps=4):
    """折線的轉角改成圓弧 (二次貝茲)。線的兩端不動，所以仍然是水平/垂直線接圓角。"""
    clean = [pts[0]]
    for p in pts[1:]:
        if abs(p[0] - clean[-1][0]) > 1e-6 or abs(p[1] - clean[-1][1]) > 1e-6:
            clean.append(p)
    m = len(clean)
    if m < 3 or r <= 0:
        return clean
    out = [clean[0]]
    for i in range(1, m - 1):
        q, p, s = clean[i - 1], clean[i], clean[i + 1]
        dq = math.hypot(q[0] - p[0], q[1] - p[1])
        ds = math.hypot(s[0] - p[0], s[1] - p[1])
        rr = min(r, dq if i == 1 else dq / 2, ds if i == m - 2 else ds / 2)
        a = (p[0] + (q[0] - p[0]) * rr / dq, p[1] + (q[1] - p[1]) * rr / dq)
        b = (p[0] + (s[0] - p[0]) * rr / ds, p[1] + (s[1] - p[1]) * rr / ds)
        for j in range(steps + 1):
            t = j / steps
            u = 1 - t
            out.append((u * u * a[0] + 2 * u * t * p[0] + t * t * b[0],
                        u * u * a[1] + 2 * u * t * p[1] + t * t * b[1]))
    out.append(clean[-1])
    return out


def shade(color, f):
    """#rrggbb 乘上 f：f < 1 變深 (用來做外框)，f > 1 變淺。"""
    h = color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    if f >= 1:
        r, g, b = (round(v + (255 - v) * (f - 1)) for v in (r, g, b))
    else:
        r, g, b = (round(v * f) for v in (r, g, b))
    return f"#{r:02x}{g:02x}{b:02x}"


def rounded_rect(c, x1, y1, x2, y2, r, **kw):
    r = max(1, min(r, (y2 - y1) / 2, (x2 - x1) / 2))
    pts = [x1+r, y1, x2-r, y1, x2, y1, x2, y1+r, x2, y2-r, x2, y2,
           x2-r, y2, x1+r, y2, x1, y2, x1, y2-r, x1, y1+r, x1, y1]
    return c.create_polygon(pts, smooth=True, **kw)


# =====================================================================
# 階段 4：畫出 (只畫可視範圍、縮放時先快速預覽再延遲重畫)
# =====================================================================
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("資料夾分支圖")
        self.geometry("1300x740")

        self.measure_font = tkfont.Font(family=FONT_FAMILY, size=BASE_FONT)
        self.measure_font_b = tkfont.Font(family=FONT_FAMILY, size=BASE_FONT, weight="bold")   # 資料夾用粗體
        self.scale = 1.0
        self.sel_path = None
        self.cur_dir = None
        self.tree = None
        self._busy = False
        self._pending = None
        self._wcache = {}
        self.shapes = {}
        self.item_node = {}
        self._press = (0, 0)
        self._moved = False
        self._region = (1, 1)
        self.world = (1, 1)
        self._drawn = (0, 0, 0, 0)
        self._redraw_job = None
        self._cull_job = None
        self.show_files = tk.BooleanVar(value=SHOW_FILES)
        self.square = tk.BooleanVar(value=True)
        self.reorder = tk.BooleanVar(value=REORDER)

        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=6, pady=4)
        ttk.Button(bar, text="＋", width=3, command=lambda: self.zoom_center(1.25)).pack(side="left")
        ttk.Button(bar, text="－", width=3, command=lambda: self.zoom_center(0.8)).pack(side="left", padx=2)
        ttk.Button(bar, text="適合視窗", command=self.fit).pack(side="left", padx=2)
        ttk.Button(bar, text="重新掃描", command=self.reload).pack(side="left", padx=2)
        ttk.Checkbutton(bar, text="顯示檔案", variable=self.show_files,
                        command=self.reload).pack(side="left", padx=8)
        ttk.Checkbutton(bar, text="折成方形", variable=self.square,
                        command=self.refold).pack(side="left", padx=2)
        ttk.Checkbutton(bar, text="依大小重排", variable=self.reorder,
                        command=self.refold).pack(side="left", padx=2)
        self.zoom_var = tk.StringVar()
        ttk.Label(bar, textvariable=self.zoom_var).pack(side="left", padx=10)
        self.status_var = tk.StringVar()
        ttk.Label(bar, textvariable=self.status_var, foreground="#b45309").pack(side="left", padx=6)
        ttk.Label(bar, text="滾輪縮放　拖曳平移　點節點看內容", foreground="#777").pack(side="right")

        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True)

        left = ttk.Frame(pw)
        self.canvas = tk.Canvas(left, bg="#f8fafc", highlightthickness=0)
        hs = ttk.Scrollbar(left, orient="horizontal", command=self.canvas.xview)
        vs = ttk.Scrollbar(left, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(
            xscrollcommand=lambda a, b: (hs.set(a, b), self._check_cull()),
            yscrollcommand=lambda a, b: (vs.set(a, b), self._check_cull()))
        hs.pack(side="bottom", fill="x")
        vs.pack(side="right", fill="y")
        self.canvas.pack(fill="both", expand=True)
        pw.add(left, weight=4)

        right = ttk.Frame(pw)
        self.path_var = tk.StringVar(value="（點擊節點）")
        ttk.Label(right, textvariable=self.path_var, font=(FONT_FAMILY, 10),
                  wraplength=340).pack(anchor="w", padx=6, pady=6)
        self.lb = tk.Listbox(right, font=(FONT_FAMILY, 11), activestyle="none")
        self.lb.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        self.lb.bind("<Double-Button-1>", self.on_list_open)
        pw.add(right, weight=1)

        c = self.canvas
        c.bind("<ButtonPress-1>", self.on_press)
        c.bind("<B1-Motion>", self.on_drag)
        c.bind("<MouseWheel>", lambda e: self.zoom_at(1.1 if e.delta > 0 else 1 / 1.1, e.x, e.y))
        c.bind("<Button-4>", lambda e: self.zoom_at(1.1, e.x, e.y))
        c.bind("<Button-5>", lambda e: self.zoom_at(1 / 1.1, e.x, e.y))
        c.bind("<Configure>", lambda e: self._schedule_redraw(150))
        c.tag_bind("node", "<ButtonRelease-1>", self.on_item_release)
        c.tag_bind("node", "<Double-Button-1>", self.on_item_double)
        c.tag_bind("node", "<Enter>", lambda e: c.config(cursor="hand2"))
        c.tag_bind("node", "<Leave>", lambda e: c.config(cursor=""))

        self.after(50, self.reload)

    # ---------- 流程：建樹 → print → 分析 → 畫出 ----------
    def set_status(self, text):
        self.status_var.set(text)
        self.update_idletasks()

    # 耗時工作 (掃描磁碟、分析排版) 放在背景執行緒，視窗不會卡住
    def _run_bg(self, work, done):
        box = {}

        def target():
            try:
                box["r"] = work()
            except Exception as ex:                       # noqa: BLE001
                box["e"] = ex

        th = threading.Thread(target=target, daemon=True)
        th.start()

        def poll():
            if th.is_alive():
                self.after(80, poll)
                return
            if "e" in box:
                self._finish_busy()
                messagebox.showerror("處理失敗", str(box["e"]))
                return
            done(box["r"])

        self.after(80, poll)

    def _finish_busy(self):
        self._busy = False
        self.set_status("")
        pend, self._pending = self._pending, None
        if pend == "reload":
            self.reload()
        elif pend == "refold":
            self.refold()

    def reload(self):
        if self._busy:                                    # 正在處理中：做完再重來
            self._pending = "reload"
            return
        if not os.path.isdir(ROOT):
            messagebox.showwarning("路徑不存在", ROOT)
        self._busy = True
        self.tree = None
        self.set_status("掃描資料夾…")
        show_files = self.show_files.get()
        t0 = time.time()

        def done(tree):
            self.set_status("量測文字寬度…")
            self._assign_widths(tree)
            st = tree_stats(tree)
            log(f"[建樹] {ROOT}：資料夾 {st['folders']}、檔案 {st['files']}，最深 {st['depth']} 層，"
                f"單一資料夾最多 {st['fan']} 個子節點，耗時 {time.time()-t0:.2f}s")
            if PRINT_TREE:
                print_tree(tree)
            self._layout_async(tree)

        self._run_bg(lambda: build_from_disk(ROOT, show_files=show_files), done)

    def _layout_async(self, tree):
        self._busy = True
        self.tree = None                                  # 排版期間不畫圖，避免讀到一半的座標
        self.set_status("分析排版…")
        square, reorder = self.square.get(), self.reorder.get()

        def done(world):
            self.world = world
            self.tree = tree
            self._busy = False
            self.set_status("繪製…")
            self.home()                                   # 先放大到可讀，對準根節點
            self.set_status("")
            self._finish_busy()

        self._run_bg(lambda: analyze_layout(tree, square, reorder), done)

    def _assign_widths(self, n):
        name = n["name"]
        label = name if len(name) <= MAX_LABEL else name[:MAX_LABEL - 1] + "…"
        n["_label"] = label
        bold = not n.get("is_file")
        w = self._wcache.get((label, bold))
        if w is None:
            f = self.measure_font_b if bold else self.measure_font
            w = self._wcache[(label, bold)] = max(MIN_W, f.measure(label) + PAD_X * 2)
        n["_nw"] = w
        for k in n.get("children", ()):
            self._assign_widths(k)

    def refold(self):
        if self._busy:
            self._pending = "refold"
            return
        if self.tree is not None:
            self._layout_async(self.tree)

    # ---------- 畫圖 ----------
    def _tx(self, v):
        return v * self.scale + MARGIN

    def _set_region(self):
        c, s = self.canvas, self.scale
        rw = max(self.world[0] * s + 2 * MARGIN, c.winfo_width())
        rh = max(self.world[1] * s + 2 * MARGIN, c.winfo_height())
        self._region = (rw, rh)
        c.configure(scrollregion=(0, 0, rw, rh))

    def _view_world(self):
        c, s = self.canvas, self.scale
        return ((c.canvasx(0) - MARGIN) / s, (c.canvasy(0) - MARGIN) / s,
                (c.canvasx(c.winfo_width()) - MARGIN) / s, (c.canvasy(c.winfo_height()) - MARGIN) / s)

    def draw(self):
        if self.tree is None:
            return
        t0 = time.time()
        c, s = self.canvas, self.scale
        c.delete("all")
        self.shapes.clear()
        self.item_node.clear()
        self._set_region()
        vx0, vy0, vx1, vy1 = self._view_world()
        pw, ph = vx1 - vx0, vy1 - vy0
        self._drawn = (vx0 - pw, vy0 - ph, vx1 + pw, vy1 + ph)      # 多畫一個視窗大小，平移不用馬上重畫
        self._n_items = 0
        self._draw_tree(self.tree)
        self.zoom_var.set(f"縮放 {int(s * 100)}%")
        self._last_draw = time.time() - t0

    def _hit(self, x0, y0, x1, y1):
        d = self._drawn
        return x0 < d[2] and x1 > d[0] and y0 < d[3] and y1 > d[1]

    def _draw_tree(self, n):
        bx, by = n["_bx"], n["_by"]
        if not self._hit(bx - 20, by - 20, bx + n["_w"] + 20, by + n["_h"] + 20):
            return
        self._draw_node(n)
        c = self.canvas
        lw = max(1, round(2 * self.scale))
        curved = self.scale >= LOD_NO_ROUND
        for pts, r in n["_lines"]:
            if curved and r > 0:
                pts = _round_poly(pts, r)
            flat = []
            for x, y in pts:
                flat += (self._tx(x), self._tx(y))
            c.create_line(*flat, fill=LINE_COLOR, width=lw,
                          capstyle="round", joinstyle="round")
            self._n_items += 1
        for k in n["_kids"]:
            self._draw_tree(k)

    def _draw_node(self, n):
        s = self.scale
        if n.get("is_file") and s < LOD_NO_FILES:
            return
        x, y, w = n["_x"], n["_y"], n["_dw"]
        if not self._hit(x - w / 2, y - NODE_H / 2, x + w / 2, y + NODE_H / 2):
            return
        c = self.canvas
        sel = n["path"] == self.sel_path
        x1, y1, x2, y2 = self._tx(x - w / 2), self._tx(y - NODE_H / 2), self._tx(x + w / 2), self._tx(y + NODE_H / 2)
        outline, ow = ("#1f2937", 3) if sel else (shade(n["color"], 0.8), 1)
        if s >= LOD_NO_ROUND:
            item = rounded_rect(c, x1, y1, x2, y2, CURVE_R * s, fill=n["color"], outline=outline,
                                width=ow, tags=("node",))
        else:
            item = c.create_rectangle(x1, y1, x2, y2, fill=n["color"], outline=outline,
                                      width=ow, tags=("node",))
        self.item_node[item] = n
        self.shapes[n["path"]] = item
        self._n_items += 1
        fsize = round(BASE_FONT * s)
        if fsize >= 5:
            font = (FONT_FAMILY, fsize) if n.get("is_file") else (FONT_FAMILY, fsize, "bold")
            t = c.create_text(self._tx(x), self._tx(y), text=n["_label"],
                              font=font, fill="#1f2937", tags=("node",))
            self.item_node[t] = n
            self._n_items += 1

    def _schedule_redraw(self, ms=120):
        if self._redraw_job is not None:
            self.after_cancel(self._redraw_job)
        self._redraw_job = self.after(ms, self._do_redraw)

    def _do_redraw(self):
        self._redraw_job = None
        self.draw()

    def _check_cull(self):
        """平移/捲動後，若看到了還沒畫的範圍，就補畫。"""
        if self._cull_job is None and self._redraw_job is None:
            self._cull_job = self.after(80, self._cull_now)

    def _cull_now(self):
        self._cull_job = None
        vx0, vy0, vx1, vy1 = self._view_world()
        d = self._drawn
        if vx0 < d[0] or vy0 < d[1] or vx1 > d[2] or vy1 > d[3]:
            self.draw()

    # ---------- 縮放 / 平移 ----------
    def zoom_at(self, factor, ex, ey):
        old = self.scale
        new = max(MIN_SCALE, min(MAX_SCALE, old * factor))
        if abs(new - old) < 1e-9:
            return
        c = self.canvas
        wx = (c.canvasx(ex) - MARGIN) / old
        wy = (c.canvasy(ey) - MARGIN) / old
        self.scale = new
        f = new / old
        c.scale("all", MARGIN, MARGIN, f, f)              # 先用內建縮放做即時預覽 (很快)
        self._set_region()
        rw, rh = self._region
        c.xview_moveto(max(0, wx * new + MARGIN - ex) / rw)
        c.yview_moveto(max(0, wy * new + MARGIN - ey) / rh)
        self.zoom_var.set(f"縮放 {int(new * 100)}%")
        self._schedule_redraw(120)                        # 停手後才重畫 (字體/線寬/可視範圍)

    def zoom_center(self, factor):
        self.zoom_at(factor, self.canvas.winfo_width() / 2, self.canvas.winfo_height() / 2)

    def home(self):
        """起始畫面：用 HOME_SCALE 放大，視窗置中在根節點。"""
        if self.tree is None:
            return
        self.update_idletasks()
        c, r = self.canvas, self.tree
        self.scale = HOME_SCALE
        self._set_region()
        rw, rh = self._region
        c.xview_moveto(max(0, r["_x"] * self.scale + MARGIN - c.winfo_width() / 2) / rw)
        c.yview_moveto(max(0, r["_y"] * self.scale + MARGIN - c.winfo_height() / 2) / rh)
        self.set_status("繪製…")
        self.draw()
        self.set_status("")
        log(f"[繪製] 縮放 {self.scale*100:.0f}%，畫了 {self._n_items} 個圖形，耗時 {self._last_draw:.2f}s"
            f"（按「適合視窗」可看全圖）")

    def fit(self):
        if self.tree is None:
            return
        self.update_idletasks()
        c = self.canvas
        cw, ch = c.winfo_width(), c.winfo_height()
        w, h = self.world
        s = min((cw - 2 * MARGIN) / max(w, 1), (ch - 2 * MARGIN) / max(h, 1), 1.0)
        self.scale = max(MIN_SCALE, s)
        self._set_region()
        c.xview_moveto(0)
        c.yview_moveto(0)
        self.set_status("繪製…")
        self.draw()
        self.set_status("")
        log(f"[繪製] 縮放 {self.scale*100:.0f}%，畫了 {self._n_items} 個圖形，耗時 {self._last_draw:.2f}s")

    def on_press(self, e):
        self._press = (e.x, e.y)
        self._moved = False
        self.canvas.scan_mark(e.x, e.y)

    def on_drag(self, e):
        if abs(e.x - self._press[0]) + abs(e.y - self._press[1]) > 4:
            self._moved = True
        self.canvas.scan_dragto(e.x, e.y, gain=1)

    # ---------- 點節點 / 清單 ----------
    def _node_under_cursor(self):
        ids = self.canvas.find_withtag("current")
        return self.item_node.get(ids[0]) if ids else None

    def on_item_release(self, _):
        if self._moved:
            return
        node = self._node_under_cursor()
        if node is not None:
            self.select_node(node)

    def on_item_double(self, _):
        node = self._node_under_cursor()
        if node is not None and node.get("is_file"):
            self.open_path(os.path.normpath(os.path.join(ROOT, node["path"])))

    def select_node(self, node):
        self.sel_path = node["path"]
        self.draw()                                       # 重畫即可更新選取外框
        full = os.path.normpath(os.path.join(ROOT, node["path"])) if node["path"] else ROOT
        if node.get("is_file"):
            self.show_dir(os.path.dirname(full))
            label = "📄 " + node["name"]
            for i in range(self.lb.size()):
                if self.lb.get(i) == label:
                    self.lb.selection_set(i)
                    self.lb.see(i)
                    break
        else:
            self.show_dir(full)

    def open_path(self, full):
        try:
            os.startfile(full)
        except Exception as ex:
            messagebox.showerror("開啟失敗", str(ex))

    def show_dir(self, path):
        self.lb.delete(0, "end")
        self.cur_dir = path
        self.path_var.set(path)
        if not os.path.isdir(path):
            self.lb.insert("end", "（路徑不存在）")
            return
        if os.path.normcase(path) != os.path.normcase(ROOT):
            self.lb.insert("end", "⬆ ..")
        try:
            entries = sorted(os.scandir(path), key=lambda e: (not e.is_dir(), e.name.lower()))
        except OSError as ex:
            self.lb.insert("end", f"無法讀取: {ex}")
            return
        for e in entries:
            self.lb.insert("end", ("📁 " if e.is_dir() else "📄 ") + e.name)

    def on_list_open(self, _):
        sel = self.lb.curselection()
        if not sel or not self.cur_dir:
            return
        text = self.lb.get(sel[0])
        if text.startswith("⬆"):
            self.show_dir(os.path.dirname(self.cur_dir))
            return
        full = os.path.join(self.cur_dir, text[2:])
        if os.path.isdir(full):
            self.show_dir(full)
        elif os.path.isfile(full):
            self.open_path(full)


if __name__ == "__main__":
    App().mainloop()