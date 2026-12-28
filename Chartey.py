# -*- coding: utf-8 -*-
"""
Chartey — 今日のトレードを振り返ろう（v0.4.3）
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

from PySide6.QtCore import Qt, QTimer, QDir
from PySide6.QtGui import QIcon, QPixmap, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QFileSystemModel,
    QFrame, QHBoxLayout, QLabel, QMainWindow, QPushButton, QScrollArea,
    QSizePolicy, QSplitter, QTreeView, QVBoxLayout, QWidget,
)

def _configure_fonts() -> Tuple[List[str], str]:
    """Register and select verified Japanese fonts to prevent missing-glyph warnings."""
    candidate_files = [
        r"C:\Windows\Fonts\meiryo.ttc",
        r"C:\Windows\Fonts\YuGothM.ttc",
        r"C:\Windows\Fonts\YuGothR.ttc",
        r"C:\Windows\Fonts\BIZ-UDGothicR.ttc",
        r"C:\Windows\Fonts\msgothic.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/ipafont-gothic/ipagp.ttf",
    ]
    for fp in candidate_files:
        if os.path.exists(fp):
            try:
                fm.fontManager.addfont(fp)
            except Exception:
                pass

    installed = {f.name for f in fm.fontManager.ttflist}
    if os.name == "nt":
        preferred = [
            "Meiryo", "Yu Gothic", "BIZ UDGothic", "MS Gothic",
            "MS PGothic", "Noto Sans CJK JP", "DejaVu Sans",
        ]
    else:
        preferred = [
            "Noto Sans CJK JP", "IPAexGothic", "IPAPGothic",
            "VL Gothic", "TakaoPGothic", "DejaVu Sans",
        ]

    resolved = [name for name in preferred if name in installed]
    if not resolved:
        resolved = ["DejaVu Sans"]
    elif "DejaVu Sans" not in resolved:
        resolved.append("DejaVu Sans")

    matplotlib.rcParams["font.family"] = "sans-serif"
    matplotlib.rcParams["font.sans-serif"] = resolved
    matplotlib.rcParams["axes.unicode_minus"] = False
    qt_font = resolved[0] if resolved[0] != "DejaVu Sans" else ("Meiryo" if os.name == "nt" else "Noto Sans CJK JP")
    return resolved, qt_font


FONT_FAMILY, QT_FONT = _configure_fonts()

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
class LotClose:
    exit_time: str
    exit_side: str
    exit_price: float
    qty: int
    pnl: float


@dataclass
class LotItem:
    """One entry lot (建玉) with its (possibly partial) closes, for the trade log."""
    no: str
    entry_time: str
    entry_side: str
    entry_price: float
    qty: int
    category: str
    closes: List[LotClose] = field(default_factory=list)

    def closed_qty(self, cur_time: str = "99:99") -> int:
        return sum(c.qty for c in self.closes if c.exit_time <= cur_time)

    def realized_pnl(self, cur_time: str = "99:99") -> float:
        return sum(c.pnl for c in self.closes if c.exit_time <= cur_time)

    def remaining_qty(self, cur_time: str = "99:99") -> int:
        return self.qty - self.closed_qty(cur_time)

    def unrealized_pnl(self, cur_time: str, cur_close: float) -> float:
        rem = self.remaining_qty(cur_time)
        if rem <= 0:
            return 0.0
        diff = (cur_close - self.entry_price) if self.entry_side == "買" else (self.entry_price - cur_close)
        return diff * rem


# Repayment (返済) matching rules, mirroring Matsui Securities' setting.
REPAY_RULES = [
    ("fifo", "建日の古い順"),
    ("lifo", "建日の新しい順"),
    ("price_low", "買建：建単価が低い順、売建：建単価が高い順"),
    ("price_high", "買建：建単価が高い順、売建：建単価が低い順"),
]
REPAY_RULE_KEYS = [k for k, _ in REPAY_RULES]
REPAY_DISCLAIMER = (
    "返済の対応付けは、選択した返済ルールによる推定です。"
    "ポジションが複雑に入り組んでいる場合は、実際の返済対象や感覚と合わないことがあります。"
)


@dataclass
class FileEntry:
    path: str
    kind: str          # "stockchart" | "stockorder"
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
        if e.kind != "stockchart":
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


def _credit_bucket(cat: str) -> str:
    """Normalize credit category so 一日信用 / 半年(制度) / 無期限 never mix in FIFO."""
    if "一日" in cat:
        return "一日"
    if "半年" in cat or "制度" in cat:
        return "半年"
    if "無期限" in cat:
        return "無期限"
    return cat.replace("新規", "").replace("返済", "").strip("()（） ")


def pair_executions(execs: List[Execution], rule: str = "lifo") -> Tuple[List[TradeItem], List[LotItem]]:
    """Pair 新規 <-> 返済 separated by credit category, using the repayment rule.

    Returns (chart pieces, entry lots). Pieces split lots by matched quantity
    for chart lines; lots keep one row per 建玉 with partial closes for the log.
    The CSV does not say which lot a repayment closed, so matching is an
    estimate based on the selected rule (see REPAY_DISCLAIMER).
    """
    if rule not in REPAY_RULE_KEYS:
        rule = "lifo"
    open_buy: Dict[str, list] = {}   # bucket -> [{ex, rem, seq, lot}]
    open_sell: Dict[str, list] = {}
    items: List[TradeItem] = []
    lots: List[LotItem] = []

    def is_open(cat: str) -> bool:
        return "新規" in cat

    def is_close(cat: str) -> bool:
        return "返済" in cat

    def pick(pool: list, entry_side: str) -> int:
        """Index of the lot to repay next, per the selected rule."""
        if rule == "fifo":
            return min(range(len(pool)), key=lambda i: pool[i]["seq"])
        if rule == "lifo":
            return max(range(len(pool)), key=lambda i: pool[i]["seq"])
        # price rules: 買建 low-first / 売建 high-first, or the reverse
        low_first = (rule == "price_low") == (entry_side == "買")
        if low_first:
            return min(range(len(pool)), key=lambda i: (pool[i]["ex"].price, pool[i]["seq"]))
        return max(range(len(pool)), key=lambda i: (pool[i]["ex"].price, -pool[i]["seq"]))

    seq = 0
    for ex in execs:
        seq += 1
        bkt = _credit_bucket(ex.category)
        if is_open(ex.category):
            lot = LotItem(no="", entry_time=ex.time, entry_side=ex.side,
                          entry_price=ex.price, qty=ex.qty, category=ex.category)
            lots.append(lot)
            target = open_buy if ex.side == "買" else open_sell
            target.setdefault(bkt, []).append({"ex": ex, "rem": ex.qty, "seq": seq, "lot": lot})
        elif is_close(ex.category):
            rem = ex.qty
            target_map = open_sell if ex.side == "買" else open_buy
            entry_side = "売" if ex.side == "買" else "買"
            pool = target_map.get(bkt) or []
            while rem > 0 and pool:
                i = pick(pool, entry_side)
                entry = pool[i]
                entry_ex = entry["ex"]
                matched = min(rem, entry["rem"])
                if entry_ex.side == "買":
                    diff = ex.price - entry_ex.price
                else:
                    diff = entry_ex.price - ex.price
                pnl = diff * matched
                items.append(TradeItem(
                    no="", is_paired=True,
                    entry_time=entry_ex.time, entry_side=entry_ex.side,
                    entry_price=entry_ex.price, qty=matched,
                    category=entry_ex.category,
                    exit_time=ex.time, exit_side=ex.side, exit_price=ex.price,
                    diff=diff, pnl=pnl,
                ))
                entry["lot"].closes.append(LotClose(
                    exit_time=ex.time, exit_side=ex.side,
                    exit_price=ex.price, qty=matched, pnl=pnl))
                rem -= matched
                entry["rem"] -= matched
                if entry["rem"] == 0:
                    pool.pop(i)
            if rem > 0:
                items.append(TradeItem(
                    no="・", is_paired=False,
                    entry_time=ex.time, entry_side=ex.side,
                    entry_price=ex.price, qty=rem, category=ex.category,
                ))
        else:
            # 現物など（片側表示）
            items.append(TradeItem(
                no="現", is_paired=False,
                entry_time=ex.time, entry_side=ex.side,
                entry_price=ex.price, qty=ex.qty, category=ex.category,
            ))

    # Remaining open lots stay as one-sided chart markers
    for target_map in (open_buy, open_sell):
        for pool in target_map.values():
            for entry in pool:
                entry_ex = entry["ex"]
                items.append(TradeItem(
                    no="建", is_paired=False,
                    entry_time=entry_ex.time, entry_side=entry_ex.side,
                    entry_price=entry_ex.price, qty=entry["rem"],
                    category=entry_ex.category,
                ))

    items.sort(key=lambda t: (t.entry_time, t.exit_time or "99:99", 0 if t.is_paired else 1))
    lots.sort(key=lambda lot: lot.entry_time)
    for n, lot in enumerate(lots, 1):
        lot.no = f"#{n}"
    # Chart piece numbers follow their lot number where possible
    lot_no_by_entry = {(lot.entry_time, lot.entry_price, lot.entry_side): lot.no for lot in lots}
    seq_no = 1
    for it in items:
        if it.is_paired:
            it.no = lot_no_by_entry.get((it.entry_time, it.entry_price, it.entry_side), f"#{seq_no}")
            seq_no += 1
    return items, lots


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
    end_lbl = "前場引け" if session == "am" else ("大引け" if last["time_str"] >= "15:25" else "最終足")
    comments.append((last["time_str"], f"{end_lbl} {fmt_price(last['close'])}円"))
    return comments


# ── Main Window ──────────────────────────────────────────────────


class FolderPickerDialog(QDialog):
    """Tree-style folder picker matching Chartey theme with live CSV detection preview."""

    def __init__(self, start_dir: str, theme_name: str = "dark", parent=None):
        super().__init__(parent)
        self.setWindowTitle("CSVフォルダを選択")
        self.resize(560, 460)
        self.selected_path = start_dir if os.path.isdir(start_dir) else str(Path.home())

        t = THEMES.get(theme_name, THEMES["dark"])
        self.setStyleSheet(f"""
            QDialog {{ background: {t['bg']}; color: {t['text']}; font-family: '{QT_FONT}'; }}
            QLabel {{ color: {t['text']}; }}
            QLabel#muted {{ color: {t['muted']}; font-size: 12px; }}
            QLabel#preview {{ color: {t['accent']}; font-size: 12px; font-weight: bold; }}
            QTreeView {{
                background: {t['panel']}; color: {t['text']};
                border: 1px solid {t['border']}; border-radius: 6px;
                selection-background-color: {t['accent']}; selection-color: #FFFFFF;
                outline: 0;
            }}
            QTreeView::item {{ padding: 4px 2px; color: {t['text']}; }}
            QTreeView::item:selected {{
                background: {t['accent']}; color: #FFFFFF;
            }}
            QTreeView::item:selected:!active {{
                background: {t['accent']}; color: #FFFFFF;
            }}
            QPushButton {{
                background: {t['card']}; color: {t['text']};
                border: 1px solid {t['border']}; border-radius: 6px;
                padding: 6px 16px; font-weight: bold;
            }}
            QPushButton:hover {{ border-color: {t['accent']}; }}
            QPushButton#primary {{
                background: {t['accent']}; color: #FFFFFF; border-color: {t['accent']};
            }}
        """)

        vbox = QVBoxLayout(self)
        vbox.setContentsMargins(14, 14, 14, 14)
        vbox.setSpacing(10)

        hdr = QLabel("松井証券のCSV（stockchart / stockorder）を入れたフォルダを選択してください")
        hdr.setObjectName("muted")
        vbox.addWidget(hdr)

        self.model = QFileSystemModel(self)
        self.model.setFilter(QDir.Dirs | QDir.NoDotAndDotDot)
        self.model.setRootPath("")

        self.tree = QTreeView(self)
        self.tree.setModel(self.model)
        self.tree.setHeaderHidden(True)
        for col in (1, 2, 3):
            self.tree.hideColumn(col)
        self.tree.setAnimated(False)
        self.tree.setIndentation(18)

        idx = self.model.index(self.selected_path)
        if idx.isValid():
            self.tree.setCurrentIndex(idx)
            self.tree.expand(idx)
            self.tree.scrollTo(idx)

        self.tree.selectionModel().currentChanged.connect(self._on_selected)
        vbox.addWidget(self.tree, 1)

        self.path_lbl = QLabel(self.selected_path)
        self.path_lbl.setWordWrap(True)
        vbox.addWidget(self.path_lbl)

        self.preview_lbl = QLabel("")
        self.preview_lbl.setObjectName("preview")
        vbox.addWidget(self.preview_lbl)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        b_cancel = QPushButton("キャンセル")
        b_cancel.clicked.connect(self.reject)
        b_ok = QPushButton("このフォルダを選択")
        b_ok.setObjectName("primary")
        b_ok.clicked.connect(self.accept)
        btn_row.addWidget(b_cancel)
        btn_row.addWidget(b_ok)
        vbox.addLayout(btn_row)

        self._update_preview(self.selected_path)

    def _on_selected(self, current, _previous):
        p = self.model.filePath(current)
        if p and os.path.isdir(p):
            self.selected_path = p
            self.path_lbl.setText(p)
            self._update_preview(p)

    def _update_preview(self, folder: str):
        try:
            charts = 0
            orders = 0
            for fp in Path(folder).glob("*.csv"):
                nm = fp.name.lower()
                if nm.startswith("stockchart"):
                    charts += 1
                elif nm.startswith("stockorder"):
                    orders += 1
            if charts > 0 or orders > 0:
                self.preview_lbl.setText(
                    f"検出された松井CSV: 1分足(stockchart) {charts}件 / 注文照会(stockorder) {orders}件"
                )
            else:
                self.preview_lbl.setText("このフォルダにはまだ対象CSVが見つかりません（空フォルダでも選択可能）")
        except Exception:
            self.preview_lbl.setText("")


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
        self.lots_all: List[LotItem] = []
        self.repay_rule = self.cfg.get("repay_rule", "lifo")
        if self.repay_rule not in REPAY_RULE_KEYS:
            self.repay_rule = "lifo"

        self.session = "all"
        self.show_auto = True
        self.show_detail_labels = True
        self.show_ma_vwap = True
        self.show_ref_line = False
        self.show_daily_candle = True

        # Replay & Viewport (Zoom/Pan/Hover) state
        self.replay_idx: Optional[int] = None
        self.view_bars: Optional[int] = None      # None = full session; int = fixed candle count
        self.view_right: Optional[float] = None   # Right edge X when manually panned
        self.auto_follow: bool = True             # Auto-follow right edge when stepping/replaying
        self._pan_active: bool = False
        self._pan_start_x: float = 0.0
        self._pan_start_right: float = 0.0
        self._current_df: pd.DataFrame = pd.DataFrame()
        self._current_trades: List[TradeItem] = []
        self._ax1 = None
        self._ax2 = None
        self._axd = None
        self._daily_ohlc = None
        self._hover_points: List[Tuple[float, float, str, str]] = []
        self._hover_annot = None
        self._last_xlim: Tuple[float, float] = (-2.0, 60.0)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._on_replay_tick)

        self.icon_path = resolve_icon_path()
        self.setWindowTitle("Chartey v0.4.3 — 今日のトレードを振り返ろう")
        if self.icon_path:
            self.setWindowIcon(QIcon(self.icon_path))
        self.resize(1460, 880)

        self._build_ui()
        self._setup_shortcuts()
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
        self.canvas.setFocusPolicy(Qt.ClickFocus)
        self.canvas.mpl_connect("scroll_event", self._on_canvas_scroll)
        self.canvas.mpl_connect("button_press_event", self._on_canvas_press)
        self.canvas.mpl_connect("button_release_event", self._on_canvas_release)
        self.canvas.mpl_connect("motion_notify_event", self._on_canvas_motion)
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

        repay_cap = QLabel("返済ルール")
        repay_cap.setObjectName("field_cap")
        bot_hbox.addWidget(repay_cap)
        self.repay_combo = QComboBox()
        self.repay_combo.setObjectName("combo")
        for key, label in REPAY_RULES:
            self.repay_combo.addItem(label, key)
        self.repay_combo.setCurrentIndex(REPAY_RULE_KEYS.index(self.repay_rule))
        self.repay_combo.setFixedWidth(150)
        self.repay_combo.setToolTip(
            "松井証券の信用返済ルールに合わせた対応付けの切替。\n" + REPAY_DISCLAIMER)
        self.repay_combo.currentIndexChanged.connect(self._on_repay_rule_changed)
        bot_hbox.addWidget(self.repay_combo)

        self.daily_btn = QPushButton("日足")
        self.daily_btn.setObjectName("chip_active")
        self.daily_btn.setToolTip("左端の形成中日足ローソクの表示切替")
        self.daily_btn.clicked.connect(self.toggle_daily_candle)
        self.lbl_btn = QPushButton("詳細ラベル")
        self.lbl_btn.setObjectName("chip_active")
        self.lbl_btn.clicked.connect(self.toggle_detail_labels)
        self.ma_btn = QPushButton("VWAP/MA")
        self.ma_btn.setObjectName("chip_active")
        self.ma_btn.clicked.connect(self.toggle_ma_vwap)
        self.ref_btn = QPushButton("基準線")
        self.ref_btn.setObjectName("tool_btn")
        self.ref_btn.clicked.connect(self.toggle_ref_line)
        self.zoom_reset_btn = QPushButton("全体表示")
        self.zoom_reset_btn.setObjectName("tool_btn")
        self.zoom_reset_btn.setToolTip("ズームをリセットして全体表示に戻す (0キー / ダブルクリック)")
        self.zoom_reset_btn.clicked.connect(self.reset_zoom)
        for b in (self.daily_btn, self.lbl_btn, self.ma_btn, self.ref_btn, self.zoom_reset_btn):
            bot_hbox.addWidget(b)

        # Keep focus off push buttons so Space / Arrow shortcuts always drive replay smoothly
        for btn in self.findChildren(QPushButton):
            btn.setFocusPolicy(Qt.NoFocus)
        for cb in self.findChildren(QComboBox):
            cb.setFocusPolicy(Qt.ClickFocus)

        main_vbox.addWidget(self.botbar)

    def _setup_shortcuts(self):
        shortcuts = [
            (Qt.Key_Right, lambda: self.replay_step(1)),
            (Qt.Key_D, lambda: self.replay_step(1)),
            (Qt.Key_Left, lambda: self.replay_step(-1)),
            (Qt.Key_A, lambda: self.replay_step(-1)),
            (Qt.Key_Space, self.toggle_replay),
            (Qt.Key_Home, self.replay_start),
            (Qt.Key_End, self.replay_end),
            (Qt.Key_Plus, lambda: self.zoom_by(0.8)),
            (Qt.Key_Equal, lambda: self.zoom_by(0.8)),
            (Qt.Key_Minus, lambda: self.zoom_by(1.25)),
            (Qt.Key_0, self.reset_zoom),
        ]
        self._shortcuts = []
        for key, fn in shortcuts:
            sc = QShortcut(QKeySequence(key), self)
            sc.setContext(Qt.WindowShortcut)
            sc.activated.connect(fn)
            self._shortcuts.append(sc)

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
        popup_qss = f"""
            QAbstractItemView {{
                background: {t['panel']}; color: {t['text']};
                border: 1px solid {t['border']};
                selection-background-color: {t['accent']}; selection-color: #FFFFFF;
                outline: 0;
            }}
            QAbstractItemView::item {{ padding: 5px 8px; color: {t['text']}; }}
            QAbstractItemView::item:selected {{
                background: {t['accent']}; color: #FFFFFF;
            }}
        """
        for cb in self.findChildren(QComboBox):
            cb.view().setStyleSheet(popup_qss)

    def toggle_theme(self):
        self.theme_name = "light" if self.theme_name == "dark" else "dark"
        self.cfg["theme"] = self.theme_name
        save_config(self.cfg)
        self.apply_theme()
        self.refresh_view()

    # ── Folder Scan & Load ───────────────────────────────────────

    def choose_folder(self):
        dlg = FolderPickerDialog(self.folder, theme_name=self.theme_name, parent=self)
        if dlg.exec() == QDialog.Accepted and dlg.selected_path:
            d = dlg.selected_path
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

        n_chart = sum(1 for e in self.entries if e.kind == "stockchart")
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
        self.trades_all, self.lots_all = pair_executions(self.execs_all, self.repay_rule)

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

    def _update_pnl_banner(self, cur_time: str = "99:99", cur_close: Optional[float] = None):
        """Day PnL banner: realized up to cur_time plus unrealized on open lots.

        Unrealized is valued at the last displayed 1-minute close; fees and
        margin interest are not included.
        """
        closes = [c for lot in self.lots_all for c in lot.closes if c.exit_time <= cur_time]
        realized = sum(c.pnl for c in closes)
        wins = sum(1 for c in closes if c.pnl > 0)
        losses = sum(1 for c in closes if c.pnl < 0)
        draws = sum(1 for c in closes if c.pnl == 0)
        n_p = len(closes)
        open_lots = [lot for lot in self.lots_all
                     if lot.entry_time <= cur_time and lot.remaining_qty(cur_time) > 0]
        unrealized = (sum(lot.unrealized_pnl(cur_time, cur_close) for lot in open_lots)
                      if cur_close is not None else 0.0)
        total_pnl = realized + unrealized
        unpaired_n = sum(1 for t in self.trades_all if not t.is_paired and t.no != "建")

        if not self.execs_all:
            self.pnl_box.setObjectName("pnl_box_flat")
            self.pnl_val.setObjectName("pnl_val_flat")
            self.pnl_val.setText("—")
            self.pnl_sub.setText("約定データなし（1分足のみ表示）")
        elif n_p == 0 and not open_lots:
            self.pnl_box.setObjectName("pnl_box_flat")
            self.pnl_val.setObjectName("pnl_val_flat")
            self.pnl_val.setText("—")
            self.pnl_sub.setText(f"片側取引 {unpaired_n}件（損益対象外）")
        else:
            if total_pnl > 0:
                self.pnl_box.setObjectName("pnl_box_win")
                self.pnl_val.setObjectName("pnl_val_win")
            elif total_pnl < 0:
                self.pnl_box.setObjectName("pnl_box_loss")
                self.pnl_val.setObjectName("pnl_val_loss")
            else:
                self.pnl_box.setObjectName("pnl_box_flat")
                self.pnl_val.setObjectName("pnl_val_flat")
            self.pnl_val.setText(f"{total_pnl:+,.0f} 円" if total_pnl != 0 else "0 円")
            parts = [f"確定 {realized:+,.0f}円"]
            if open_lots:
                parts.append(f"含み {unrealized:+,.0f}円（保有{len(open_lots)}件）")
            if n_p:
                wr = wins / n_p * 100.0
                stat = f"{n_p}戦 {wins}勝 {losses}敗"
                if draws:
                    stat += f" {draws}分"
                stat += f" (勝率 {wr:.1f}%)"
                parts.append(stat)
            if unpaired_n:
                parts.append(f"片側{unpaired_n}件")
            self.pnl_sub.setText("  ".join(parts))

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
        self.view_bars = None
        self.view_right = None
        self.auto_follow = True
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

    def _on_repay_rule_changed(self, _idx: int):
        key = self.repay_combo.currentData()
        if not key or key == self.repay_rule:
            return
        self.repay_rule = key
        self.cfg["repay_rule"] = key
        save_config(self.cfg)
        if self.execs_all:
            self.trades_all, self.lots_all = pair_executions(self.execs_all, self.repay_rule)
            self._update_pnl_banner()
            self.refresh_view()

    def toggle_daily_candle(self):
        self.show_daily_candle = not self.show_daily_candle
        self.daily_btn.setObjectName("chip_active" if self.show_daily_candle else "tool_btn")
        self.daily_btn.style().unpolish(self.daily_btn)
        self.daily_btn.style().polish(self.daily_btn)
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

    def _ensure_replay_zoom(self):
        """Use a fixed 60-bar viewport during replay so candle width stays constant."""
        if self.view_bars is None:
            self.view_bars = 60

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
            self._ensure_replay_zoom()
            self.auto_follow = True
            self._update_timer_interval()
            self.timer.start()
            self.play_btn.setText("⏸ 停止")
            self.refresh_view()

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
            self._ensure_replay_zoom()
            self.auto_follow = True
            self.view_right = None
            self.refresh_view()

    def replay_end(self):
        self.timer.stop()
        self.play_btn.setText("▶ リプレイ")
        self.replay_idx = None
        self.auto_follow = True
        self.view_right = None
        self.refresh_view()

    def replay_step(self, delta: int):
        n = self._base_len()
        if n == 0:
            return
        self.timer.stop()
        self.play_btn.setText("▶ リプレイ")
        if self.replay_idx is None:
            cur = n
            if delta < 0:
                self._ensure_replay_zoom()
        else:
            cur = self.replay_idx
            self._ensure_replay_zoom()
        self.replay_idx = max(1, min(cur + delta, n))
        self.refresh_view()

    def reset_zoom(self):
        self.view_bars = None
        self.view_right = None
        self.auto_follow = True
        if len(self._current_df) > 0:
            self._draw_chart(self._current_df, self._current_trades)

    def zoom_by(self, factor: float, anchor_x: Optional[float] = None):
        n = len(self._current_df)
        if n == 0:
            return
        x_lo, x_hi = self._last_xlim
        cur_span = max(x_hi - x_lo, 10.0)
        max_span = max(n + 6, 30)
        new_span = int(round(max(18.0, min(cur_span * factor, float(max_span)))))
        if new_span >= max_span - 1 and factor > 1.0:
            self.reset_zoom()
            return

        self.view_bars = new_span
        if anchor_x is not None and x_lo <= anchor_x <= x_hi:
            frac = (anchor_x - x_lo) / cur_span
            new_lo = anchor_x - frac * new_span
            new_hi = new_lo + new_span
            if new_hi >= n + 1.5:
                self.auto_follow = True
                self.view_right = None
            else:
                self.auto_follow = False
                self.view_right = max(float(new_span - 2), min(new_hi, float(n + 3)))
        else:
            if self.auto_follow:
                self.view_right = None
            elif self.view_right is not None:
                self.view_right = max(float(new_span - 2), min(self.view_right, float(n + 3)))
        self._draw_chart(self._current_df, self._current_trades)

    def _on_canvas_scroll(self, event):
        if event.inaxes not in (self._ax1, self._ax2) or len(self._current_df) == 0:
            return
        step = getattr(event, "step", 0)
        if step == 0:
            step = 1 if event.button == "up" else -1
        factor = 0.8 if step > 0 else 1.25
        self.zoom_by(factor, anchor_x=event.xdata)

    def _on_canvas_press(self, event):
        if event.inaxes not in (self._ax1, self._ax2) or len(self._current_df) == 0:
            return
        if event.dblclick:
            self.reset_zoom()
            return
        if event.button == 1 and event.xdata is not None:
            self._pan_active = True
            self._pan_start_x = float(event.xdata)
            self._pan_start_right = float(self._last_xlim[1])

    def _on_canvas_release(self, _event):
        self._pan_active = False

    def _on_canvas_motion(self, event):
        if len(self._current_df) == 0:
            return
        if self._pan_active and event.xdata is not None and self.view_bars is not None:
            dx = float(event.xdata) - self._pan_start_x
            n = len(self._current_df)
            span = float(self.view_bars)
            new_right = self._pan_start_right - dx
            min_right = span - 2.0
            max_right = float(max(n + 3, int(span - 2)))
            new_right = max(min_right, min(new_right, max_right))
            if new_right >= n + 1.5:
                self.auto_follow = True
                self.view_right = None
            else:
                self.auto_follow = False
                self.view_right = new_right
            self._draw_chart(self._current_df, self._current_trades)
            return

        # Hover tooltip on trade markers
        if self._ax1 is None or self._hover_annot is None or not self._hover_points:
            return
        if event.inaxes != self._ax1 or event.xdata is None or event.ydata is None:
            if self._hover_annot.get_visible():
                self._hover_annot.set_visible(False)
                self.canvas.draw_idle()
            return

        x_lo, x_hi = self._ax1.get_xlim()
        y_lo, y_hi = self._ax1.get_ylim()
        xr = max(x_hi - x_lo, 1.0)
        yr = max(y_hi - y_lo, 1.0)
        best = None
        best_d = 0.045
        for px, py, tip, col in self._hover_points:
            d = (((px - event.xdata) / xr) ** 2 + ((py - event.ydata) / yr) ** 2) ** 0.5
            if d < best_d:
                best_d = d
                best = (px, py, tip, col)

        if best is not None:
            _px, _py, tip, col = best
            self._hover_annot.set_text(tip)
            self._hover_annot.get_bbox_patch().set_edgecolor(col)
            if not self._hover_annot.get_visible():
                self._hover_annot.set_visible(True)
            self.canvas.draw_idle()
        elif self._hover_annot.get_visible():
            self._hover_annot.set_visible(False)
            self.canvas.draw_idle()

    # ── Rendering ────────────────────────────────────────────────

    def refresh_view(self):
        df_v, tr_v = self._filtered_df_and_trades()
        if len(df_v) > 0:
            self._update_pnl_banner(
                cur_time=df_v.iloc[-1]["time_str"],
                cur_close=float(df_v.iloc[-1]["close"]))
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
        self.msg_title.setText("トレードログ")

        events = []
        if self.show_auto and len(df_v) > 0:
            for tm, msg in generate_auto_comments(df_v, self.session):
                events.append((tm, 0, "auto", (tm, msg)))
        cur_time_ev = df_v.iloc[-1]["time_str"] if len(df_v) > 0 else "99:99"
        for lot in self.lots_all:
            if self.session == "am" and lot.entry_time > "11:30":
                continue
            if self.session == "pm" and lot.entry_time < "12:30":
                continue
            if self.replay_idx is not None and lot.entry_time > cur_time_ev:
                continue
            events.append((lot.entry_time, 1, "lot", lot))
        for tr in tr_v:
            if not tr.is_paired and tr.no in ("現", "・"):
                events.append((tr.entry_time, 1, "trade", tr))
        events.sort(key=lambda e: (e[0], e[1]))

        if not events:
            lbl = QLabel("表示するデータがありません。\nフォルダと銘柄・日付を選んで「読み込み」を押してください。")
            lbl.setWordWrap(True)
            lbl.setStyleSheet(f"color: {t['muted']}; font-size: 11px; padding: 12px;")
            self.msg_list_vbox.addWidget(lbl)
            self.msg_list_vbox.addStretch(1)
            return

        cur_time = df_v.iloc[-1]["time_str"] if len(df_v) > 0 else "99:99"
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
            elif kind == "lot":
                lot: LotItem = payload
                cur_close = float(df_v.iloc[-1]["close"]) if len(df_v) > 0 else None
                closed_q = lot.closed_qty(cur_time)
                rem_q = lot.remaining_qty(cur_time)
                realized = lot.realized_pnl(cur_time)
                unreal = lot.unrealized_pnl(cur_time, cur_close) if cur_close is not None else 0.0
                total = realized + unreal
                cum += realized
                c_fg = t["win_fg"] if total > 0 else (t["loss_fg"] if total < 0 else t["muted"])
                head_txt = f"{lot.no}  {lot.entry_time}〜  {lot.qty}株 [{lot.category}]"
                if rem_q > 0 and closed_q == 0:
                    pnl_txt = f"含み {unreal:+,.0f}円" if cur_close is not None else "保有中"
                    detail_txt = (
                        f"{lot.entry_side} {fmt_price(lot.entry_price)}円 → 現在 {fmt_price(cur_close)}円"
                        f"（保有中 {rem_q}株）" if cur_close is not None
                        else f"{lot.entry_side} {fmt_price(lot.entry_price)}円（保有中 {rem_q}株）"
                    )
                elif rem_q > 0:
                    pnl_txt = f"合計 {total:+,.0f}円"
                    detail_txt = (
                        f"{lot.entry_side} {fmt_price(lot.entry_price)}円｜"
                        f"決済済 {closed_q}株 確定 {realized:+,.0f}円／"
                        f"残 {rem_q}株 含み {unreal:+,.0f}円（現在 {fmt_price(cur_close)}円）"
                        if cur_close is not None else
                        f"{lot.entry_side} {fmt_price(lot.entry_price)}円｜"
                        f"決済済 {closed_q}株 確定 {realized:+,.0f}円／残 {rem_q}株 保有中"
                    )
                else:
                    last_exit = max(c.exit_time for c in lot.closes)
                    head_txt = f"{lot.no}  {lot.entry_time}→{last_exit}  {lot.qty}株 [{lot.category}]"
                    pnl_txt = f"{realized:+,.0f}円" if realized != 0 else "0円"
                    if len(lot.closes) == 1:
                        c0 = lot.closes[0]
                        diff = c0.pnl / c0.qty if c0.qty else 0.0
                        detail_txt = (
                            f"{lot.entry_side} {fmt_price(lot.entry_price)} → {c0.exit_side} {fmt_price(c0.exit_price)}  "
                            f"({diff:+.0f}円)   累計 {cum:+,.0f}円"
                        )
                    else:
                        detail_txt = (
                            f"{lot.entry_side} {fmt_price(lot.entry_price)}円 → 返済{len(lot.closes)}回で全決済"
                            f"   累計 {cum:+,.0f}円"
                        )
            else:
                tr: TradeItem = payload
                c_fg = t["warn_fg"]
                head_txt = f"[{tr.category}]  {tr.entry_time}  {tr.qty}株"
                pnl_txt = "片側"
                detail_txt = f"{tr.entry_side} {fmt_price(tr.entry_price)}円（損益対象外）"
            if kind != "auto":
                card = QFrame()
                card.setMinimumHeight(46)
                card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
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

    @staticmethod
    def _estimate_label_width_bars(text: str, view_span: float, fontsize: float = 7.2) -> float:
        """Estimate horizontal label box footprint in bar units (accounts for full-width Japanese chars)."""
        eff_chars = sum(1.75 if ord(ch) > 127 else 1.0 for ch in text)
        # Approximate ~0.0085 of axes width per ASCII char at 7.2pt on a ~1000px chart
        return max(view_span * (eff_chars * (fontsize / 7.2) * 0.0092 + 0.022), 2.4)

    def _compute_xlim(self, n: int) -> Tuple[float, float]:
        if self.view_bars is None:
            return (-2.5, float(max(n + 2.5, 20.0)))
        w = float(self.view_bars)
        if self.auto_follow or self.view_right is None:
            if n <= w - 3.0:
                return (-2.0, w - 2.0)
            return (float(n) - w + 3.0, float(n) + 3.0)
        x_hi = max(w - 2.0, min(self.view_right, float(max(n + 3, int(w - 2)))))
        return (x_hi - w, x_hi)

    def _place_trade_labels(
        self,
        ax1,
        df: pd.DataFrame,
        tr_v: List[TradeItem],
        tmap: Dict[str, int],
        x_lo: float,
        x_hi: float,
        vis_lo: float,
        vis_hi: float,
        vis_yrange: float,
        t: dict,
    ) -> Tuple[float, float]:
        """Place trade markers and strictly non-overlapping, candle-free labels with leader lines."""
        highs = df["high"].values
        lows = df["low"].values
        n = len(df)
        view_span = max(x_hi - x_lo, 10.0)
        h_box = vis_yrange * 0.068
        pad_y = vis_yrange * 0.032
        lane_step = h_box * 1.20

        # Collect marker visuals & label jobs (sorted left-to-right for deterministic packing)
        label_jobs = []
        self._hover_points = []

        for tr in tr_v:
            ei = tmap.get(tr.entry_time)
            if tr.is_paired:
                xi = tmap.get(tr.exit_time)
                col = t["win_fg"] if tr.pnl > 0 else (t["loss_fg"] if tr.pnl < 0 else t["muted"])
                pnl_s = f"{tr.pnl:+,.0f}円" if tr.pnl != 0 else "±0円"
                tip = (
                    f"{tr.no} [{tr.category}] {tr.entry_side}{tr.qty}株  "
                    f"IN {tr.entry_time} @{tr.entry_price:,.1f} -> OUT {tr.exit_time} @{tr.exit_price:,.1f}  "
                    f"損益: {pnl_s}"
                )
                if ei is not None and xi is not None:
                    ax1.plot([ei, xi], [tr.entry_price, tr.exit_price],
                             color=col, linewidth=1.5, alpha=0.9, zorder=5)
                    ax1.scatter([ei], [tr.entry_price], marker="^", s=42,
                                facecolor=t["accent"], edgecolor=t["text"], linewidth=0.6, zorder=6)
                    ax1.scatter([xi], [tr.exit_price], marker="v", s=42,
                                facecolor=col, edgecolor=t["text"], linewidth=0.6, zorder=6)
                    self._hover_points.append((float(ei), float(tr.entry_price), tip, col))
                    self._hover_points.append((float(xi), float(tr.exit_price), tip, col))
                    if x_lo - 1.0 <= xi <= x_hi + 1.0:
                        short_pnl = f"{tr.pnl:+,.0f}" if tr.pnl != 0 else "0"
                        lbl_txt = f"{tr.no} {short_pnl}" if self.show_detail_labels else tr.no
                        label_jobs.append((float(xi), float(tr.exit_price), lbl_txt, col))
                elif ei is not None:
                    # Replay is between entry and exit: show live open position marker
                    ax1.scatter([ei], [tr.entry_price], marker="^", s=44,
                                facecolor=t["accent"], edgecolor=t["text"], linewidth=0.7, zorder=6)
                    open_tip = f"{tr.no} [{tr.category}] {tr.entry_side}{tr.qty}株  IN {tr.entry_time} @{tr.entry_price:,.1f} (保有中)"
                    self._hover_points.append((float(ei), float(tr.entry_price), open_tip, t["accent"]))
                    if x_lo - 1.0 <= ei <= x_hi + 1.0:
                        lbl_txt = f"{tr.no} IN" if self.show_detail_labels else tr.no
                        label_jobs.append((float(ei), float(tr.entry_price), lbl_txt, t["accent"]))
            else:
                if ei is not None:
                    col = t["warn_fg"]
                    ax1.scatter([ei], [tr.entry_price], marker="D", s=42,
                                facecolor=col, edgecolor=t["text"], linewidth=0.6, zorder=6)
                    tip = f"{tr.no} [{tr.category}] {tr.entry_side}{tr.qty}株  {tr.entry_time} @{tr.entry_price:,.1f} (未決済/単独)"
                    self._hover_points.append((float(ei), float(tr.entry_price), tip, col))
                    if x_lo - 1.0 <= ei <= x_hi + 1.0:
                        lbl_txt = f"{tr.no} {tr.entry_side}" if self.show_detail_labels else tr.no
                        label_jobs.append((float(ei), float(tr.entry_price), lbl_txt, col))

        label_jobs.sort(key=lambda item: (item[0], item[1]))

        placed_boxes: List[Tuple[float, float, float, float]] = []  # (x0, x1, y0, y1)
        min_y_used = vis_lo
        max_y_used = vis_hi
        mid_y = 0.5 * (vis_lo + vis_hi)

        def overlaps_any(x0: float, x1: float, y0: float, y1: float) -> bool:
            gap_x = view_span * 0.008
            gap_y = vis_yrange * 0.012
            for px0, px1, py0, py1 in placed_boxes:
                if (x0 - gap_x) < px1 and (x1 + gap_x) > px0 and (y0 - gap_y) < py1 and (y1 + gap_y) > py0:
                    return True
            return False

        def candle_bounds(x0: float, x1: float) -> Tuple[float, float]:
            i0 = max(0, int(np.floor(x0 - 0.6)))
            i1 = min(n, int(np.ceil(x1 + 0.6)) + 1)
            if i0 >= i1:
                return vis_lo, vis_hi
            return float(np.min(lows[i0:i1])), float(np.max(highs[i0:i1]))

        for ax_x, ax_y, lbl_txt, col in label_jobs:
            w_box = self._estimate_label_width_bars(lbl_txt, view_span, fontsize=7.2)
            # Prefer side where anchor sits closer to the local candle envelope (shorter leader line)
            pref_side = 1 if ax_y >= mid_y else -1
            sides = [pref_side, -pref_side]
            x_offsets = [0.0, 0.35 * w_box, -0.35 * w_box, 0.70 * w_box, -0.70 * w_box]

            chosen = None
            for lane in range(0, 12):
                for side in sides:
                    for dx in x_offsets:
                        cx = ax_x + dx
                        # Keep label within visible horizontal window
                        cx = max(x_lo + w_box * 0.52, min(cx, x_hi - w_box * 0.52))
                        x0 = cx - w_box * 0.5
                        x1 = cx + w_box * 0.5
                        c_lo, c_hi = candle_bounds(x0, x1)
                        if side > 0:
                            y0 = c_hi + pad_y + lane * lane_step
                            y1 = y0 + h_box
                        else:
                            y1 = c_lo - pad_y - lane * lane_step
                            y0 = y1 - h_box
                        if not overlaps_any(x0, x1, y0, y1):
                            chosen = (cx, x0, x1, y0, y1, side)
                            break
                    if chosen is not None:
                        break
                if chosen is not None:
                    break

            if chosen is None:
                # Fallback: stack above max_y_used
                cx = max(x_lo + w_box * 0.52, min(ax_x, x_hi - w_box * 0.52))
                x0, x1 = cx - w_box * 0.5, cx + w_box * 0.5
                y0 = max_y_used + pad_y
                y1 = y0 + h_box
                chosen = (cx, x0, x1, y0, y1, 1)

            cx, x0, x1, y0, y1, side = chosen
            placed_boxes.append((x0, x1, y0, y1))
            min_y_used = min(min_y_used, y0)
            max_y_used = max(max_y_used, y1)

            y_anchor = y0 if side > 0 else y1
            va = "bottom" if side > 0 else "top"
            ax1.annotate(
                lbl_txt,
                xy=(ax_x, ax_y),
                xytext=(cx, y_anchor),
                ha="center",
                va=va,
                fontsize=7.2,
                fontweight="bold",
                color=col,
                bbox=dict(
                    boxstyle="round,pad=0.20",
                    facecolor=t["chart_bg"],
                    edgecolor=col,
                    linewidth=0.75,
                    alpha=0.95,
                ),
                arrowprops=dict(
                    arrowstyle="-",
                    color=col,
                    lw=0.75,
                    alpha=0.65,
                    shrinkA=2,
                    shrinkB=3,
                ),
                zorder=8,
            )

        return min_y_used, max_y_used

    def _draw_chart(self, df: pd.DataFrame, tr_v: List[TradeItem]):
        self._current_df = df
        self._current_trades = tr_v
        self._ax1 = None
        self._ax2 = None
        self._axd = None
        self._daily_ohlc = None
        self._hover_annot = None
        self._hover_points = []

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
        x_lo, x_hi = self._compute_xlim(n)
        self._last_xlim = (x_lo, x_hi)

        # Compute visible candle slice for dynamic Y-axis fit
        vis_i0 = max(0, int(np.floor(x_lo)))
        vis_i1 = min(n, int(np.ceil(x_hi)) + 1)
        df_vis = df.iloc[vis_i0:vis_i1] if vis_i0 < vis_i1 else df
        vis_lo = float(df_vis["low"].min())
        vis_hi = float(df_vis["high"].max())
        vis_yrange = max(vis_hi - vis_lo, 10.0)
        min_body = vis_yrange * 0.004

        axd = None
        if self.show_daily_candle:
            # Narrow strip at the far left for the forming daily candle,
            # sharing the price scale with the 1-minute chart.
            gs = self.fig.add_gridspec(2, 2, height_ratios=[3.2, 1.0],
                                       width_ratios=[0.034, 1.0],
                                       hspace=0.14, wspace=0.012,
                                       left=0.072, right=0.985, top=0.915, bottom=0.075)
            ax1 = self.fig.add_subplot(gs[0, 1])
            ax2 = self.fig.add_subplot(gs[1, 1], sharex=ax1)
            axd = self.fig.add_subplot(gs[0, 0], sharey=ax1)
        else:
            gs = self.fig.add_gridspec(2, 1, height_ratios=[3.2, 1.0], hspace=0.14,
                                       left=0.072, right=0.985, top=0.915, bottom=0.075)
            ax1 = self.fig.add_subplot(gs[0])
            ax2 = self.fig.add_subplot(gs[1], sharex=ax1)
        self._ax1 = ax1
        self._ax2 = ax2
        self._axd = axd

        for ax in (ax1, ax2):
            ax.set_facecolor(t["chart_bg"])
            ax.grid(True, color=t["grid"], linewidth=0.8)
            ax.tick_params(colors=t["muted"], labelsize=8.5)
            for sp in ax.spines.values():
                sp.set_color(t["border"])

        opens = df["open"].values
        highs = df["high"].values
        lows = df["low"].values
        closes = df["close"].values
        vols = df["volume"].values

        for i in range(vis_i0, vis_i1):
            col = t["up"] if closes[i] >= opens[i] else t["down"]
            ax1.plot([i, i], [lows[i], highs[i]], color=col, linewidth=0.9, zorder=2)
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

        # Trade markers & zero-overlap, candle-free labels
        tmap = {ts: idx for idx, ts in enumerate(df["time_str"])}
        min_y_used, max_y_used = self._place_trade_labels(
            ax1, df, tr_v, tmap, x_lo, x_hi, vis_lo, vis_hi, vis_yrange, t
        )

        # Floating hover tooltip (top-right inside axes, hidden until marker hover)
        self._hover_annot = ax1.text(
            0.992, 0.972, "",
            transform=ax1.transAxes, ha="right", va="top",
            fontsize=8.2, fontweight="bold", color=t["text"],
            bbox=dict(boxstyle="round,pad=0.35", facecolor=t["card"],
                      edgecolor=t["accent"], linewidth=1.0, alpha=0.96),
            visible=False, zorder=15,
        )

        # Zoom / follow status badge (top-right above chart)
        if self.view_bars is not None:
            mode_txt = f"ズーム: {self.view_bars}本幅  ({'追従' if self.auto_follow else '手動スクロール'})  | ホイール:ズーム / ドラッグ:移動 / ダブルクリック:全体"
        else:
            mode_txt = "全体表示  | ホイール:ズーム / 矢印キー:1分送り / Space:再生"
        ax1.text(
            1.0, 1.02, mode_txt,
            transform=ax1.transAxes, ha="right", va="bottom",
            fontsize=7.8, color=t["muted"],
        )

        ax1.set_xlim(x_lo, x_hi)
        y_pad_lo = vis_yrange * 0.08
        y_pad_hi = vis_yrange * 0.10
        ax1.set_ylim(min(vis_lo - y_pad_lo, min_y_used - vis_yrange * 0.045),
                     max(vis_hi + y_pad_hi, max_y_used + vis_yrange * 0.055))
        # Forming daily candle at the far left: built from the day's 1-minute
        # bars up to the last displayed minute, so replay shows the daily
        # candle exactly as it stood at that moment (no look-ahead).
        if axd is not None:
            cur_time = df.iloc[-1]["time_str"]
            day = self.df_all[self.df_all["time_str"] <= cur_time] if len(self.df_all) else df
            if len(day) == 0:
                day = df
            d_open = float(day.iloc[0]["open"])
            d_high = float(day["high"].max())
            d_low = float(day["low"].min())
            d_close = float(day.iloc[-1]["close"])
            self._daily_ohlc = (d_open, d_high, d_low, d_close)
            d_col = t["up"] if d_close >= d_open else t["down"]
            axd.set_facecolor(t["chart_bg"])
            axd.grid(True, axis="y", color=t["grid"], linewidth=0.8)
            axd.set_xlim(0.0, 1.0)
            axd.set_xticks([])
            axd.tick_params(colors=t["muted"], labelsize=8.5)
            for sp in axd.spines.values():
                sp.set_color(t["border"])
            axd.plot([0.5, 0.5], [d_low, d_high], color=d_col, linewidth=1.6, zorder=2)
            d_body_lo = min(d_open, d_close)
            d_body_h = max(abs(d_close - d_open), min_body)
            axd.add_patch(Rectangle((0.22, d_body_lo), 0.56, d_body_h,
                                    facecolor=d_col, edgecolor=d_col,
                                    linewidth=0.6, zorder=3))
            # Current-price tick reaching toward the 1-minute chart
            axd.plot([0.78, 1.0], [d_close, d_close], color=d_col,
                     linewidth=1.4, alpha=0.85, zorder=3)
            axd.text(0.5, 1.018, "日足(円)", transform=axd.transAxes,
                     ha="center", va="bottom", color=t["muted"],
                     fontsize=8.5, fontweight="bold")
            # Price scale lives on the daily strip; keep the main chart clean
            ax1.tick_params(axis="y", labelleft=False)
        else:
            # Horizontal Y-axis unit label (Japanese stock-chart style,
            # avoids cramped vertical text)
            ax1.text(-0.008, 1.018, "株価(円)", transform=ax1.transAxes,
                     ha="right", va="bottom", color=t["muted"], fontsize=8.5, fontweight="bold")
        ax2.text(-0.008, 1.04, "出来高(万株)", transform=ax2.transAxes,
                 ha="right", va="bottom", color=t["muted"], fontsize=8.0, fontweight="bold")
        ax1.tick_params(axis="x", labelbottom=False)

        if handles:
            ax1.legend(handles=handles, loc="lower left", bbox_to_anchor=(0.0, 1.01),
                       ncol=3, frameon=False, fontsize=8.5, labelcolor=t["sub"])

        # Dynamic X ticks adapted to current zoom width
        view_span = x_hi - x_lo
        if view_span <= 45:
            tick_interval = 5
        elif view_span <= 110:
            tick_interval = 10
        elif view_span <= 210:
            tick_interval = 15
        else:
            tick_interval = 30

        min_tick_gap = max(3, int(round(view_span * 0.065)))
        tick_pos, tick_lbl = [], []
        last_lbl = ""
        for i in range(vis_i0, vis_i1):
            ts = df.iloc[i]["time_str"]
            is_pm_open = (self.session == "all" and ts == pm_first_time)
            try:
                mm = int(ts.split(":")[1])
            except Exception:
                mm = -1
            if (mm % tick_interval == 0 or is_pm_open) and ts != last_lbl:
                lbl = f"11:30/{ts}" if is_pm_open else ts
                if tick_pos and (i - tick_pos[-1]) < min_tick_gap:
                    if is_pm_open:
                        tick_pos[-1] = i
                        tick_lbl[-1] = lbl
                        last_lbl = ts
                    continue
                tick_pos.append(i)
                tick_lbl.append(lbl)
                last_lbl = ts

        if not tick_pos and vis_i0 < vis_i1:
            step = max(1, (vis_i1 - vis_i0) // 6)
            tick_pos = list(range(vis_i0, vis_i1, step))
            tick_lbl = [df.iloc[i]["time_str"] for i in tick_pos]
        ax2.set_xticks(tick_pos)
        ax2.set_xticklabels(tick_lbl, color=t["muted"], fontsize=8.5)
        self.canvas.draw()

def main():
    folder = sys.argv[1] if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]) else None
    # Windows: give the process its own AppUserModelID so the taskbar shows
    # Chartey's icon instead of grouping it under the Python/PyInstaller host.
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("tmnet7.chartey")
        except Exception:
            pass
    app = QApplication(sys.argv)
    # Fusion style: the Windows native style ignores parts of the dark-theme
    # stylesheet (dropdown text, selection highlight), Fusion honors them.
    app.setStyle("Fusion")
    app.setApplicationName("Chartey")
    _icon = resolve_icon_path()
    if _icon:
        app.setWindowIcon(QIcon(_icon))
    win = CharteyWindow(initial_folder=folder)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()