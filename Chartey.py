# -*- coding: utf-8 -*-
"""
Chartey — 今日のトレードを振り返ろう（v0.2）
松井証券（新お客様サイト 株式チャートCSV / 株式注文照会CSV）特化
1分足リプレイ＆トレード振り返りツール
"""
import csv
import glob
import json
import os
import re
import sys
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

import matplotlib
matplotlib.use("QtAgg")
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle
import matplotlib.font_manager as fm

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
    QMainWindow, QPushButton, QScrollArea, QSizePolicy, QSplitter,
    QVBoxLayout, QWidget,
)

# Register Japanese fonts when available (Linux VM + Windows)
for _fp in [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    r"C:\Windows\Fonts\meiryo.ttc",
    r"C:\Windows\Fonts\YuGothM.ttc",
    r"C:\Windows\Fonts\msgothic.ttc",
]:
    if os.path.exists(_fp):
        try:
            fm.fontManager.addfont(_fp)
        except Exception:
            pass

if os.name == "nt":
    FONT_FAMILY = ["Meiryo", "Yu Gothic UI", "Yu Gothic", "Noto Sans CJK JP", "DejaVu Sans"]
    QT_FONT = "Meiryo"
else:
    FONT_FAMILY = ["Noto Sans CJK JP", "DejaVu Sans"]
    QT_FONT = "Noto Sans CJK JP"

matplotlib.rcParams["font.family"] = FONT_FAMILY
matplotlib.rcParams["axes.unicode_minus"] = False

CONFIG_PATH = Path.home() / ".chartey_config.json"

THEMES = {
    "dark": {
        "bg": "#0B1220",
        "panel": "#0F172A",
        "card": "#1E293B",
        "border": "#334155",
        "text": "#F8FAFC",
        "muted": "#94A3B8",
        "sub": "#CBD5E1",
        "accent": "#38BDF8",
        "btn": "#1E293B",
        "btn_hover": "#334155",
        "btn_active": "#2563EB",
        "chart_bg": "#0F172A",
        "grid": "#1E293B",
        "up": "#EF4444",
        "down": "#3B82F6",
        "ma5": "#FBBF24",
        "ma25": "#A78BFA",
        "vwap": "#22D3EE",
        "win_bg": "#143528",
        "win_fg": "#34D399",
        "loss_bg": "#3B181E",
        "loss_fg": "#F87171",
        "flat_bg": "#1E293B",
        "flat_fg": "#CBD5E1",
        "warn_bg": "#3B2D14",
        "warn_fg": "#FBBF24",
        "auto_bg": "#162033",
        "auto_fg": "#7DD3FC",
        "scroll_bg": "#0B1220",
    },
    "light": {
        "bg": "#F1F5F9",
        "panel": "#FFFFFF",
        "card": "#F8FAFC",
        "border": "#CBD5E1",
        "text": "#0F172A",
        "muted": "#64748B",
        "sub": "#334155",
        "accent": "#0284C7",
        "btn": "#FFFFFF",
        "btn_hover": "#E2E8F0",
        "btn_active": "#2563EB",
        "chart_bg": "#FFFFFF",
        "grid": "#E2E8F0",
        "up": "#DC2626",
        "down": "#2563EB",
        "ma5": "#D97706",
        "ma25": "#7C3AED",
        "vwap": "#0891B2",
        "win_bg": "#DCFCE7",
        "win_fg": "#15803D",
        "loss_bg": "#FEE2E2",
        "loss_fg": "#B91C1C",
        "flat_bg": "#E2E8F0",
        "flat_fg": "#334155",
        "warn_bg": "#FEF3C7",
        "warn_fg": "#B45309",
        "auto_bg": "#EFF6FF",
        "auto_fg": "#0369A1",
        "scroll_bg": "#F1F5F9",
    },
}


# ── Helpers & Normalization ──────────────────────────────────────

def normalize_code(raw: str) -> str:
    """Normalize TSE stock codes (e.g. '83060' -> '8306', '7203' -> '7203')."""
    s = str(raw).strip().replace(" ", "")
    if re.fullmatch(r"\d{5}", s) and s.endswith("0"):
        return s[:4]
    return s


def normalize_date(raw: str) -> str:
    """Normalize date strings to 'YYYY-MM-DD'."""
    s = str(raw).strip().replace("/", "-")
    m = re.match(r"^(\d{2})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return f"20{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return s


def normalize_time(raw: str) -> str:
    """Normalize time strings (e.g. '11:27:0' or '9:05') to 'HH:MM'."""
    s = str(raw).strip()
    m = re.match(r"^(\d{1,2}):(\d{1,2})", s)
    if m:
        return f"{int(m.group(1)):02d}:{int(m.group(2)):02d}"
    return s


def detect_encoding(path: str) -> str:
    raw = Path(path).read_bytes()[:4096]
    for enc in ("utf-8-sig", "utf-8", "cp932"):
        try:
            raw.decode(enc)
            return enc
        except Exception:
            continue
    return "cp932"


def read_csv_rows(path: str, max_rows: Optional[int] = None) -> List[List[str]]:
    enc = detect_encoding(path)
    rows: List[List[str]] = []
    with open(path, "r", encoding=enc, errors="replace", newline="") as f:
        reader = csv.reader(f)
        for i, row in enumerate(reader):
            if row and any(c.strip() for c in row):
                rows.append([c.strip() for c in row])
            if max_rows is not None and i + 1 >= max_rows:
                break
    return rows


def to_float(val: str, default: float = 0.0) -> float:
    s = str(val).replace(",", "").replace("円", "").strip()
    if s in ("", "-", "－"):
        return default
    try:
        return float(s)
    except ValueError:
        return default


def to_int(val: str, default: int = 0) -> int:
    return int(round(to_float(val, float(default))))


def fmt_price(v: float) -> str:
    return f"{v:,.0f}" if abs(v - round(v)) < 1e-6 else f"{v:,.1f}"


def load_config() -> dict:
    if CONFIG_PATH.exists():
        try:
            return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    default_dl = Path.home() / "Downloads"
    return {
        "folder": str(default_dl if default_dl.exists() else Path.home()),
        "theme": "dark",
    }


def save_config(cfg: dict) -> None:
    try:
        CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def resolve_icon_path() -> str:
    candidates = []
    if hasattr(sys, "_MEIPASS"):
        candidates.append(Path(sys._MEIPASS) / "Chartey.png")
    base = Path(__file__).resolve().parent
    candidates.extend([base / "Chartey.png", base.parent / "Chartey.png"])
    for c in candidates:
        if c.exists():
            return str(c)
    return ""


# ── Data Models ──────────────────────────────────────────────────

@dataclass
class Execution:
    date: str          # YYYY-MM-DD
    time: str          # HH:MM
    code: str          # 4-digit normalized
    name: str
    account: str
    category: str      # 現物, 新規(半年), 返済(半年), 新規(一日), 返済(一日), etc.
    side: str          # 買 / 売
    qty: int
    price: float
    recv_dt: str = ""
    status: str = ""
    source_file: str = ""


@dataclass
class TradeItem:
    no: str
    is_paired: bool
    entry_time: str
    entry_side: str
    entry_price: float
    qty: int
    category: str
    exit_time: str = ""
    exit_side: str = ""
    exit_price: float = 0.0
    diff: float = 0.0
    pnl: float = 0.0


@dataclass
class FileEntry:
    path: str
    kind: str          # "stockchart" | "highspeed" | "standard" | "stockorder"
    codes: List[str] = field(default_factory=list)
    names: Dict[str, str] = field(default_factory=dict)
    dates: List[str] = field(default_factory=list)


# ── CSV Detection, Scanning, Loading & Pairing ───────────────────

def classify_csv(path: str) -> Optional[FileEntry]:
    """Quickly inspect CSV header (+ body if order file) and classify format."""
    rows = read_csv_rows(path, max_rows=3)
    if not rows:
        return None
    hdr = rows[0]
    hdr_set = set(hdr)

    # 1. 新お客様サイト 株式注文照会 (21 cols: 状態,銘柄名,銘柄コード,...,約定数,約定単価,約定時間)
    if {"銘柄コード", "約定数", "約定単価", "約定時間"}.issubset(hdr_set):
        full = read_csv_rows(path)
        codes, names, dates = set(), {}, set()
        for r in full[1:]:
            if len(r) < 15:
                continue
            code = normalize_code(r[2])
            name = r[1]
            recv_dt = r[12]
            dt_date = normalize_date(recv_dt.split()[0]) if recv_dt else ""
            qty = to_int(r[-3])
            if code and qty > 0:
                codes.add(code)
                if name:
                    names[code] = name
                if dt_date:
                    dates.add(dt_date)
        return FileEntry(path=path, kind="stockorder",
                         codes=sorted(codes), names=names, dates=sorted(dates))

    # 2. 新お客様サイト 株式チャート (銘柄コード,銘柄名,市場,日付,時刻,始値,高値,安値,終値,出来高)
    if {"銘柄コード", "日付", "時刻", "始値", "終値"}.issubset(hdr_set):
        full = read_csv_rows(path)
        codes, names, dates = set(), {}, set()
        idx_code = hdr.index("銘柄コード")
        idx_name = hdr.index("銘柄名") if "銘柄名" in hdr else -1
        idx_date = hdr.index("日付")
        for r in full[1:]:
            if len(r) <= max(idx_code, idx_date):
                continue
            code = normalize_code(r[idx_code])
            if code:
                codes.add(code)
                if idx_name >= 0 and len(r) > idx_name and r[idx_name]:
                    names[code] = r[idx_name]
            d = normalize_date(r[idx_date])
            if d:
                dates.add(d)
        return FileEntry(path=path, kind="stockchart",
                         codes=sorted(codes), names=names, dates=sorted(dates))

    # 3. ネットストック・ハイスピード CSV (日付,時間,始値,高値,安値,終値,出来高 or cp932)
    if {"日付", "始値", "終値"}.issubset(hdr_set) and ("時間" in hdr_set or "時刻" in hdr_set):
        m = re.search(r"(\d{4})", os.path.basename(path))
        code = m.group(1) if m else "UNKNOWN"
        full = read_csv_rows(path)
        idx_date = hdr.index("日付")
        dates = sorted({normalize_date(r[idx_date]) for r in full[1:] if len(r) > idx_date})
        return FileEntry(path=path, kind="highspeed", codes=[code], names={}, dates=dates)

    # 4. Standard CSV (datetime,open,high,low,close,volume)
    lower_hdr = {c.lower() for c in hdr}
    if {"datetime", "open", "high", "low", "close"}.issubset(lower_hdr):
        m = re.search(r"(\d{4})", os.path.basename(path))
        code = m.group(1) if m else "UNKNOWN"
        full = read_csv_rows(path)
        idx_dt = [c.lower() for c in hdr].index("datetime")
        dates = sorted({normalize_date(r[idx_dt].split()[0]) for r in full[1:] if len(r) > idx_dt and r[idx_dt]})
        return FileEntry(path=path, kind="standard", codes=[code], names={}, dates=dates)

    return None


def scan_folder(folder: str) -> List[FileEntry]:
    if not folder or not os.path.isdir(folder):
        return []
    entries: List[FileEntry] = []
    paths = sorted(glob.glob(os.path.join(folder, "*.csv")) + glob.glob(os.path.join(folder, "*.CSV")))
    seen = set()
    for p in paths:
        norm = os.path.normcase(os.path.abspath(p))
        if norm in seen:
            continue
        seen.add(norm)
        try:
            entry = classify_csv(p)
            if entry is not None:
                entries.append(entry)
        except Exception:
            continue
    return entries


def load_chart_data(entries: List[FileEntry], target_code: str, target_date: str) -> Tuple[pd.DataFrame, int]:
    """Load, merge & deduplicate 1-min bars matching ticker + date."""
    records = []
    used_files = 0
    for e in entries:
        if e.kind not in ("stockchart", "highspeed", "standard"):
            continue
        if target_code not in e.codes or target_date not in e.dates:
            continue
        used_files += 1
        rows = read_csv_rows(e.path)
        if not rows:
            continue
        hdr = rows[0]

        if e.kind == "stockchart":
            ic, idt, itm = hdr.index("銘柄コード"), hdr.index("日付"), hdr.index("時刻")
            io, ih, il, icl = hdr.index("始値"), hdr.index("高値"), hdr.index("安値"), hdr.index("終値")
            iv = hdr.index("出来高") if "出来高" in hdr else -1
            for r in rows[1:]:
                if len(r) <= max(ic, idt, itm, io, ih, il, icl):
                    continue
                if normalize_code(r[ic]) != target_code:
                    continue
                d = normalize_date(r[idt])
                if d != target_date:
                    continue
                tm = normalize_time(r[itm])
                records.append({
                    "datetime": f"{d} {tm}",
                    "time_str": tm,
                    "open": to_float(r[io]),
                    "high": to_float(r[ih]),
                    "low": to_float(r[il]),
                    "close": to_float(r[icl]),
                    "volume": to_float(r[iv]) if iv >= 0 and len(r) > iv else 0.0,
                })

        elif e.kind == "highspeed":
            idt = hdr.index("日付")
            itm = hdr.index("時間") if "時間" in hdr else hdr.index("時刻")
            io, ih, il, icl = hdr.index("始値"), hdr.index("高値"), hdr.index("安値"), hdr.index("終値")
            iv = hdr.index("出来高") if "出来高" in hdr else -1
            for r in rows[1:]:
                if len(r) <= max(idt, itm, io, ih, il, icl):
                    continue
                d = normalize_date(r[idt])
                if d != target_date:
                    continue
                tm = normalize_time(r[itm])
                records.append({
                    "datetime": f"{d} {tm}",
                    "time_str": tm,
                    "open": to_float(r[io]),
                    "high": to_float(r[ih]),
                    "low": to_float(r[il]),
                    "close": to_float(r[icl]),
                    "volume": to_float(r[iv]) if iv >= 0 and len(r) > iv else 0.0,
                })

        elif e.kind == "standard":
            lh = [c.lower() for c in hdr]
            idt = lh.index("datetime")
            io, ih, il, icl = lh.index("open"), lh.index("high"), lh.index("low"), lh.index("close")
            iv = lh.index("volume") if "volume" in lh else -1
            for r in rows[1:]:
                if len(r) <= max(idt, io, ih, il, icl):
                    continue
                parts = r[idt].split()
                if not parts:
                    continue
                d = normalize_date(parts[0])
                if d != target_date:
                    continue
                tm = normalize_time(parts[1]) if len(parts) > 1 else "09:00"
                records.append({
                    "datetime": f"{d} {tm}",
                    "time_str": tm,
                    "open": to_float(r[io]),
                    "high": to_float(r[ih]),
                    "low": to_float(r[il]),
                    "close": to_float(r[icl]),
                    "volume": to_float(r[iv]) if iv >= 0 and len(r) > iv else 0.0,
                })

    if not records:
        return pd.DataFrame(), used_files

    df = pd.DataFrame(records)
    # Drop invalid/empty closing-auction bars (e.g. stockchart puts 0 during 15:25-15:29 pre-closing)
    df = df[(df["open"] > 0) & (df["high"] > 0) & (df["low"] > 0) & (df["close"] > 0)]
    if df.empty:
        return pd.DataFrame(), used_files
    df["dt"] = pd.to_datetime(df["datetime"])
    df = df.drop_duplicates(subset=["dt"], keep="last").sort_values("dt").reset_index(drop=True)
    df["ma5"] = df["close"].rolling(5).mean()
    df["ma25"] = df["close"].rolling(25).mean()
    tp = (df["high"] + df["low"] + df["close"]) / 3.0
    cum_vol = df["volume"].cumsum().replace(0, np.nan)
    df["vwap"] = (tp * df["volume"]).cumsum() / cum_vol
    return df, used_files


def load_executions(entries: List[FileEntry], target_code: str, target_date: str) -> Tuple[List[Execution], int]:
    """Load executions from stockorder CSVs, deduplicating across multiple files while preserving same-file dupes."""
    result: List[Execution] = []
    seen_across_files = set()
    used_files = 0

    for e in entries:
        if e.kind != "stockorder":
            continue
        if target_code not in e.codes or target_date not in e.dates:
            continue
        used_files += 1
        rows = read_csv_rows(e.path)
        file_counts: Dict[Tuple, int] = {}
        for r in rows[1:]:
            if len(r) < 15:
                continue
            status = r[0]
            name = r[1]
            code = normalize_code(r[2])
            account = r[4]
            category = r[5]
            side = r[7]
            recv_dt = r[12]
            qty = to_int(r[-3])
            price = to_float(r[-2])
            exec_time = normalize_time(r[-1])
            dt_date = normalize_date(recv_dt.split()[0]) if recv_dt else ""
            if code != target_code or dt_date != target_date or qty <= 0:
                continue

            base_key = (code, dt_date, exec_time, side, qty, price, category, recv_dt)
            occ = file_counts.get(base_key, 0) + 1
            file_counts[base_key] = occ
            dedupe_key = base_key + (occ,)
            if dedupe_key in seen_across_files:
                continue
            seen_across_files.add(dedupe_key)

            result.append(Execution(
                date=dt_date, time=exec_time, code=code, name=name,
                account=account, category=category, side=side,
                qty=qty, price=price, recv_dt=recv_dt, status=status,
                source_file=os.path.basename(e.path),
            ))

    result.sort(key=lambda x: (x.time, x.recv_dt))
    return result, used_files


def pair_executions(execs: List[Execution]) -> List[TradeItem]:
    """Pair 新規 <-> 返済 via FIFO; keep unpaired (e.g. 現物) as one-sided items."""
    open_buy: deque = deque()   # [(Execution, remaining_qty)]
    open_sell: deque = deque()
    items: List[TradeItem] = []

    def is_open(cat: str) -> bool:
        return "新規" in cat

    def is_close(cat: str) -> bool:
        return "返済" in cat

    seq = 1
    for ex in execs:
        if is_open(ex.category):
            if ex.side == "買":
                open_buy.append([ex, ex.qty])
            else:
                open_sell.append([ex, ex.qty])
        elif is_close(ex.category):
            rem = ex.qty
            pool = open_sell if ex.side == "買" else open_buy
            while rem > 0 and pool:
                entry_ex, e_rem = pool[0]
                matched = min(rem, e_rem)
                if entry_ex.side == "買":
                    diff = ex.price - entry_ex.price
                else:
                    diff = entry_ex.price - ex.price
                items.append(TradeItem(
                    no=f"#{seq}",
                    is_paired=True,
                    entry_time=entry_ex.time,
                    entry_side=entry_ex.side,
                    entry_price=entry_ex.price,
                    qty=matched,
                    category=entry_ex.category,
                    exit_time=ex.time,
                    exit_side=ex.side,
                    exit_price=ex.price,
                    diff=diff,
                    pnl=diff * matched,
                ))
                seq += 1
                rem -= matched
                pool[0][1] -= matched
                if pool[0][1] == 0:
                    pool.popleft()
            if rem > 0:
                items.append(TradeItem(
                    no=f"・",
                    is_paired=False,
                    entry_time=ex.time,
                    entry_side=ex.side,
                    entry_price=ex.price,
                    qty=rem,
                    category=ex.category,
                ))
        else:
            # 現物など（片側表示）
            items.append(TradeItem(
                no="現",
                is_paired=False,
                entry_time=ex.time,
                entry_side=ex.side,
                entry_price=ex.price,
                qty=ex.qty,
                category=ex.category,
            ))

    # Any remaining open positions stay as unpaired cards
    for pool in (open_buy, open_sell):
        for entry_ex, e_rem in pool:
            items.append(TradeItem(
                no="建",
                is_paired=False,
                entry_time=entry_ex.time,
                entry_side=entry_ex.side,
                entry_price=entry_ex.price,
                qty=e_rem,
                category=entry_ex.category,
            ))

    items.sort(key=lambda t: (t.entry_time, 0 if t.is_paired else 1))
    return items


def generate_auto_comments(df_view: pd.DataFrame, session: str) -> List[Tuple[str, str]]:
    comments: List[Tuple[str, str]] = []
    if len(df_view) == 0:
        return comments
    first = df_view.iloc[0]
    comments.append((
        first["time_str"],
        f"寄り付き {fmt_price(first['open'])}円 / 出来高 {first['volume'] / 10000:.1f}万株"
    ))
    hi_idx = df_view["high"].idxmax()
    lo_idx = df_view["low"].idxmin()
    if hi_idx != df_view.index[0]:
        r = df_view.loc[hi_idx]
        comments.append((r["time_str"], f"期間高値 {fmt_price(r['high'])}円"))
    if lo_idx != df_view.index[0]:
        r = df_view.loc[lo_idx]
        comments.append((r["time_str"], f"期間安値 {fmt_price(r['low'])}円"))
    if session == "all":
        pm_rows = df_view[df_view["time_str"] >= "12:30"]
        if len(pm_rows) > 0:
            pm0 = pm_rows.iloc[0]
            comments.append((pm0["time_str"], f"後場寄り {fmt_price(pm0['open'])}円"))
    last = df_view.iloc[-1]
    end_lbl = "前場引け" if session == "am" else "大引け"
    comments.append((last["time_str"], f"{end_lbl} {fmt_price(last['close'])}円"))
    return comments


# ── Main Window ──────────────────────────────────────────────────

class CharteyWindow(QMainWindow):
    def __init__(self, initial_folder: Optional[str] = None):
        super().__init__()
        self.cfg = load_config()
        self.theme_name = self.cfg.get("theme", "dark")
        self.folder = initial_folder or self.cfg.get("folder", str(Path.home()))
        self.entries: List[FileEntry] = []
        self.ticker_names: Dict[str, str] = {}
        self.ticker_dates: Dict[str, List[str]] = {}

        self.current_code = ""
        self.current_date = ""
        self.df_all = pd.DataFrame()
        self.execs_all: List[Execution] = []
        self.trades_all: List[TradeItem] = []

        self.session = "all"
        self.show_auto = True
        self.show_detail_labels = True
        self.show_ma_vwap = True
        self.show_ref_line = False

        # Replay state
        self.replay_idx: Optional[int] = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._on_replay_tick)

        self.icon_path = resolve_icon_path()
        self.setWindowTitle("Chartey — 今日のトレードを振り返ろう")
        if self.icon_path:
            self.setWindowIcon(QIcon(self.icon_path))
        self.resize(1460, 880)

        self._build_ui()
        self.apply_theme()
        self.rescan_folder(auto_load=False)

    def _build_ui(self):
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        main_vbox = QVBoxLayout(root)
        main_vbox.setContentsMargins(10, 10, 10, 10)
        main_vbox.setSpacing(8)

        # ── ROW 1: Top Header & Fixed 1-Day Total PnL ───────────
        self.topbar = QFrame()
        self.topbar.setObjectName("topbar")
        self.topbar.setFixedHeight(62)
        top_hbox = QHBoxLayout(self.topbar)
        top_hbox.setContentsMargins(14, 6, 14, 6)
        top_hbox.setSpacing(12)

        icon_lbl = QLabel()
        if self.icon_path:
            pm = QPixmap(self.icon_path).scaled(36, 36, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            icon_lbl.setPixmap(pm)
        top_hbox.addWidget(icon_lbl)

        title_lbl = QLabel("Chartey")
        title_lbl.setObjectName("app_title")
        top_hbox.addWidget(title_lbl)

        sub_lbl = QLabel("今日のトレードを振り返ろう")
        sub_lbl.setObjectName("app_sub")
        top_hbox.addWidget(sub_lbl)

        top_hbox.addStretch(1)

        self.pnl_box = QFrame()
        self.pnl_box.setObjectName("pnl_box_flat")
        self.pnl_box.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Preferred)
        pnl_hbox = QHBoxLayout(self.pnl_box)
        pnl_hbox.setContentsMargins(14, 4, 14, 4)
        pnl_hbox.setSpacing(14)

        self.pnl_cap = QLabel("当日損益")
        self.pnl_cap.setObjectName("pnl_cap")
        self.pnl_val = QLabel("—")
        self.pnl_val.setObjectName("pnl_val_flat")
        self.pnl_sub = QLabel("銘柄と日付を選んで「読込」を押してください")
        self.pnl_sub.setObjectName("pnl_sub")
        pnl_hbox.addWidget(self.pnl_cap)
        pnl_hbox.addWidget(self.pnl_val)
        pnl_hbox.addWidget(self.pnl_sub)
        top_hbox.addWidget(self.pnl_box)

        top_hbox.addStretch(1)

        self.theme_btn = QPushButton("ライト" if self.theme_name == "dark" else "ダーク")
        self.theme_btn.setObjectName("tool_btn")
        self.theme_btn.setFixedWidth(84)
        self.theme_btn.clicked.connect(self.toggle_theme)
        top_hbox.addWidget(self.theme_btn)

        main_vbox.addWidget(self.topbar)

        # ── ROW 2: Folder & Selection Bar (Load Center) ─────────
        self.loadbar = QFrame()
        self.loadbar.setObjectName("loadbar")
        load_vbox = QVBoxLayout(self.loadbar)
        load_vbox.setContentsMargins(12, 8, 12, 8)
        load_vbox.setSpacing(6)

        row_top = QHBoxLayout()
        row_top.setSpacing(8)

        folder_cap = QLabel("CSVフォルダ")
        folder_cap.setObjectName("field_cap")
        row_top.addWidget(folder_cap)

        self.folder_lbl = QLabel(self.folder)
        self.folder_lbl.setObjectName("folder_path")
        self.folder_lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        row_top.addWidget(self.folder_lbl, 1)

        self.folder_btn = QPushButton("フォルダ選択")
        self.folder_btn.setObjectName("tool_btn")
        self.folder_btn.clicked.connect(self.choose_folder)
        row_top.addWidget(self.folder_btn)

        self.rescan_btn = QPushButton("再スキャン")
        self.rescan_btn.setObjectName("tool_btn")
        self.rescan_btn.clicked.connect(lambda: self.rescan_folder(auto_load=False))
        row_top.addWidget(self.rescan_btn)

        load_vbox.addLayout(row_top)

        row_sel = QHBoxLayout()
        row_sel.setSpacing(8)

        row_sel.addWidget(self._mk_cap("銘柄"))
        self.ticker_combo = QComboBox()
        self.ticker_combo.setObjectName("combo")
        self.ticker_combo.setMinimumWidth(190)
        self.ticker_combo.currentIndexChanged.connect(self._on_ticker_changed)
        row_sel.addWidget(self.ticker_combo)

        row_sel.addWidget(self._mk_cap("日付"))
        self.date_combo = QComboBox()
        self.date_combo.setObjectName("combo")
        self.date_combo.setMinimumWidth(130)
        row_sel.addWidget(self.date_combo)

        self.load_btn = QPushButton("読み込み")
        self.load_btn.setObjectName("play_btn")
        self.load_btn.setFixedWidth(100)
        self.load_btn.clicked.connect(self.load_selected)
        row_sel.addWidget(self.load_btn)

        self.status_lbl = QLabel("準備完了")
        self.status_lbl.setObjectName("status_lbl")
        self.status_lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        row_sel.addWidget(self.status_lbl, 1)

        load_vbox.addLayout(row_sel)
        main_vbox.addWidget(self.loadbar)

        # ── ROW 3: Main Splitter (Chart / Message Log) ──────────
        splitter = QSplitter(Qt.Horizontal)
        splitter.setHandleWidth(6)

        chart_frame = QFrame()
        chart_frame.setObjectName("panel")
        chart_vbox = QVBoxLayout(chart_frame)
        chart_vbox.setContentsMargins(6, 6, 6, 6)
        chart_vbox.setSpacing(0)

        self.fig = Figure(figsize=(10, 5.8), dpi=100)
        self.canvas = FigureCanvas(self.fig)
        self.canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        chart_vbox.addWidget(self.canvas)
        splitter.addWidget(chart_frame)

        msg_panel = QFrame()
        msg_panel.setObjectName("panel")
        msg_panel.setMinimumWidth(310)
        msg_panel.setMaximumWidth(400)
        msg_vbox = QVBoxLayout(msg_panel)
        msg_vbox.setContentsMargins(10, 10, 10, 10)
        msg_vbox.setSpacing(8)

        msg_hdr = QHBoxLayout()
        self.msg_title = QLabel("トレードログ")
        self.msg_title.setObjectName("panel_title")
        msg_hdr.addWidget(self.msg_title)
        msg_hdr.addStretch(1)
        self.auto_btn = QPushButton("自動コメント ON")
        self.auto_btn.setObjectName("chip_active")
        self.auto_btn.setFixedHeight(26)
        self.auto_btn.clicked.connect(self.toggle_auto_comments)
        msg_hdr.addWidget(self.auto_btn)
        msg_vbox.addLayout(msg_hdr)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("msg_scroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.msg_container = QWidget()
        self.msg_container.setObjectName("msg_container")
        self.msg_list_vbox = QVBoxLayout(self.msg_container)
        self.msg_list_vbox.setContentsMargins(2, 2, 4, 2)
        self.msg_list_vbox.setSpacing(5)
        self.scroll.setWidget(self.msg_container)
        msg_vbox.addWidget(self.scroll, 1)

        splitter.addWidget(msg_panel)
        splitter.setStretchFactor(0, 74)
        splitter.setStretchFactor(1, 26)
        splitter.setSizes([1060, 360])
        main_vbox.addWidget(splitter, 1)

        # ── ROW 4: Bottom Controls ──────────────────────────────
        self.botbar = QFrame()
        self.botbar.setObjectName("botbar")
        self.botbar.setFixedHeight(54)
        bot_hbox = QHBoxLayout(self.botbar)
        bot_hbox.setContentsMargins(12, 8, 12, 8)
        bot_hbox.setSpacing(8)

        self.session_btns: Dict[str, QPushButton] = {}
        for label, key in [("前場", "am"), ("後場", "pm"), ("全日", "all")]:
            b = QPushButton(label)
            b.setObjectName("seg_active" if self.session == key else "seg_btn")
            b.setFixedWidth(54)
            b.clicked.connect(lambda _=False, k=key: self.set_session(k))
            bot_hbox.addWidget(b)
            self.session_btns[key] = b

        bot_hbox.addStretch(1)

        b_start = QPushButton("|◀")
        b_start.setObjectName("tool_btn")
        b_start.clicked.connect(self.replay_start)
        b_prev = QPushButton("◀ 1分")
        b_prev.setObjectName("tool_btn")
        b_prev.clicked.connect(lambda: self.replay_step(-1))
        self.play_btn = QPushButton("▶ リプレイ")
        self.play_btn.setObjectName("play_btn")
        self.play_btn.clicked.connect(self.toggle_replay)
        b_next = QPushButton("1分 ▶")
        b_next.setObjectName("tool_btn")
        b_next.clicked.connect(lambda: self.replay_step(1))
        b_end = QPushButton("▶|")
        b_end.setObjectName("tool_btn")
        b_end.clicked.connect(self.replay_end)
        for b in (b_start, b_prev, self.play_btn, b_next, b_end):
            bot_hbox.addWidget(b)

        self.speed_combo = QComboBox()
        self.speed_combo.setObjectName("combo")
        self.speed_combo.addItems(["0.5x", "1x", "2x", "5x"])
        self.speed_combo.setCurrentText("1x")
        self.speed_combo.setFixedWidth(64)
        self.speed_combo.currentTextChanged.connect(self._update_timer_interval)
        bot_hbox.addWidget(self.speed_combo)

        bot_hbox.addStretch(1)

        self.lbl_btn = QPushButton("詳細ラベル")
        self.lbl_btn.setObjectName("chip_active")
        self.lbl_btn.clicked.connect(self.toggle_detail_labels)
        self.ma_btn = QPushButton("VWAP/MA")
        self.ma_btn.setObjectName("chip_active")
        self.ma_btn.clicked.connect(self.toggle_ma_vwap)
        self.ref_btn = QPushButton("基準線")
        self.ref_btn.setObjectName("tool_btn")
        self.ref_btn.clicked.connect(self.toggle_ref_line)
        for b in (self.lbl_btn, self.ma_btn, self.ref_btn):
            bot_hbox.addWidget(b)

        main_vbox.addWidget(self.botbar)

    def _mk_cap(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("field_cap")
        return lbl

    # ── Theme ────────────────────────────────────────────────────

    def apply_theme(self):
        t = THEMES[self.theme_name]
        self.setStyleSheet(f"""
            QWidget#root {{ background: {t['bg']}; color: {t['text']}; font-family: "{QT_FONT}"; }}
            QFrame#topbar, QFrame#loadbar, QFrame#botbar, QFrame#panel {{
                background: {t['panel']}; border: 1px solid {t['border']}; border-radius: 8px;
            }}
            QLabel#app_title {{ font-size: 18px; font-weight: bold; color: {t['text']}; }}
            QLabel#app_sub {{ font-size: 11px; color: {t['muted']}; padding-left: 4px; }}
            QLabel#field_cap {{ font-size: 12px; font-weight: bold; color: {t['sub']}; }}
            QLabel#folder_path {{
                background: {t['card']}; color: {t['text']};
                border: 1px solid {t['border']}; border-radius: 5px;
                padding: 4px 8px; font-size: 11px;
            }}
            QLabel#status_lbl {{ font-size: 12px; color: {t['accent']}; padding-left: 6px; }}
            QLabel#panel_title {{ font-size: 12px; font-weight: bold; color: {t['sub']}; }}
            QFrame#pnl_box_loss {{ background: {t['loss_bg']}; border: 1px solid {t['loss_fg']}; border-radius: 6px; }}
            QFrame#pnl_box_win {{ background: {t['win_bg']}; border: 1px solid {t['win_fg']}; border-radius: 6px; }}
            QFrame#pnl_box_flat {{ background: {t['flat_bg']}; border: 1px solid {t['muted']}; border-radius: 6px; }}
            QLabel#pnl_cap {{ font-size: 11px; color: {t['sub']}; }}
            QLabel#pnl_val_loss {{ font-size: 19px; font-weight: bold; color: {t['loss_fg']}; }}
            QLabel#pnl_val_win {{ font-size: 19px; font-weight: bold; color: {t['win_fg']}; }}
            QLabel#pnl_val_flat {{ font-size: 19px; font-weight: bold; color: {t['flat_fg']}; }}
            QLabel#pnl_sub {{ font-size: 12px; color: {t['text']}; padding-left: 4px; }}
            QComboBox#combo {{
                background: {t['btn']}; color: {t['text']};
                border: 1px solid {t['border']}; border-radius: 5px;
                padding: 4px 8px; font-size: 12px;
            }}
            QPushButton#tool_btn, QPushButton#seg_btn {{
                background: {t['btn']}; color: {t['text']};
                border: 1px solid {t['border']}; border-radius: 5px;
                padding: 5px 10px; font-size: 12px;
            }}
            QPushButton#tool_btn:hover, QPushButton#seg_btn:hover {{ background: {t['btn_hover']}; }}
            QPushButton#seg_active, QPushButton#play_btn {{
                background: {t['btn_active']}; color: #FFFFFF;
                border: 1px solid {t['btn_active']}; border-radius: 5px;
                padding: 5px 12px; font-size: 12px; font-weight: bold;
            }}
            QPushButton#chip_active {{
                background: {t['auto_bg']}; color: {t['auto_fg']};
                border: 1px solid {t['accent']}; border-radius: 5px;
                padding: 4px 10px; font-size: 11px; font-weight: bold;
            }}
            QScrollArea#msg_scroll {{ background: {t['scroll_bg']}; border: none; border-radius: 6px; }}
            QWidget#msg_container {{ background: {t['scroll_bg']}; }}
            QFrame#msg_auto {{ background: {t['auto_bg']}; border: 1px solid {t['border']}; border-radius: 6px; }}
            QSplitter::handle {{ background: {t['bg']}; }}
        """)
        self.theme_btn.setText("ライト" if self.theme_name == "dark" else "ダーク")

    def toggle_theme(self):
        self.theme_name = "light" if self.theme_name == "dark" else "dark"
        self.cfg["theme"] = self.theme_name
        save_config(self.cfg)
        self.apply_theme()
        self.refresh_view()

    # ── Folder Scan & Load ───────────────────────────────────────

    def choose_folder(self):
        d = QFileDialog.getExistingDirectory(self, "CSVフォルダを選択", self.folder)
        if d:
            self.folder = d
            self.cfg["folder"] = d
            save_config(self.cfg)
            self.folder_lbl.setText(d)
            self.rescan_folder(auto_load=False)

    def rescan_folder(self, auto_load: bool = False):
        self.folder_lbl.setText(self.folder)
        self.entries = scan_folder(self.folder)
        self.ticker_names = {}
        dates_by_code: Dict[str, set] = {}
        for e in self.entries:
            for c in e.codes:
                if c in e.names and c not in self.ticker_names:
                    self.ticker_names[c] = e.names[c]
                dates_by_code.setdefault(c, set()).update(e.dates)
        self.ticker_dates = {c: sorted(ds, reverse=True) for c, ds in dates_by_code.items()}

        self.ticker_combo.blockSignals(True)
        self.ticker_combo.clear()
        for c in sorted(self.ticker_dates.keys()):
            nm = self.ticker_names.get(c, "")
            label = f"{c} {nm}".strip()
            self.ticker_combo.addItem(label, c)
        self.ticker_combo.blockSignals(False)

        self._on_ticker_changed()

        n_chart = sum(1 for e in self.entries if e.kind in ("stockchart", "highspeed", "standard"))
        n_order = sum(1 for e in self.entries if e.kind == "stockorder")
        self.status_lbl.setText(
            f"フォルダスキャン完了：1分足CSV {n_chart}件 / 注文照会CSV {n_order}件（銘柄 {len(self.ticker_dates)}件）"
        )
        if auto_load and self.ticker_combo.count() > 0:
            self.load_selected()

    def _on_ticker_changed(self):
        code = self.ticker_combo.currentData()
        self.date_combo.clear()
        if not code:
            return
        for d in self.ticker_dates.get(code, []):
            self.date_combo.addItem(d, d)

    def load_selected(self):
        code = self.ticker_combo.currentData()
        date_str = self.date_combo.currentData()
        if not code or not date_str:
            self.status_lbl.setText("銘柄と日付が見つかりません。フォルダを確認してください。")
            return

        self.timer.stop()
        self.play_btn.setText("▶ リプレイ")
        self.replay_idx = None

        self.current_code = code
        self.current_date = date_str
        self.df_all, n_cfiles = load_chart_data(self.entries, code, date_str)
        self.execs_all, n_ofiles = load_executions(self.entries, code, date_str)
        self.trades_all = pair_executions(self.execs_all)

        nm = self.ticker_names.get(code, "")
        paired_n = sum(1 for t in self.trades_all if t.is_paired)
        unpaired_n = sum(1 for t in self.trades_all if not t.is_paired)
        order_desc = f"約定 {len(self.execs_all)}件"
        if self.execs_all:
            order_desc += f"（ペア{paired_n}組"
            if unpaired_n:
                order_desc += f"・片側{unpaired_n}件"
            order_desc += "）"

        chart_desc = f"1分足 {len(self.df_all)}件" if len(self.df_all) else "1分足 0件（該当なし）"
        self.status_lbl.setText(f"{code} {nm}｜{date_str}｜{chart_desc}｜{order_desc}")
        self._update_pnl_banner()
        self.refresh_view()

    def _update_pnl_banner(self):
        paired = [t for t in self.trades_all if t.is_paired]
        total_pnl = sum(t.pnl for t in paired)
        wins = sum(1 for t in paired if t.pnl > 0)
        losses = sum(1 for t in paired if t.pnl < 0)
        draws = sum(1 for t in paired if t.pnl == 0)
        n_p = len(paired)
        unpaired_n = sum(1 for t in self.trades_all if not t.is_paired)

        if not self.execs_all:
            self.pnl_box.setObjectName("pnl_box_flat")
            self.pnl_val.setObjectName("pnl_val_flat")
            self.pnl_val.setText("—")
            self.pnl_sub.setText("約定データなし（1分足のみ表示）")
        elif n_p == 0:
            self.pnl_box.setObjectName("pnl_box_flat")
            self.pnl_val.setObjectName("pnl_val_flat")
            self.pnl_val.setText("—")
            self.pnl_sub.setText(f"片側取引 {unpaired_n}件（損益対象外）")
        else:
            wr = wins / n_p * 100.0
            if total_pnl > 0:
                self.pnl_box.setObjectName("pnl_box_win")
                self.pnl_val.setObjectName("pnl_val_win")
                self.pnl_val.setText(f"{total_pnl:+,.0f} 円")
            elif total_pnl < 0:
                self.pnl_box.setObjectName("pnl_box_loss")
                self.pnl_val.setObjectName("pnl_val_loss")
                self.pnl_val.setText(f"{total_pnl:+,.0f} 円")
            else:
                self.pnl_box.setObjectName("pnl_box_flat")
                self.pnl_val.setObjectName("pnl_val_flat")
                self.pnl_val.setText("0 円")
            sub = f"{n_p}戦 {wins}勝 {losses}敗"
            if draws:
                sub += f" {draws}分"
            sub += f"  (勝率 {wr:.1f}%)"
            if unpaired_n:
                sub += f"  +片側{unpaired_n}件"
            self.pnl_sub.setText(sub)

        # Re-polish style so dynamic objectName changes take effect
        for w in (self.pnl_box, self.pnl_val, self.pnl_sub):
            w.style().unpolish(w)
            w.style().polish(w)
            w.adjustSize()
        self.pnl_box.updateGeometry()

    # ── Session & Overlay Controls ───────────────────────────────

    def _filtered_df_and_trades(self) -> Tuple[pd.DataFrame, List[TradeItem]]:
        if len(self.df_all) == 0:
            return self.df_all, list(self.trades_all)
        if self.session == "am":
            df_v = self.df_all[self.df_all["time_str"] <= "11:30"].reset_index(drop=True)
            tr_v = [t for t in self.trades_all if t.entry_time <= "11:30"]
        elif self.session == "pm":
            df_v = self.df_all[self.df_all["time_str"] >= "12:30"].reset_index(drop=True)
            tr_v = [t for t in self.trades_all if t.entry_time >= "12:30"]
        else:
            df_v = self.df_all.reset_index(drop=True)
            tr_v = list(self.trades_all)

        if self.replay_idx is not None and len(df_v) > 0:
            idx = max(1, min(self.replay_idx, len(df_v)))
            cur_time = df_v.iloc[idx - 1]["time_str"]
            df_v = df_v.iloc[:idx].reset_index(drop=True)
            tr_v = [t for t in tr_v if t.entry_time <= cur_time]
        return df_v, tr_v

    def set_session(self, key: str):
        self.session = key
        self.replay_idx = None
        for k, b in self.session_btns.items():
            b.setObjectName("seg_active" if k == key else "seg_btn")
            b.style().unpolish(b)
            b.style().polish(b)
        self.refresh_view()

    def toggle_auto_comments(self):
        self.show_auto = not self.show_auto
        self.auto_btn.setText("自動コメント ON" if self.show_auto else "自動コメント OFF")
        self.auto_btn.setObjectName("chip_active" if self.show_auto else "tool_btn")
        self.auto_btn.style().unpolish(self.auto_btn)
        self.auto_btn.style().polish(self.auto_btn)
        self.refresh_view()

    def toggle_detail_labels(self):
        self.show_detail_labels = not self.show_detail_labels
        self.lbl_btn.setObjectName("chip_active" if self.show_detail_labels else "tool_btn")
        self.lbl_btn.style().unpolish(self.lbl_btn)
        self.lbl_btn.style().polish(self.lbl_btn)
        self.refresh_view()

    def toggle_ma_vwap(self):
        self.show_ma_vwap = not self.show_ma_vwap
        self.ma_btn.setObjectName("chip_active" if self.show_ma_vwap else "tool_btn")
        self.ma_btn.style().unpolish(self.ma_btn)
        self.ma_btn.style().polish(self.ma_btn)
        self.refresh_view()

    def toggle_ref_line(self):
        self.show_ref_line = not self.show_ref_line
        self.ref_btn.setObjectName("chip_active" if self.show_ref_line else "tool_btn")
        self.ref_btn.style().unpolish(self.ref_btn)
        self.ref_btn.style().polish(self.ref_btn)
        self.refresh_view()

    # ── Replay Controls ──────────────────────────────────────────

    def _base_len(self) -> int:
        if len(self.df_all) == 0:
            return 0
        if self.session == "am":
            return int((self.df_all["time_str"] <= "11:30").sum())
        if self.session == "pm":
            return int((self.df_all["time_str"] >= "12:30").sum())
        return len(self.df_all)

    def _update_timer_interval(self):
        sp = float(self.speed_combo.currentText().replace("x", ""))
        self.timer.setInterval(max(60, int(450 / sp)))

    def toggle_replay(self):
        n = self._base_len()
        if n == 0:
            return
        if self.timer.isActive():
            self.timer.stop()
            self.play_btn.setText("▶ リプレイ")
        else:
            if self.replay_idx is None or self.replay_idx >= n:
                self.replay_idx = 1
            self._update_timer_interval()
            self.timer.start()
            self.play_btn.setText("⏸ 停止")

    def _on_replay_tick(self):
        n = self._base_len()
        if self.replay_idx is None or self.replay_idx >= n:
            self.timer.stop()
            self.play_btn.setText("▶ リプレイ")
            return
        self.replay_idx += 1
        self.refresh_view()

    def replay_start(self):
        self.timer.stop()
        self.play_btn.setText("▶ リプレイ")
        if self._base_len() > 0:
            self.replay_idx = 1
            self.refresh_view()

    def replay_end(self):
        self.timer.stop()
        self.play_btn.setText("▶ リプレイ")
        self.replay_idx = None
        self.refresh_view()

    def replay_step(self, delta: int):
        n = self._base_len()
        if n == 0:
            return
        self.timer.stop()
        self.play_btn.setText("▶ リプレイ")
        cur = n if self.replay_idx is None else self.replay_idx
        self.replay_idx = max(1, min(cur + delta, n))
        self.refresh_view()

    # ── Rendering ────────────────────────────────────────────────

    def refresh_view(self):
        df_v, tr_v = self._filtered_df_and_trades()
        self._populate_messages(df_v, tr_v)
        self._draw_chart(df_v, tr_v)

    def _clear_messages(self):
        while self.msg_list_vbox.count():
            item = self.msg_list_vbox.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _populate_messages(self, df_v: pd.DataFrame, tr_v: List[TradeItem]):
        self._clear_messages()
        t = THEMES[self.theme_name]
        self.msg_title.setText(f"トレードログ ({len(tr_v)}件)")

        events = []
        if self.show_auto and len(df_v) > 0:
            for tm, msg in generate_auto_comments(df_v, self.session):
                events.append((tm, 0, "auto", (tm, msg)))
        for tr in tr_v:
            events.append((tr.entry_time, 1, "trade", tr))
        events.sort(key=lambda e: (e[0], e[1]))

        if not events:
            lbl = QLabel("表示するデータがありません。\nフォルダと銘柄・日付を選んで「読み込み」を押してください。")
            lbl.setWordWrap(True)
            lbl.setStyleSheet(f"color: {t['muted']}; font-size: 11px; padding: 12px;")
            self.msg_list_vbox.addWidget(lbl)
            self.msg_list_vbox.addStretch(1)
            return

        cum = 0.0
        for _, _, kind, payload in events:
            if kind == "auto":
                tm, msg = payload
                card = QFrame()
                card.setObjectName("msg_auto")
                v = QVBoxLayout(card)
                v.setContentsMargins(9, 5, 9, 5)
                lbl = QLabel(f"<b>{tm}</b>  {msg}")
                lbl.setWordWrap(True)
                lbl.setStyleSheet(f"color: {t['auto_fg']}; font-size: 11px; border: none;")
                v.addWidget(lbl)
                self.msg_list_vbox.addWidget(card)
            else:
                tr: TradeItem = payload
                if tr.is_paired:
                    cum += tr.pnl
                    c_fg = t["win_fg"] if tr.pnl > 0 else (t["loss_fg"] if tr.pnl < 0 else t["muted"])
                    head_txt = f"{tr.no}  {tr.entry_time}→{tr.exit_time}  {tr.qty}株"
                    pnl_txt = f"{tr.pnl:+,.0f}円" if tr.pnl != 0 else "0円"
                    detail_txt = (
                        f"{tr.entry_side} {fmt_price(tr.entry_price)} → {tr.exit_side} {fmt_price(tr.exit_price)}  "
                        f"({tr.diff:+.0f}円)   累計 {cum:+,.0f}円"
                    )
                else:
                    c_fg = t["warn_fg"]
                    head_txt = f"[{tr.category}]  {tr.entry_time}  {tr.qty}株"
                    pnl_txt = "片側"
                    detail_txt = f"{tr.entry_side} {fmt_price(tr.entry_price)}円（損益対象外）"

                card = QFrame()
                card.setStyleSheet(
                    f"QFrame {{ background: {t['card']}; border: 1px solid {t['border']}; "
                    f"border-left: 4px solid {c_fg}; border-radius: 6px; }}"
                )
                v = QVBoxLayout(card)
                v.setContentsMargins(9, 5, 9, 5)
                v.setSpacing(2)
                top = QHBoxLayout()
                head = QLabel(head_txt)
                head.setStyleSheet(f"color: {t['text']}; font-size: 11px; font-weight: bold; border: none;")
                pnl_l = QLabel(pnl_txt)
                pnl_l.setStyleSheet(f"color: {c_fg}; font-size: 12px; font-weight: bold; border: none;")
                top.addWidget(head)
                top.addStretch(1)
                top.addWidget(pnl_l)
                v.addLayout(top)
                detail = QLabel(detail_txt)
                detail.setStyleSheet(f"color: {t['muted']}; font-size: 10px; border: none;")
                v.addWidget(detail)
                self.msg_list_vbox.addWidget(card)

        self.msg_list_vbox.addStretch(1)

    def _draw_chart(self, df: pd.DataFrame, tr_v: List[TradeItem]):
        t = THEMES[self.theme_name]
        self.fig.clear()
        self.fig.patch.set_facecolor(t["chart_bg"])

        if len(df) == 0:
            ax = self.fig.add_subplot(111)
            ax.set_facecolor(t["chart_bg"])
            ax.set_xticks([])
            ax.set_yticks([])
            for sp in ax.spines.values():
                sp.set_color(t["border"])
            msg = (
                "該当する1分足データがありません\n（stockchart_*.csv をフォルダに追加して「再スキャン」→「読み込み」）"
                if self.current_code
                else "フォルダから銘柄と日付を選んで「読み込み」を押してください"
            )
            ax.text(0.5, 0.5, msg, ha="center", va="center", color=t["muted"], fontsize=13)
            self.canvas.draw()
            return

        n = len(df)
        x = np.arange(n)
        gs = self.fig.add_gridspec(2, 1, height_ratios=[3.2, 1.0], hspace=0.06,
                                   left=0.06, right=0.985, top=0.92, bottom=0.075)
        ax1 = self.fig.add_subplot(gs[0])
        ax2 = self.fig.add_subplot(gs[1], sharex=ax1)

        for ax in (ax1, ax2):
            ax.set_facecolor(t["chart_bg"])
            ax.grid(True, color=t["grid"], linewidth=0.8)
            ax.tick_params(colors=t["muted"], labelsize=8.5)
            for sp in ax.spines.values():
                sp.set_color(t["border"])

        lo_all = float(df["low"].min())
        hi_all = float(df["high"].max())
        yrange = max(hi_all - lo_all, 10.0)
        min_body = yrange * 0.004

        opens = df["open"].values
        highs = df["high"].values
        lows = df["low"].values
        closes = df["close"].values
        vols = df["volume"].values

        for i in range(n):
            col = t["up"] if closes[i] >= opens[i] else t["down"]
            ax1.plot([i, i], [lows[i], highs[i]], color=col, linewidth=0.8, zorder=2)
            body_lo = min(opens[i], closes[i])
            body_h = max(abs(closes[i] - opens[i]), min_body)
            ax1.add_patch(Rectangle((i - 0.34, body_lo), 0.68, body_h,
                                    facecolor=col, edgecolor=col, linewidth=0.4, zorder=3))
            ax2.bar(i, vols[i] / 10000.0, width=0.72, color=col, alpha=0.82, zorder=2)

        handles = []
        if self.show_ma_vwap:
            l1, = ax1.plot(x, df["ma5"], color=t["ma5"], linewidth=1.0, label="MA5", zorder=4)
            l2, = ax1.plot(x, df["ma25"], color=t["ma25"], linewidth=1.0, label="MA25", zorder=4)
            l3, = ax1.plot(x, df["vwap"], color=t["vwap"], linewidth=1.1, linestyle="--", label="VWAP", zorder=4)
            handles = [l1, l2, l3]

        if self.show_ref_line:
            ref_open = float(opens[0])
            ax1.axhline(ref_open, color=t["muted"], linestyle="-.", linewidth=0.9, alpha=0.75, zorder=1)

        # Afternoon separator (handles special-quote delayed opens like 12:42!)
        pm_idx = df.index[df["time_str"] >= "12:30"]
        pm_first_time = None
        if len(pm_idx) > 0 and self.session == "all":
            pm_pos = int(pm_idx[0])
            pm_first_time = df.iloc[pm_pos]["time_str"]
            ax1.axvline(pm_pos - 0.5, color=t["muted"], linestyle=":", linewidth=1.0, alpha=0.7)
            ax2.axvline(pm_pos - 0.5, color=t["muted"], linestyle=":", linewidth=1.0, alpha=0.7)

        # Trade markers plotted at exact execution price inside the 1-min bar
        tmap = {ts: idx for idx, ts in enumerate(df["time_str"])}
        placed = []
        base_off = yrange * 0.045
        for idx_t, tr in enumerate(tr_v):
            ei = tmap.get(tr.entry_time)
            if tr.is_paired:
                xi = tmap.get(tr.exit_time)
                col = t["win_fg"] if tr.pnl > 0 else (t["loss_fg"] if tr.pnl < 0 else t["muted"])
                if ei is not None and xi is not None:
                    ax1.plot([ei, xi], [tr.entry_price, tr.exit_price],
                             color=col, linewidth=1.5, alpha=0.9, zorder=5)
                    ax1.scatter([ei], [tr.entry_price], marker="^", s=40,
                                facecolor=t["accent"], edgecolor=t["text"], linewidth=0.6, zorder=6)
                    ax1.scatter([xi], [tr.exit_price], marker="v", s=40,
                                facecolor=col, edgecolor=t["text"], linewidth=0.6, zorder=6)
                    direction = 1 if idx_t % 2 == 0 else -1
                    y_txt = tr.exit_price + direction * base_off
                    for px, py in placed:
                        if abs(xi - px) < max(n * 0.055, 8) and abs(y_txt - py) < yrange * 0.065:
                            y_txt += direction * yrange * 0.075
                    placed.append((xi, y_txt))
                    pnl_s = f"{tr.pnl:+,.0f}" if tr.pnl != 0 else "0"
                    lbl_txt = f"{tr.no} {pnl_s}" if self.show_detail_labels else tr.no
                    ax1.annotate(
                        lbl_txt, xy=(xi, tr.exit_price), xytext=(xi, y_txt),
                        ha="center", va="bottom" if direction > 0 else "top",
                        fontsize=7.0, fontweight="bold", color=col,
                        bbox=dict(boxstyle="round,pad=0.16", facecolor=t["chart_bg"],
                                  edgecolor=col, linewidth=0.65, alpha=0.92),
                        arrowprops=dict(arrowstyle="-", color=col, lw=0.6, alpha=0.6),
                        zorder=7,
                    )
            else:
                if ei is not None:
                    col = t["warn_fg"]
                    ax1.scatter([ei], [tr.entry_price], marker="D", s=42,
                                facecolor=col, edgecolor=t["text"], linewidth=0.6, zorder=6)
                    lbl_txt = f"{tr.category} {tr.entry_side}" if self.show_detail_labels else tr.no
                    u_dir = -1
                    u_y = tr.entry_price + u_dir * base_off
                    for px, py in placed:
                        if abs(ei - px) < max(n * 0.06, 8) and abs(u_y - py) < yrange * 0.075:
                            u_y += u_dir * yrange * 0.08
                    placed.append((ei, u_y))
                    ax1.annotate(
                        lbl_txt, xy=(ei, tr.entry_price),
                        xytext=(ei, u_y),
                        ha="center", va="top",
                        fontsize=7.0, fontweight="bold", color=col,
                        bbox=dict(boxstyle="round,pad=0.16", facecolor=t["chart_bg"],
                                  edgecolor=col, linewidth=0.65, alpha=0.92),
                        arrowprops=dict(arrowstyle="-", color=col, lw=0.6, alpha=0.6),
                        zorder=7,
                    )

        ax1.set_xlim(-3, max(n + 3, 20))
        ax1.set_ylim(lo_all - yrange * 0.14, hi_all + yrange * 0.16)
        ax1.set_ylabel("株価 (円)", color=t["muted"], fontsize=8.5)
        ax2.set_ylabel("出来高 (万株)", color=t["muted"], fontsize=8.5)
        ax1.tick_params(axis="x", labelbottom=False)

        if handles:
            ax1.legend(handles=handles, loc="lower left", bbox_to_anchor=(0.0, 1.01),
                       ncol=3, frameon=False, fontsize=8.5, labelcolor=t["sub"])

        # X ticks (handles delayed afternoon open like 12:42!)
        target_ticks = (
            {"09:00", "09:15", "09:30", "09:45", "10:00", "10:15", "10:30", "10:45", "11:00", "11:15", "11:30"}
            if self.session == "am"
            else (
                {"12:30", "13:00", "13:30", "14:00", "14:30", "15:00", "15:30"}
                if self.session == "pm"
                else {"09:00", "09:30", "10:00", "10:30", "11:00", "12:30", "13:00", "13:30", "14:00", "14:30", "15:00", "15:30"}
            )
        )
        if pm_first_time and pm_first_time != "12:30":
            target_ticks.add(pm_first_time)
        tick_pos, tick_lbl = [], []
        last_lbl = ""
        for i, ts in enumerate(df["time_str"]):
            if ts in target_ticks and ts != last_lbl:
                if self.session == "all" and ts == pm_first_time:
                    lbl = f"11:30/{ts}"
                else:
                    lbl = ts
                tick_pos.append(i)
                tick_lbl.append(lbl)
                last_lbl = ts
        if not tick_pos and n > 0:
            step = max(1, n // 6)
            tick_pos = list(range(0, n, step))
            tick_lbl = [df.iloc[i]["time_str"] for i in tick_pos]
        ax2.set_xticks(tick_pos)
        ax2.set_xticklabels(tick_lbl, color=t["muted"], fontsize=8.5)
        self.canvas.draw()


def main():
    folder = sys.argv[1] if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]) else None
    app = QApplication(sys.argv)
    win = CharteyWindow(initial_folder=folder)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()