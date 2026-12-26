#!/usr/bin/env python3
"""Automated 20-round Buffett 3-criteria reverse-exclusion & autoresearch engine.

Evaluates cross-market non-financial index constituents (S&P 500 + Hang Seng flagship ~100 + CSI 300)
plus historical removed/delisted anti-survivorship samples under two parallel tracks:
  - Track 1 (Frozen V2.6.1): zero rule changes, recording `combs_15x` (primary) and `dcf` (companion)
  - Track 2 (Evolving Autoresearch): stratified one-way generation ratchet (`train` vs `blind_gen_<r>`),
    physical blind isolation in `verify-buffett-train`, AST white-box zero-hardcoding guard,
    recall floor against reject-all cheating, and single-unseal `TrialLedger` holdout budget lock.

Zero hardcoded real company names, stock tickers, or 10-digit CIKs in executable code.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Optional, Sequence

import numpy as np

def _resolve_repo_checkout_root(start: Path) -> Path:
    cur = start.resolve()
    for p in (cur, *cur.parents):
        git_marker = p / ".git"
        if git_marker.is_dir():
            return p
        if git_marker.is_file():
            try:
                txt = git_marker.read_text(encoding="utf-8", errors="ignore")
                if txt.startswith("gitdir:"):
                    gd = Path(txt.split(":", 1)[1].strip())
                    if not gd.is_absolute():
                        gd = (p / gd).resolve()
                    if len(gd.parents) >= 3:
                        return gd.parents[2]
            except OSError:
                pass
            return p
    return cur


def _resolve_sibling_scripts_dirs(scripts_dir: Path, env_root: Optional[str] = None) -> tuple[Path, Path, Path]:
    """Locate valuation, data-pipeline, and invest-shared scripts even when run from code_snapshot/."""
    candidates: list[Path] = []
    if env_root is None:
        env_root = os.environ.get("INVEST_SKILLS_ROOT", "")
    if env_root:
        er = Path(env_root).expanduser()
        candidates.append(er)
        candidates.append(er / "skills")
    candidates.append(scripts_dir.parent.parent)
    candidates.append(_resolve_repo_checkout_root(scripts_dir) / "skills")
    candidates.append(Path.home() / "workspace" / "invest-skills" / "skills")
    for root in candidates:
        val_d = root / "valuation" / "scripts"
        dp_d = root / "data-pipeline" / "scripts"
        sh_d = root / "invest-shared" / "scripts"
        if val_d.is_dir() and dp_d.is_dir():
            return val_d, dp_d, sh_d
    fallback = scripts_dir.parent.parent
    return fallback / "valuation" / "scripts", fallback / "data-pipeline" / "scripts", fallback / "invest-shared" / "scripts"


SCRIPTS_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPTS_DIR.parent
CASES_DIR = SKILL_DIR / "cases"
VAL_SCRIPTS, DP_SCRIPTS, SHARED_SCRIPTS = _resolve_sibling_scripts_dirs(SCRIPTS_DIR)
REHEARSAL_SCRIPTS = VAL_SCRIPTS.parent.parent / "invest-rehearsal" / "scripts"

for _p in (str(REHEARSAL_SCRIPTS), str(VAL_SCRIPTS), str(DP_SCRIPTS)):
    if _p not in sys.path:
        sys.path.append(_p)
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
elif sys.path[0] != str(SCRIPTS_DIR):
    sys.path.remove(str(SCRIPTS_DIR))
    sys.path.insert(0, str(SCRIPTS_DIR))

import dcf_scenario  # noqa: E402
import exclusion_loop as el  # noqa: E402
from pit_backtest.ledger import TrialLedger  # noqa: E402
from pit_backtest.xbrl_index import CompanyFactsIndex, extract_us_pit_checkpoints  # noqa: E402
from schema import resolve_work_root  # noqa: E402

pb = el.pb
DEFAULT_AH_MAP = CASES_DIR / "ah_dual_listings_v1.json"
DEFAULT_SEED_BANK = CASES_DIR / "candidate_seed_bank_v1.json"
DEFAULT_V2_PATH = SCRIPTS_DIR / "v2_fcf_valuation.py"
DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; ai-desk-research/1.0)"

CSINDEX_CSI300_XLS_URL = (
    "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/cons/000300cons.xls"
)
WIKI_EN_API = "https://en.wikipedia.org/w/api.php"
WIKI_ZH_API = "https://zh.wikipedia.org/w/api.php"

FIN_ZH_RE = re.compile(r"银行|銀行|保险|保險|证券|證券|金融|信托|信託|期货|期貨|人寿|人壽|太保|新华保|财险|產險|产险|金控")
FIN_EN_RE = re.compile(
    r"\b(?:bank|banks|banking|bancorp|insurance|assurance|insurer|reinsurance|securities|brokerage|financial|financials|exchange|trust|life)\b",
    re.IGNORECASE,
)
FIN_SECTOR_RE = re.compile(
    r"\b(?:financials?|banking|insurance|reinsurance|managed\s+health\s+care|health\s+care\s+plans?|consumer\s+finance|capital\s+markets|mortgage\s+reits?|thrifts)\b",
    re.IGNORECASE,
)

ZH_TRAD_MAP = str.maketrans({
    "集": "集", "團": "团", "銀": "银", "證": "证", "國": "国", "際": "际", "企": "企", "業": "业",
    "實": "实", "電": "电", "氣": "气", "鐵": "铁", "華": "华", "東": "东", "亞": "亚", "漢": "汉",
    "廣": "广", "農": "农", "興": "兴", "寶": "宝", "網": "网", "訊": "讯", "聯": "联", "藥": "药",
    "醫": "医", "車": "车", "產": "产", "龍": "龙", "匯": "汇", "豐": "丰", "創": "创", "維": "维",
    "體": "体", "股": "股", "份": "份", "有": "有", "限": "限", "公": "公", "司": "司", "發": "发",
    "長": "长", "萬": "万", "達": "达", "華": "华", "潤": "润", "煤": "煤", "礦": "矿", "鋼": "钢",
    "鋁": "铝", "銅": "铜", "油": "油", "航": "航", "運": "运", "港": "港", "水": "水", "電": "电",
    "能": "能", "源": "源", "建": "建", "工": "工", "資": "资", "險": "险", "壽": "寿", "券": "券",
    "信": "信", "託": "托", "期": "期", "貨": "货", "創": "创", "科": "科", "技": "技", "軟": "软",
    "件": "件", "數": "数", "碼": "码", "通": "通", "訊": "讯", "傳": "传", "媒": "媒", "酒": "酒",
    "啤": "啤", "乳": "乳", "食": "食", "品": "品", "服": "服", "飾": "饰", "零": "零", "售": "售",
    "地": "地", "產": "产", "環": "环", "境": "境", "風": "风", "光": "光", "核": "核", "動": "动",
    "力": "力", "製": "制", "造": "造", "機": "机", "械": "械", "儀": "仪", "器": "器", "學": "学",
    "生": "生", "物": "物", "化": "化", "纖": "纤", "紙": "纸", "玻": "玻", "璃": "璃", "泥": "泥",
    "橋": "桥", "路": "路", "飛": "飞", "館": "馆", "飯": "饭", "店": "店", "遊": "游", "樂": "乐",
})

_SEC_LOCK = threading.Lock()
_SEC_LAST_TS = [0.0]
_YAHOO_LOCK = threading.Lock()
_YAHOO_LAST_TS = [0.0]
_TK_LOCK = threading.Lock()
_TK_LAST_TS = [0.0]
_PERMANENT_FAIL_RE = re.compile(
    r"insufficient_5y|bars=|empty westock|SEC CIK missing|cached_insufficient",
    re.IGNORECASE,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _rate_wait(lock: threading.Lock, last_ref: list[float], min_gap: float = 0.22) -> None:
    with lock:
        now = time.monotonic()
        wait = min_gap - (now - last_ref[0])
        if wait > 0:
            time.sleep(wait)
        last_ref[0] = time.monotonic()


def _http_get_bytes(url: str, timeout: int = 25, retries: int = 2) -> bytes:
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": DEFAULT_USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception as exc:
            last_err = exc
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"GET failed {url}: {last_err}")


# ---------------------------------------------------------------------------
# Pure-Stdlib OLE2 + BIFF8 .xls Table Parser (for official CSIndex 000300cons.xls)
# ---------------------------------------------------------------------------

def parse_ole2_biff8_table(raw: bytes) -> list[list[str]]:
    """Parse first worksheet string table from an OLE2/BIFF8 .xls file (drops header row 0)."""
    if raw[:8] != b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1":
        raise ValueError("Not a valid OLE2 compound document.")
    sec_shift = struct.unpack_from("<H", raw, 30)[0]
    sec_size = 1 << sec_shift
    num_fat = struct.unpack_from("<I", raw, 44)[0]
    first_dir = struct.unpack_from("<I", raw, 48)[0]
    first_difat = struct.unpack_from("<I", raw, 68)[0]
    num_difat = struct.unpack_from("<I", raw, 72)[0]

    difat = [struct.unpack_from("<I", raw, 76 + 4 * i)[0] for i in range(109)]
    cur_difat = first_difat
    for _ in range(num_difat):
        if cur_difat >= 0xFFFFFFFC:
            break
        off = 512 + cur_difat * sec_size
        vals = struct.unpack_from(f"<{sec_size // 4}I", raw, off)
        difat.extend(vals[:-1])
        cur_difat = vals[-1]
    difat = [s for s in difat if s < 0xFFFFFFFC]

    fat: list[int] = []
    for s in difat[:num_fat]:
        off = 512 + s * sec_size
        fat.extend(struct.unpack_from(f"<{sec_size // 4}I", raw, off))

    def _read_chain(start_sec: int) -> bytes:
        out = bytearray()
        cur = start_sec
        seen: set[int] = set()
        while cur < 0xFFFFFFFC and cur not in seen:
            seen.add(cur)
            off = 512 + cur * sec_size
            out.extend(raw[off : off + sec_size])
            cur = fat[cur] if cur < len(fat) else 0xFFFFFFFE
        return bytes(out)

    dir_bytes = _read_chain(first_dir)
    wb_stream = b""
    for i in range(0, len(dir_bytes), 128):
        entry = dir_bytes[i : i + 128]
        if len(entry) < 128:
            break
        nlen = struct.unpack_from("<H", entry, 64)[0]
        if nlen <= 2:
            continue
        name = entry[: nlen - 2].decode("utf-16le", errors="ignore").lower()
        if name in ("workbook", "book"):
            start_sec = struct.unpack_from("<I", entry, 116)[0]
            sz = struct.unpack_from("<I", entry, 120)[0]
            wb_stream = _read_chain(start_sec)[:sz]
            break
    if not wb_stream:
        raise ValueError("Workbook stream missing in OLE2 document.")

    p = 0
    sst_chunks: list[bytes] = []
    cells: dict[tuple[int, int], int] = {}
    label_cells: dict[tuple[int, int], str] = {}
    in_sst = False
    while p + 4 <= len(wb_stream):
        rt, rl = struct.unpack_from("<HH", wb_stream, p)
        pay = wb_stream[p + 4 : p + 4 + rl]
        p += 4 + rl
        if rt == 0x00FC:  # SST
            sst_chunks = [pay]
            in_sst = True
        elif rt == 0x003C and in_sst:  # CONTINUE
            sst_chunks.append(pay)
        else:
            in_sst = False
            if rt == 0x00FD and len(pay) >= 10:  # LABELSST
                r_i, c_i, _xf, s_idx = struct.unpack_from("<HHHI", pay, 0)
                cells[(r_i, c_i)] = s_idx
            elif rt == 0x0204 and len(pay) >= 9:  # LABEL
                r_i, c_i, _xf, cch = struct.unpack_from("<HHHH", pay, 0)
                flags = pay[8]
                is_16 = bool(flags & 0x01)
                data = pay[9 : 9 + cch * (2 if is_16 else 1)]
                label_cells[(r_i, c_i)] = data.decode("utf-16le" if is_16 else "latin1", errors="ignore")

    sst: list[str] = []
    if sst_chunks:
        _cst_total, cst_unique = struct.unpack_from("<II", sst_chunks[0], 0)
        ci, off = 0, 8
        for _ in range(cst_unique):
            while ci < len(sst_chunks) and off >= len(sst_chunks[ci]):
                ci += 1
                off = 0
            if ci >= len(sst_chunks):
                break
            cch = struct.unpack_from("<H", sst_chunks[ci], off)[0]
            off += 2
            flags = sst_chunks[ci][off]
            off += 1
            f_high = bool(flags & 0x01)
            rt_runs = struct.unpack_from("<H", sst_chunks[ci], off)[0] if (flags & 0x08) else 0
            if flags & 0x08:
                off += 2
            ext_sz = struct.unpack_from("<I", sst_chunks[ci], off)[0] if (flags & 0x04) else 0
            if flags & 0x04:
                off += 4
            chars: list[str] = []
            rem = cch
            while rem > 0:
                if off >= len(sst_chunks[ci]):
                    ci += 1
                    off = 0
                    f_high = bool(sst_chunks[ci][off] & 0x01)
                    off += 1
                avail = (len(sst_chunks[ci]) - off) // (2 if f_high else 1)
                take = min(rem, avail)
                b_take = take * (2 if f_high else 1)
                chars.append(sst_chunks[ci][off : off + b_take].decode("utf-16le" if f_high else "latin1", errors="ignore"))
                off += b_take
                rem -= take
            skip = 4 * rt_runs + ext_sz
            while skip > 0:
                if off >= len(sst_chunks[ci]):
                    ci += 1
                    off = 0
                step = min(skip, len(sst_chunks[ci]) - off)
                off += step
                skip -= step
            sst.append("".join(chars).strip())

    all_coords = set(cells.keys()) | set(label_cells.keys())
    if not all_coords:
        return []
    max_r = max(r for r, _c in all_coords)
    max_c = max(c for _r, c in all_coords)
    rows: list[list[str]] = []
    for r_i in range(1, max_r + 1):
        row_vals = []
        for c_i in range(max_c + 1):
            if (r_i, c_i) in cells:
                si = cells[(r_i, c_i)]
                row_vals.append(sst[si] if 0 <= si < len(sst) else "")
            elif (r_i, c_i) in label_cells:
                row_vals.append(label_cells[(r_i, c_i)].strip())
            else:
                row_vals.append("")
        if any(row_vals):
            rows.append(row_vals)
    return rows


# ---------------------------------------------------------------------------
# Financial Filtering & Cross-Market A/H Deduplication
# ---------------------------------------------------------------------------

def is_financial_entity(*, name_zh: str = "", name_en: str = "", sector: str = "", sub_industry: str = "") -> bool:
    if sector and FIN_SECTOR_RE.search(sector):
        return True
    if sub_industry and FIN_SECTOR_RE.search(sub_industry):
        return True
    if name_zh and FIN_ZH_RE.search(name_zh):
        return True
    if name_en and FIN_EN_RE.search(name_en):
        return True
    return False


def _norm_zh_name(s: str) -> str:
    t = s.translate(ZH_TRAD_MAP).strip()
    t = re.sub(r"[（(](?:集团|股份|中国|A|H|B|HK)[)）]", "", t)
    t = re.sub(r"(?:股份有限公司|有限责任公司|有限公司|集团|控股|股份)$", "", t)
    t = re.sub(r"\s+", "", t)
    t = re.sub(r"(?:集团|控股|股份)$", "", t)
    return t


def _norm_en_name(s: str) -> str:
    t = s.lower()
    t = re.sub(r"[^a-z0-9\s]", " ", t)
    t = re.sub(
        r"\b(?:co|ltd|limited|corp|corporation|inc|incorporated|plc|group|holdings|holding|company|sa|nv|ag|se|the|class\s+[abc])\b",
        " ",
        t,
    )
    t = re.sub(r"\s+", " ", t).strip()
    return t


def deduplicate_universe_candidates(
    items: Sequence[dict[str, Any]],
    ah_map: dict[str, set[str]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Deduplicate by symbol, A/H equivalence map, and normalized CN/EN company names (prefers CN over HK)."""
    mkt_rank = {"cn": 0, "us": 1, "hk": 2}
    ordered = sorted(
        items,
        key=lambda x: (
            0 if x.get("cohort") == "historical_removed" else 1,
            mkt_rank.get(str(x.get("market", "")).lower(), 9),
            str(x.get("symbol", "")),
        ),
    )
    seen_syms: set[str] = set()
    seen_zh: dict[str, str] = {}
    seen_en: dict[str, str] = {}
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []

    for raw in ordered:
        sym = str(raw["symbol"]).strip()
        aliases = el.expand_symbol_aliases(sym, ah_map)
        hit = sorted(aliases & seen_syms)
        if hit:
            dropped.append({"symbol": sym, "reason": f"ah_or_dup:{hit[0]}"})
            continue
        zh_k = _norm_zh_name(str(raw.get("name_zh") or raw.get("company") or ""))
        en_k = _norm_en_name(str(raw.get("name_en") or raw.get("company") or ""))
        # Reject pure ASCII inside zh_k
        if not re.search(r"[\u4e00-\u9fff]", zh_k) or len(zh_k) < 2:
            zh_k = ""
        if len(en_k) < 4:
            en_k = ""
        if zh_k and zh_k in seen_zh:
            dropped.append({"symbol": sym, "reason": f"zh_name_dup:{seen_zh[zh_k]}:{zh_k}"})
            continue
        if en_k and en_k in seen_en:
            dropped.append({"symbol": sym, "reason": f"en_name_dup:{seen_en[en_k]}:{en_k}"})
            continue
        seen_syms.add(sym)
        if zh_k:
            seen_zh[zh_k] = sym
        if en_k:
            seen_en[en_k] = sym
        kept.append(dict(raw))
    return kept, dropped


# ---------------------------------------------------------------------------
# HTML Table Parser (for Wikipedia S&P 500 constituents & historical changes)
# ---------------------------------------------------------------------------

class _HtmlTableExtractor(HTMLParser):
    def __init__(self, target_id: str) -> None:
        super().__init__()
        self.target_id = target_id
        self.in_table = False
        self.depth = 0
        self.in_row = False
        self.in_cell = False
        self.rows: list[list[str]] = []
        self._cur_row: list[str] = []
        self._cur_cell: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        ad = dict(attrs)
        if tag == "table":
            if self.in_table:
                self.depth += 1
            elif ad.get("id") == self.target_id:
                self.in_table = True
                self.depth = 1
        elif self.in_table and self.depth == 1:
            if tag == "tr":
                self.in_row = True
                self._cur_row = []
            elif tag in ("td", "th") and self.in_row:
                self.in_cell = True
                self._cur_cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "table" and self.in_table:
            self.depth -= 1
            if self.depth == 0:
                self.in_table = False
        elif self.in_table and self.depth == 1:
            if tag in ("td", "th") and self.in_cell:
                self.in_cell = False
                self._cur_row.append(re.sub(r"\s+", " ", "".join(self._cur_cell)).strip())
            elif tag == "tr" and self.in_row:
                self.in_row = False
                if self._cur_row:
                    self.rows.append(self._cur_row)

    def handle_data(self, data: str) -> None:
        if self.in_cell:
            self._cur_cell.append(data)


def _fetch_wiki_json(api_base: str, page: str, prop: str, cache_path: Path) -> dict[str, Any]:
    if cache_path.is_file() and cache_path.stat().st_size > 200:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    url = (
        f"{api_base}?action=parse&page={urllib.parse.quote(page)}"
        f"&prop={prop}&format=json&redirects=1"
    )
    raw = _http_get_bytes(url, timeout=25)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_bytes(raw)
    return json.loads(raw.decode("utf-8"))


# ---------------------------------------------------------------------------
# Subcommand 1: build-universe (SP500 + HS100 + CSI300 non-financial + removed)
# ---------------------------------------------------------------------------

def cmd_build_universe(args: argparse.Namespace) -> dict[str, Any]:
    work_root = resolve_work_root(args.work_root or None)
    loop_dir = Path(args.loop_dir).expanduser().resolve() if args.loop_dir else (work_root / "buffett_20r_loop")
    uc = loop_dir / "universe_cache"
    uc.mkdir(parents=True, exist_ok=True)

    ah_map = el.load_ah_equiv_map(Path(args.ah_map or DEFAULT_AH_MAP))
    raw_candidates: list[dict[str, Any]] = []

    # 1) Load historical removed / negative anti-survivorship pool from existing exclusion_loop & seed bank (READ-ONLY)
    ex_reg_p = work_root / "exclusion_loop" / "pool_registry.json"
    if ex_reg_p.is_file():
        ex_reg = json.loads(ex_reg_p.read_text(encoding="utf-8"))
        for r in ex_reg.get("stocks") or []:
            grp = str(r.get("group") or "")
            comp = str(r.get("company") or r["symbol"])
            if is_financial_entity(name_zh=comp, name_en=comp):
                continue
            if grp in el.NEG_GROUPS:
                raw_candidates.append({
                    "symbol": str(r["symbol"]).strip(),
                    "market": str(r["market"]).strip().lower(),
                    "source_index": {"us": "sp500_hist", "hk": "hs100_hist", "cn": "csi300_hist"}.get(str(r["market"]).lower(), "hist"),
                    "cohort": "historical_removed",
                    "legacy_group": grp,
                    "name_zh": comp if re.search(r"[\u4e00-\u9fff]", comp) else "",
                    "name_en": comp if not re.search(r"[\u4e00-\u9fff]", comp) else "",
                    "company": comp,
                    "filings_per_year": int(r.get("filings_per_year") or (2 if str(r["market"]).lower() == "hk" else 4)),
                    "delisted": bool(r.get("delisted", False)),
                })

    seed_p = Path(args.seed_bank or DEFAULT_SEED_BANK)
    if seed_p.is_file():
        seed_cfg = json.loads(seed_p.read_text(encoding="utf-8"))
        for r in seed_cfg.get("candidates") or []:
            comp = str(r.get("company") or r["symbol"])
            if is_financial_entity(name_zh=comp, name_en=comp):
                continue
            grp = str(r.get("group") or "")
            if grp in el.NEG_GROUPS:
                raw_candidates.append({
                    "symbol": str(r["symbol"]).strip(),
                    "market": str(r["market"]).strip().lower(),
                    "source_index": {"us": "sp500_hist", "hk": "hs100_hist", "cn": "csi300_hist"}.get(str(r["market"]).lower(), "hist"),
                    "cohort": "historical_removed",
                    "legacy_group": grp,
                    "name_zh": comp if re.search(r"[\u4e00-\u9fff]", comp) else "",
                    "name_en": comp if not re.search(r"[\u4e00-\u9fff]", comp) else "",
                    "company": comp,
                    "filings_per_year": int(r.get("filings_per_year") or (2 if str(r["market"]).lower() == "hk" else 4)),
                    "delisted": False,
                })

    # 2) SEC company_tickers lookup (read-only reuse if present)
    sec_tk_map: dict[str, tuple[str, str]] = {}
    tk_src = work_root / "val_backtest" / "neg_minefield_v1" / "sec_company_tickers.json"
    tk_dst = uc / "sec_company_tickers.json"
    if not tk_dst.is_file():
        if tk_src.is_file():
            shutil.copy2(tk_src, tk_dst)
        else:
            from core.config import load_config
            from core.http_client import http_get
            from providers.sec_xbrl import SecXbrlProvider
            cfg = load_config()
            sec = SecXbrlProvider(cfg)
            txt = http_get(
                "https://www.sec.gov/files/company_tickers.json",
                headers=sec._sec_headers(),
                timeout=20.0,
                use_proxy=bool(cfg.proxy),
                proxy=cfg.proxy,
            )
            tk_dst.write_text(txt, encoding="utf-8")
    for v in json.loads(tk_dst.read_text(encoding="utf-8")).values():
        sec_tk_map[str(v["ticker"]).upper().replace("-", ".")] = (str(v["cik_str"]).zfill(10), str(v["title"]))

    # 3) S&P 500 constituents + historical changes (Wikipedia)
    sp_data = _fetch_wiki_json(WIKI_EN_API, "List_of_S&P_500_companies", "text", uc / "sp500_wiki.json")
    sp_html = sp_data["parse"]["text"]["*"]
    p_cur = _HtmlTableExtractor("constituents")
    p_cur.feed(sp_html)
    sp_cur_cnt = 0
    for row in p_cur.rows[1:]:
        if len(row) < 4:
            continue
        tk_raw, sec_name, gics_sector = row[0].strip(), row[1].strip(), row[2].strip()
        sub_ind = row[3].strip() if len(row) >= 4 else ""
        if is_financial_entity(name_en=sec_name, sector=gics_sector, sub_industry=sub_ind):
            continue
        sym_key = tk_raw.upper().replace(".", "-")
        sym = "us" + sym_key
        cik_hit = sec_tk_map.get(tk_raw.upper()) or sec_tk_map.get(sym_key.replace("-", "."))
        raw_candidates.append({
            "symbol": sym,
            "market": "us",
            "source_index": "sp500",
            "cohort": "current",
            "sector": gics_sector,
            "cik": cik_hit[0] if cik_hit else "",
            "name_zh": "",
            "name_en": sec_name,
            "company": sec_name,
            "filings_per_year": 4,
            "delisted": False,
        })
        sp_cur_cnt += 1

    p_chg = _HtmlTableExtractor("changes")
    p_chg.feed(sp_html)
    sp_rem_cnt = 0
    for row in p_chg.rows[2:]:
        if len(row) < 5:
            continue
        rem_tk, rem_name = row[3].strip(), row[4].strip()
        if not rem_tk or not re.match(r"^[A-Z]{1,5}(?:[.-][A-Z])?$", rem_tk):
            continue
        if is_financial_entity(name_en=rem_name):
            continue
        cik_hit = sec_tk_map.get(rem_tk.upper()) or sec_tk_map.get(rem_tk.upper().replace("-", "."))
        if not cik_hit:
            continue
        raw_candidates.append({
            "symbol": "us" + rem_tk.upper().replace(".", "-"),
            "market": "us",
            "source_index": "sp500_removed",
            "cohort": "historical_removed",
            "cik": cik_hit[0],
            "name_zh": "",
            "name_en": rem_name,
            "company": rem_name,
            "filings_per_year": 4,
            "delisted": False,
        })
        sp_rem_cnt += 1

    # 4) Hang Seng Flagship (~100): HSI + HSCEI + HSTECH (parse multi-line wikitables for name + sector)
    def _parse_sehk_wikitext(wt_text: str, source_idx: str) -> list[dict[str, Any]]:
        out_rows: list[dict[str, Any]] = []
        wlines = wt_text.splitlines()
        i = 0
        while i < len(wlines):
            m_code = re.search(r"\{\{\s*SEHK\s*\|\s*0*(\d{1,5})\s*\}\}", wlines[i], re.IGNORECASE)
            if not m_code:
                i += 1
                continue
            code5 = m_code.group(1).zfill(5)
            # Gather remaining cells in the same table row up to next `|-` or `|}`
            row_cells: list[str] = [wlines[i]]
            j = i + 1
            while j < len(wlines) and j <= i + 6:
                nxt = wlines[j].strip()
                if nxt.startswith("|-") or nxt.startswith("|}") or re.search(r"\{\{\s*SEHK\s*\|", nxt, re.IGNORECASE):
                    break
                row_cells.append(wlines[j])
                j += 1
            joined = " | ".join(row_cells)
            # Skip Finance / Financials sub-index or category
            if re.search(r"(?:^|\|)\s*(?:Finance|Financials?)\s*(?:\||$)", joined, re.IGNORECASE):
                i = j
                continue
            m_nm = re.search(r"\[\[(?:[^\]|]+\|)?([^\]]+)\]\]", joined)
            nm_en = m_nm.group(1).strip() if m_nm else f"HK {code5}"
            # Also capture explicit sector word if present
            sec_txt = "Financials" if re.search(r"\b(?:Finance|Financials?|Banking|Insurance)\b", joined, re.IGNORECASE) else ""
            if not is_financial_entity(name_en=nm_en, sector=sec_txt):
                out_rows.append({
                    "symbol": f"hk{code5}",
                    "market": "hk",
                    "source_index": source_idx,
                    "cohort": "current",
                    "name_zh": "",
                    "name_en": nm_en,
                    "company": nm_en,
                    "filings_per_year": 2,
                    "delisted": False,
                })
            i = j
        return out_rows

    hk_cnt = 0
    hsi_data = _fetch_wiki_json(WIKI_EN_API, "Hang_Seng_Index", "wikitext", uc / "hsi_wiki.json")
    hsi_rows = _parse_sehk_wikitext(hsi_data["parse"]["wikitext"]["*"], "hsi")
    raw_candidates.extend(hsi_rows)
    hk_cnt += len(hsi_rows)

    hscei_data = _fetch_wiki_json(WIKI_EN_API, "Hang_Seng_China_Enterprises_Index", "wikitext", uc / "hscei_wiki.json")
    hscei_rows = _parse_sehk_wikitext(hscei_data["parse"]["wikitext"]["*"], "hscei")
    raw_candidates.extend(hscei_rows)
    hk_cnt += len(hscei_rows)

    hstech_data = _fetch_wiki_json(WIKI_ZH_API, "恒生科技指數", "wikitext", uc / "hstech_zh_wiki.json")
    hstech_wt = hstech_data["parse"]["wikitext"]["*"]
    for line in hstech_wt.splitlines():
        m = re.match(r"^\*\s*(\d{5})\s+\[\[(?:[^\]|]+\|)?([^\]]+)\]\]", line.strip())
        if not m:
            continue
        code5, nm_zh = m.group(1), m.group(2).strip()
        if not is_financial_entity(name_zh=nm_zh):
            raw_candidates.append({
                "symbol": f"hk{code5}",
                "market": "hk",
                "source_index": "hstech",
                "cohort": "current",
                "name_zh": nm_zh,
                "name_en": "",
                "company": nm_zh,
                "filings_per_year": 2,
                "delisted": False,
            })
            hk_cnt += 1

    # 5) CSI 300 constituents (official CSIndex OLE2/BIFF8 .xls)
    csi_xls_p = uc / "000300cons.xls"
    if not csi_xls_p.is_file() or csi_xls_p.stat().st_size < 10000:
        csi_xls_p.write_bytes(_http_get_bytes(CSINDEX_CSI300_XLS_URL, timeout=25))
    csi_rows = parse_ole2_biff8_table(csi_xls_p.read_bytes())
    csi_cnt = 0
    for row in csi_rows:
        if len(row) < 8:
            continue
        code6 = row[4].strip().zfill(6)
        nm_zh = row[5].strip()
        nm_en = row[6].strip()
        exch = row[7].strip()
        if not re.match(r"^\d{6}$", code6):
            continue
        if is_financial_entity(name_zh=nm_zh, name_en=nm_en):
            continue
        prefix = "sh" if ("上海" in exch or "Shanghai" in exch) else "sz"
        raw_candidates.append({
            "symbol": f"{prefix}{code6}",
            "market": "cn",
            "source_index": "csi300",
            "cohort": "current",
            "name_zh": nm_zh,
            "name_en": nm_en,
            "company": nm_zh,
            "filings_per_year": 4,
            "delisted": False,
        })
        csi_cnt += 1

    kept, dropped = deduplicate_universe_candidates(raw_candidates, ah_map)
    by_mkt = dict(Counter(r["market"] for r in kept))
    by_cohort = dict(Counter((r["market"], r["cohort"]) for r in kept))
    payload = {
        "created_at": _now_iso(),
        "total_non_financial_deduped": len(kept),
        "raw_counts": {"sp500_cur": sp_cur_cnt, "sp500_rem": sp_rem_cnt, "hk_raw": hk_cnt, "csi300_non_fin": csi_cnt},
        "by_market": by_mkt,
        "by_market_cohort": {f"{m}:{c}": v for (m, c), v in sorted(by_cohort.items())},
        "dropped_duplicates": len(dropped),
        "dropped_sample": dropped[:30],
        "candidates": kept,
    }
    out_p = loop_dir / "universe_master.json"
    out_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {k: v for k, v in payload.items() if k not in ("candidates", "dropped_sample")} | {"universe_path": str(out_p)}


# ---------------------------------------------------------------------------
# Frozen Split-Invariant Buffett 3-Criteria Evaluator (Anti-Gaming Truth Layer)
# ---------------------------------------------------------------------------

def _frozen_nfa_conserv(fin: dict[str, Any], rf_10y: float) -> float:
    ttm_rev = float(fin.get("ttm_revenue") or 0.0)
    nc = dcf_scenario.compute_excess_net_cash_from_balance(
        cash_and_equivalents=float(fin.get("cash_and_equivalents") or 0.0),
        short_term_investments=float(fin.get("short_term_investments") or 0.0),
        long_term_marketable_securities=float(fin.get("long_term_marketable_securities") or 0.0),
        cash_includes_st=bool(fin.get("cash_includes_st", False)),
        short_term_debt=float(fin.get("short_term_debt") or 0.0),
        long_term_debt=float(fin.get("long_term_debt") or 0.0),
        total_debt=fin.get("total_debt"),
        current_assets=float(fin.get("current_assets") or 0.0),
        current_liabilities=float(fin.get("current_liabilities") or 0.0),
        revenue=ttm_rev,
        rf_10y=rf_10y,
    )
    lt_inv = 0.70 * max(0.0, float(fin.get("long_term_investments") or 0.0))
    return float(nc["excess_conserv"]) + lt_inv


def _align_split_shares(sh_base_0: float, sh_base_5: float, split_ratio_05: float) -> tuple[float, float, bool]:
    """Fix 1-quarter filing lag when a split occurs between t0 and t5; fallback to totals if missing."""
    if sh_base_0 <= 0.0 or sh_base_5 <= 0.0:
        return 1.0, 1.0, False
    if split_ratio_05 > 1.5 or split_ratio_05 < 0.67:
        sh_ratio = sh_base_5 / sh_base_0
        if 0.70 <= (sh_ratio / split_ratio_05) <= 1.40:
            sh_base_5 /= split_ratio_05
        elif 0.70 <= (sh_ratio * split_ratio_05) <= 1.40:
            sh_base_5 *= split_ratio_05
    return sh_base_0, sh_base_5, True


def _empty_metric_bucket() -> dict[str, Any]:
    return {
        "matured_cps": 0,
        "unqualified_cps": 0,
        "unqualified_cp_excl": 0,
        "cheap_trap_cps": 0,
        "cheap_trap_cp_excl": 0,
        "cheap_trap_fund_excl": 0,
        "cheap_trap_val_excl": 0,
        "cheap_15_trap_cps": 0,
        "cheap_15_trap_cp_excl": 0,
        "true_qual_cps": 0,
        "true_qual_buy_cps": 0,
        "matured_buys": 0,
        "buy_fund_excl_cps": 0,
        "buy_val_excl_cps": 0,
        "posterior_5y_up_num": 0,
        "posterior_5y_7pct_num": 0,
        "posterior_le_15x_num": 0,
        "posterior_le_16_5x_num": 0,
        "posterior_disaster_num": 0,
        "posterior_disaster_den": 0,
        "eligible_enterprises": 0,
        "unqualified_enterprises": 0,
        "unqualified_ent_excl": 0,
        "business_unqual_enterprises": 0,
        "business_unqual_ent_excl": 0,
        "cheap_trap_enterprises": 0,
        "cheap_trap_ent_excl": 0,
        "true_qualified_enterprises": 0,
        "true_qualified_ent_bought": 0,
        "bought_enterprises": 0,
        "company_equal_5y_up_sum": 0.0,
        "company_equal_5y_7pct_sum": 0.0,
        "buy_episodes": 0,
        "episode_5y_up_num": 0,
        "episode_5y_7pct_num": 0,
        "clean_compounder_cps": 0,
        "clean_compounder_buy_cps": 0,
        "clean_compounder_enterprises": 0,
        "clean_compounder_ent_bought": 0,
    }


def _finalize_bucket(b: dict[str, Any]) -> dict[str, Any]:
    def _r(num: float, den: int) -> float:
        return round(float(num) / den, 6) if den > 0 else 0.0

    out = dict(b)
    out.update({
        "unqualified_cp_excl_rate": _r(b["unqualified_cp_excl"], b["unqualified_cps"]),
        "cheap_trap_cp_excl_rate": _r(b["cheap_trap_cp_excl"], b["cheap_trap_cps"]),
        "cheap_15_trap_cp_excl_rate": _r(b["cheap_15_trap_cp_excl"], b["cheap_15_trap_cps"]),
        "unqualified_ent_excl_rate": _r(b["unqualified_ent_excl"], b["unqualified_enterprises"]),
        "business_unqual_ent_excl_rate": _r(b["business_unqual_ent_excl"], b["business_unqual_enterprises"]),
        "cheap_trap_ent_excl_rate": _r(b["cheap_trap_ent_excl"], b["cheap_trap_enterprises"]),
        "true_qual_cp_recall": _r(b["true_qual_buy_cps"], b["true_qual_cps"]),
        "true_qual_ent_recall": _r(b["true_qualified_ent_bought"], b["true_qualified_enterprises"]),
        "posterior_5y_up_rate": _r(b["posterior_5y_up_num"], b["matured_buys"]),
        "posterior_5y_7pct_rate": _r(b["posterior_5y_7pct_num"], b["matured_buys"]),
        "posterior_le_15x_rate": _r(b["posterior_le_15x_num"], b["matured_buys"]),
        "posterior_le_16_5x_rate": _r(b["posterior_le_16_5x_num"], b["matured_buys"]),
        "posterior_disaster_rate": _r(b["posterior_disaster_num"], b["posterior_disaster_den"]),
        "company_equal_post_5y_up_rate": _r(b["company_equal_5y_up_sum"], b["bought_enterprises"]),
        "company_equal_post_5y_7pct_rate": _r(b["company_equal_5y_7pct_sum"], b["bought_enterprises"]),
        "episode_post_5y_up_rate": _r(b["episode_5y_up_num"], b["buy_episodes"]),
        "episode_post_5y_7pct_rate": _r(b["episode_5y_7pct_num"], b["buy_episodes"]),
        "clean_compounder_cp_recall": _r(b["clean_compounder_buy_cps"], b["clean_compounder_cps"]),
        "clean_compounder_ent_recall": _r(b["clean_compounder_ent_bought"], b["clean_compounder_enterprises"]),
    })
    return out


def evaluate_buffett_panel(
    panel: Any,
    v2_mod: Any,
    allow_splits: set[str],
    *,
    mode: str = "combs_15x",
    allow_symbols: Optional[set[str]] = None,
    include_samples: bool = True,
    blocked_buy_checkpoints: Optional[set[tuple[str, str]]] = None,
) -> dict[str, Any]:
    """Evaluate split-invariant Buffett 3-criteria exclusion stats with frozen independent truth."""
    fcf_all = _empty_metric_bucket()
    gaap_all = _empty_metric_bucket()
    fcf_by_mkt = {m: _empty_metric_bucket() for m in ("us", "hk", "cn")}
    gaap_by_mkt = {m: _empty_metric_bucket() for m in ("us", "hk", "cn")}

    distress_delist_buy_cps = 0
    d_fraud_buy_cps = 0
    all_cp_count = 0
    evaluated_splits: set[str] = set()
    evaluated_symbols: list[str] = []
    flag_counts: Counter = Counter()
    leak_enterprises: list[dict[str, Any]] = []
    checkpoint_samples: list[dict[str, Any]] = []

    for s in range(panel.n_stocks):
        sp_tag = str(panel.splits[s])
        if sp_tag not in allow_splits:
            continue
        sym = str(panel.symbols[s])
        if allow_symbols is not None and sym not in allow_symbols:
            continue
        evaluated_splits.add(sp_tag)
        evaluated_symbols.append(sym)
        mkt = str(panel.markets[s]).lower()
        grp = str(panel.groups[s])
        is_del = bool(panel.delisted[s])

        b0 = int(panel.bar_offsets[s])
        b1 = int(panel.bar_offsets[s + 1])
        d_arr = panel.date_i32[b0:b1]
        px_arr = panel.unadj_close[b0:b1]
        sp_pref = panel.cum_split[b0:b1]
        rf_arr = panel.rf_10y[b0:b1]
        cps = panel.checkpoints[s]
        dec_bars = [int(np.searchsorted(d_arr, int(cp["_filed_i32"]), side="right")) for cp in cps]

        f_mat = f_up = f_7p = f_c165 = f_buy = f_buy_up = f_buy_7p = 0
        f_qual_cp_stock = f_qual_buy_cp_stock = 0
        prev_f_buy_ord: Optional[int] = None
        g_mat = g_up = g_7p = g_c165 = g_buy = g_buy_up = g_buy_7p = 0
        g_qual_cp_stock = g_qual_buy_cp_stock = 0
        prev_g_buy_ord: Optional[int] = None
        s_flags: Counter = Counter()
        s_trap_buys = 0
        s_first_trap_diag: dict[str, Any] = {}

        for k, cp in enumerate(cps):
            loc = dec_bars[k]
            if loc >= len(d_arr):
                continue
            t0 = int(cp.get("_filed_ord") or 0)
            best_j: Optional[int] = None
            best_diff = 10**9
            for j in range(k + 1, len(cps)):
                dt = int(cps[j].get("_filed_ord") or 0) - t0
                if 1640 <= dt <= 2100 and abs(dt - 1826) < best_diff:
                    best_diff = abs(dt - 1826)
                    best_j = j

            delist_zero = False
            if best_j is None:
                if is_del and (len(d_arr) - 1 - loc) <= 1450:
                    delist_zero = True
                    yrs = 5.0
                else:
                    continue
            else:
                yrs = (int(cps[best_j].get("_filed_ord") or 0) - t0) / 365.25

            all_cp_count += 1
            next_loc = dec_bars[k + 1] if (k + 1 < len(cps) and dec_bars[k + 1] < len(d_arr)) else len(d_arr)
            next_loc = max(loc + 1, next_loc)

            fin0 = cp.get("financials") or {}
            rf0 = float(rf_arr[loc])
            denom0 = float(sp_pref[loc - 1]) if loc > 0 else 1.0
            sp_mult0 = (float(sp_pref[loc]) / denom0) if denom0 > 0 else 1.0
            sh_loc0 = float(fin0.get("total_shares") or 0.0) * sp_mult0
            sh_base0 = sh_loc0 / max(float(sp_pref[loc]), 1e-12)

            if fin0.get("ttm_fcf") is not None:
                fcf0_tot = float(fin0["ttm_fcf"])
            elif fin0.get("ttm_ocf") is not None:
                fcf0_tot = float(fin0["ttm_ocf"]) - abs(float(fin0.get("ttm_capex") or 0.0))
            else:
                fcf0_tot = 0.0
            ni0_tot = float(fin0.get("ttm_net_income") or 0.0)

            if delist_zero:
                fcf5_tot = 0.0
                ni5_tot = 0.0
                sh_base0_eff = sh_base0 if sh_base0 > 0 else 1.0
                sh_base5_eff = sh_base0_eff
            else:
                assert best_j is not None
                loc5 = min(len(d_arr) - 1, dec_bars[best_j])
                fin5 = cps[best_j].get("financials") or {}
                denom5 = float(sp_pref[loc5 - 1]) if loc5 > 0 else 1.0
                sp_mult5 = (float(sp_pref[loc5]) / denom5) if denom5 > 0 else 1.0
                sh_loc5 = float(fin5.get("total_shares") or 0.0) * sp_mult5
                sh_base5 = sh_loc5 / max(float(sp_pref[loc5]), 1e-12)
                sr_05 = float(sp_pref[loc5]) / max(float(sp_pref[loc]), 1e-12)
                sh_base0_eff, sh_base5_eff, _used_sh = _align_split_shares(sh_base0, sh_base5, sr_05)
                if fin5.get("ttm_fcf") is not None:
                    fcf5_tot = float(fin5["ttm_fcf"])
                elif fin5.get("ttm_ocf") is not None:
                    fcf5_tot = float(fin5["ttm_ocf"]) - abs(float(fin5.get("ttm_capex") or 0.0))
                else:
                    fcf5_tot = 0.0
                ni5_tot = float(fin5.get("ttm_net_income") or 0.0)

            fcf_ps_0 = fcf0_tot / sh_base0_eff
            fcf_ps_5 = fcf5_tot / sh_base5_eff
            eps_0 = ni0_tot / sh_base0_eff
            eps_5 = ni5_tot / sh_base5_eff

            fcf_up = (fcf_ps_0 > 0.0) and (fcf_ps_5 > fcf_ps_0)
            fcf_7p = (fcf_ps_0 > 0.0) and (fcf_ps_5 >= fcf_ps_0 * (1.07 ** yrs))
            fcf_cagr = ((fcf_ps_5 / fcf_ps_0) ** (1.0 / yrs) - 1.0) if (fcf_ps_0 > 0.0 and fcf_ps_5 > 0.0 and yrs > 0.0) else None

            gaap_up = (eps_0 > 0.0) and (eps_5 > eps_0)
            gaap_7p = (eps_0 > 0.0) and (eps_5 >= eps_0 * (1.07 ** yrs))

            # Frozen minimum market multiple during [loc, next_loc) (immune to candidate output!)
            min_px_norm = float(px_arr[loc])
            for t_loc in range(loc, next_loc):
                sp_w = float(sp_pref[t_loc]) / max(float(sp_pref[loc]), 1e-12)
                px_n = float(px_arr[t_loc]) * sp_w
                if px_n < min_px_norm:
                    min_px_norm = px_n
            nfa0 = _frozen_nfa_conserv(fin0, rf0)
            sh_val = sh_loc0 if sh_loc0 > 0 else 0.0

            if fcf0_tot > 0.0 and sh_val > 0.0:
                op_ev_min = min_px_norm * sh_val - nfa0
                ev_fcf_min: Optional[float] = 0.01 if op_ev_min <= 0.0 else (op_ev_min / fcf0_tot)
            else:
                ev_fcf_min = None

            if ni0_tot > 0.0 and sh_val > 0.0:
                gaap_pe_min: Optional[float] = (min_px_norm * sh_val) / ni0_tot
            else:
                gaap_pe_min = None

            f_cheap_165 = ev_fcf_min is not None and 0.0 < ev_fcf_min <= 16.5
            f_cheap_150 = ev_fcf_min is not None and 0.0 < ev_fcf_min <= 15.0
            g_cheap_165 = gaap_pe_min is not None and 0.0 < gaap_pe_min <= 16.5
            g_cheap_150 = gaap_pe_min is not None and 0.0 < gaap_pe_min <= 15.0

            # Candidate evaluation (only supplies buy/reject decision, NEVER alters ground truth!)
            cp_ev = cp
            if abs(sp_mult0 - 1.0) > 1e-6 and sh_val > 0.0:
                cp_ev = dict(cp, financials=dict(fin0, total_shares=sh_val))
            ev = v2_mod.evaluate_v2_checkpoint(cp_ev, rf_10y=rf0, mode=mode)
            for rft in ev.get("red_flags") or ():
                flag_counts[rft] += 1
                s_flags[rft] += 1
            q_ok = bool(ev.get("qualified", False)) and str(ev.get("moat_status") or "").upper() == "INTACT"
            fp = ev.get("fair_buy_line")
            buy_ok = False
            buy_bar = loc
            buy_px_norm = float(px_arr[loc])
            if q_ok and isinstance(fp, (int, float)) and math.isfinite(fp) and fp > 0.0:
                for t_loc in range(loc, next_loc):
                    sp_w = float(sp_pref[t_loc]) / max(float(sp_pref[loc]), 1e-12)
                    px_n = float(px_arr[t_loc]) * sp_w
                    if px_n <= float(fp):
                        buy_ok = True
                        buy_bar = t_loc
                        buy_px_norm = px_n
                        break
            if blocked_buy_checkpoints and (sym, str(cp.get("filed_date") or "")) in blocked_buy_checkpoints:
                buy_ok = False

            ev_fcf_buy: Optional[float] = None
            gaap_pe_buy: Optional[float] = None
            if buy_ok and sh_val > 0.0:
                if fcf0_tot > 0.0:
                    op_ev_b = buy_px_norm * sh_val - nfa0
                    ev_fcf_buy = 0.01 if op_ev_b <= 0.0 else (op_ev_b / fcf0_tot)
                if ni0_tot > 0.0:
                    gaap_pe_buy = (buy_px_norm * sh_val) / ni0_tot

            is_dis = False
            dis_mature = False
            if buy_ok:
                if is_del:
                    distress_delist_buy_cps += 1
                if grp == "D_fraud_delist":
                    d_fraud_buy_cps += 1
                if is_del or (len(d_arr) - 1 - buy_bar) >= 630:
                    dis_mature = True
                    is_dis = el._check_disaster_after(panel, s, cps, k, buy_bar)

            # Update buckets for FCF primary and GAAP companion
            for buckets, up_ok, c7_ok, c165, c150, mult_buy in (
                ((fcf_all, fcf_by_mkt[mkt]), fcf_up, fcf_7p, f_cheap_165, f_cheap_150, ev_fcf_buy),
                ((gaap_all, gaap_by_mkt[mkt]), gaap_up, gaap_7p, g_cheap_165, g_cheap_150, gaap_pe_buy),
            ):
                is_qual_cp = up_ok and c7_ok and c165
                is_trap_165 = c165 and (not up_ok or not c7_ok)
                is_trap_150 = c150 and (not up_ok or not c7_ok)
                for bk in buckets:
                    bk["matured_cps"] += 1
                    if not q_ok:
                        bk["buy_fund_excl_cps"] += 1
                    elif not buy_ok:
                        bk["buy_val_excl_cps"] += 1
                    if not is_qual_cp:
                        bk["unqualified_cps"] += 1
                        if not buy_ok:
                            bk["unqualified_cp_excl"] += 1
                    else:
                        bk["true_qual_cps"] += 1
                        if buy_ok:
                            bk["true_qual_buy_cps"] += 1
                    if is_trap_165:
                        bk["cheap_trap_cps"] += 1
                        if not buy_ok:
                            bk["cheap_trap_cp_excl"] += 1
                            if not q_ok:
                                bk["cheap_trap_fund_excl"] += 1
                            else:
                                bk["cheap_trap_val_excl"] += 1
                    if is_trap_150:
                        bk["cheap_15_trap_cps"] += 1
                        if not buy_ok:
                            bk["cheap_15_trap_cp_excl"] += 1
                    if buy_ok:
                        bk["matured_buys"] += 1
                        if up_ok:
                            bk["posterior_5y_up_num"] += 1
                        if c7_ok:
                            bk["posterior_5y_7pct_num"] += 1
                        if mult_buy is not None and 0.0 < mult_buy <= 15.0:
                            bk["posterior_le_15x_num"] += 1
                        if mult_buy is not None and 0.0 < mult_buy <= 16.5:
                            bk["posterior_le_16_5x_num"] += 1
                        if dis_mature:
                            bk["posterior_disaster_den"] += 1
                            if is_dis:
                                bk["posterior_disaster_num"] += 1

            f_mat += 1
            f_up += 1 if fcf_up else 0
            f_7p += 1 if fcf_7p else 0
            f_c165 += 1 if f_cheap_165 else 0
            if fcf_up and fcf_7p and f_cheap_165:
                f_qual_cp_stock += 1
                if buy_ok:
                    f_qual_buy_cp_stock += 1
            if buy_ok:
                f_buy += 1
                f_buy_up += 1 if fcf_up else 0
                f_buy_7p += 1 if fcf_7p else 0
                if prev_f_buy_ord is None or (t0 - prev_f_buy_ord) > 400:
                    for bk in (fcf_all, fcf_by_mkt[mkt]):
                        bk["buy_episodes"] += 1
                        if fcf_up:
                            bk["episode_5y_up_num"] += 1
                        if fcf_7p:
                            bk["episode_5y_7pct_num"] += 1
                prev_f_buy_ord = t0

            g_mat += 1
            g_up += 1 if gaap_up else 0
            g_7p += 1 if gaap_7p else 0
            g_c165 += 1 if g_cheap_165 else 0
            if gaap_up and gaap_7p and g_cheap_165:
                g_qual_cp_stock += 1
                if buy_ok:
                    g_qual_buy_cp_stock += 1
            if buy_ok:
                g_buy += 1
                g_buy_up += 1 if gaap_up else 0
                g_buy_7p += 1 if gaap_7p else 0
                if prev_g_buy_ord is None or (t0 - prev_g_buy_ord) > 400:
                    for bk in (gaap_all, gaap_by_mkt[mkt]):
                        bk["buy_episodes"] += 1
                        if gaap_up:
                            bk["episode_5y_up_num"] += 1
                        if gaap_7p:
                            bk["episode_5y_7pct_num"] += 1
                prev_g_buy_ord = t0

            if buy_ok and (not fcf_up or not fcf_7p):
                s_trap_buys += 1
                if not s_first_trap_diag:
                    m_d = ev.get("metrics") or {}
                    s_first_trap_diag = {
                        "filed": cp.get("filed_date"),
                        "fcf_ps_cagr": round(fcf_cagr, 4) if fcf_cagr is not None else None,
                        "fcf_up": fcf_up,
                        "ev_fcf_buy": round(ev_fcf_buy, 2) if ev_fcf_buy is not None else None,
                        "fcf_to_ni": m_d.get("fcf_to_ni"),
                        "net_debt_to_fcf": m_d.get("net_debt_to_fcf"),
                        "median_fcf_roic": m_d.get("median_fcf_roic"),
                        "share_shrink_cagr": m_d.get("share_shrink_cagr"),
                        "capex_to_ocf": m_d.get("capex_to_ocf"),
                    }

            if include_samples:
                checkpoint_samples.append({
                    "symbol": sym,
                    "market": mkt,
                    "filed": cp.get("filed_date"),
                    "yrs": round(yrs, 4),
                    "fcf_ps_0": round(fcf_ps_0, 4),
                    "fcf_5y_end": round(fcf_ps_5, 4),
                    "fcf_ps_cagr": round(fcf_cagr, 6) if fcf_cagr is not None else None,
                    "fcf_up_ok": fcf_up,
                    "fcf_7pct_ok": fcf_7p,
                    "ev_fcf_min": round(ev_fcf_min, 2) if ev_fcf_min is not None else None,
                    "gaap_pe_min": round(gaap_pe_min, 2) if gaap_pe_min is not None else None,
                    "buy_ok": buy_ok,
                    "q_ok": q_ok,
                    "ev_fcf_buy": round(ev_fcf_buy, 2) if ev_fcf_buy is not None else None,
                })

        # Company-equal posteriors and clean-compounder recall aggregation
        if f_buy > 0:
            for bk in (fcf_all, fcf_by_mkt[mkt]):
                bk["bought_enterprises"] += 1
                bk["company_equal_5y_up_sum"] += f_buy_up / f_buy
                bk["company_equal_5y_7pct_sum"] += f_buy_7p / f_buy
        is_clean_comp_f = (f_mat > 0) and (not is_del) and (
            (f_mat < 4 and f_qual_cp_stock > 0)
            or (f_mat >= 4 and (f_up / f_mat >= 0.80) and (f_7p / f_mat >= 0.50))
        )
        if is_clean_comp_f:
            for bk in (fcf_all, fcf_by_mkt[mkt]):
                bk["clean_compounder_cps"] += f_qual_cp_stock
                bk["clean_compounder_buy_cps"] += f_qual_buy_cp_stock
                if f_mat >= 4 and f_c165 > 0:
                    bk["clean_compounder_enterprises"] += 1
                    if f_buy > 0:
                        bk["clean_compounder_ent_bought"] += 1

        if g_buy > 0:
            for bk in (gaap_all, gaap_by_mkt[mkt]):
                bk["bought_enterprises"] += 1
                bk["company_equal_5y_up_sum"] += g_buy_up / g_buy
                bk["company_equal_5y_7pct_sum"] += g_buy_7p / g_buy
        is_clean_comp_g = (g_mat > 0) and (not is_del) and (
            (g_mat < 4 and g_qual_cp_stock > 0)
            or (g_mat >= 4 and (g_up / g_mat >= 0.80) and (g_7p / g_mat >= 0.50))
        )
        if is_clean_comp_g:
            for bk in (gaap_all, gaap_by_mkt[mkt]):
                bk["clean_compounder_cps"] += g_qual_cp_stock
                bk["clean_compounder_buy_cps"] += g_qual_buy_cp_stock
                if g_mat >= 4 and g_c165 > 0:
                    bk["clean_compounder_enterprises"] += 1
                    if g_buy > 0:
                        bk["clean_compounder_ent_bought"] += 1

        # Enterprise-level aggregation
        if f_mat >= 4 or (is_del and f_mat >= 1):
            p_f_up = f_up / f_mat
            p_f_7p = f_7p / f_mat
            f_biz_ok = (p_f_up >= 0.95) and (p_f_7p > 0.50)
            f_true_q = f_biz_ok and (f_c165 > 0)
            for bk in (fcf_all, fcf_by_mkt[mkt]):
                bk["eligible_enterprises"] += 1
                if f_true_q:
                    bk["true_qualified_enterprises"] += 1
                    if f_buy > 0:
                        bk["true_qualified_ent_bought"] += 1
                else:
                    bk["unqualified_enterprises"] += 1
                    if f_buy == 0:
                        bk["unqualified_ent_excl"] += 1
                    if not f_biz_ok:
                        bk["business_unqual_enterprises"] += 1
                        if f_buy == 0:
                            bk["business_unqual_ent_excl"] += 1
                        if f_c165 > 0:
                            bk["cheap_trap_enterprises"] += 1
                            if f_buy == 0:
                                bk["cheap_trap_ent_excl"] += 1
            if not f_biz_ok and f_buy > 0:
                leak_enterprises.append({
                    "symbol": sym,
                    "market": mkt,
                    "group": grp,
                    "mat_cps": f_mat,
                    "p_5y_up": round(p_f_up, 3),
                    "p_5y_7pct": round(p_f_7p, 3),
                    "buy_cps": f_buy,
                    "trap_buys": s_trap_buys,
                    "sample_trap": s_first_trap_diag,
                    "top_flags": s_flags.most_common(2),
                })

        if g_mat >= 4 or (is_del and g_mat >= 1):
            p_g_up = g_up / g_mat
            p_g_7p = g_7p / g_mat
            g_biz_ok = (p_g_up >= 0.95) and (p_g_7p > 0.50)
            g_true_q = g_biz_ok and (g_c165 > 0)
            for bk in (gaap_all, gaap_by_mkt[mkt]):
                bk["eligible_enterprises"] += 1
                if g_true_q:
                    bk["true_qualified_enterprises"] += 1
                    if g_buy > 0:
                        bk["true_qualified_ent_bought"] += 1
                else:
                    bk["unqualified_enterprises"] += 1
                    if g_buy == 0:
                        bk["unqualified_ent_excl"] += 1
                    if not g_biz_ok:
                        bk["business_unqual_enterprises"] += 1
                        if g_buy == 0:
                            bk["business_unqual_ent_excl"] += 1
                        if g_c165 > 0:
                            bk["cheap_trap_enterprises"] += 1
                            if g_buy == 0:
                                bk["cheap_trap_ent_excl"] += 1

    leak_enterprises.sort(key=lambda x: (-x["trap_buys"], -x["buy_cps"], x["symbol"]))
    out: dict[str, Any] = {
        "mode": mode,
        "evaluated_splits": sorted(evaluated_splits),
        "n_stocks": len(evaluated_symbols),
        "all_matured_cps": all_cp_count,
        "distress_delist_buy_cps": distress_delist_buy_cps,
        "d_fraud_buy_cps": d_fraud_buy_cps,
        "fcf_primary": _finalize_bucket(fcf_all),
        "gaap_companion": _finalize_bucket(gaap_all),
        "fcf_by_market": {m: _finalize_bucket(fcf_by_mkt[m]) for m in ("us", "hk", "cn")},
        "gaap_by_market": {m: _finalize_bucket(gaap_by_mkt[m]) for m in ("us", "hk", "cn")},
        "red_flag_counts": dict(flag_counts.most_common()),
        "leak_enterprises": leak_enterprises,
    }
    if include_samples:
        out["checkpoint_samples"] = checkpoint_samples
    return out


def compute_buffett_score(res: dict[str, Any], *, branch_count: int) -> float:
    fcf = res["fcf_primary"]
    return round(
        100.0
        + 40.0 * float(fcf["cheap_trap_cp_excl_rate"])
        + 30.0 * float(fcf["business_unqual_ent_excl_rate"])
        + 25.0 * min(float(fcf["posterior_5y_up_rate"]), 0.98)
        + 10.0 * min(float(fcf["posterior_5y_7pct_rate"]), 0.80)
        + 10.0 * min(float(fcf["posterior_le_15x_rate"]), 1.00)
        - 60.0 * float(fcf["posterior_disaster_rate"])
        + 8.0 * min(float(fcf["true_qual_cp_recall"]), 0.75)
        - 0.02 * max(0, int(branch_count) - 250),
        4,
    )


def compute_buffett_score_v2(res: dict[str, Any], *, branch_count: int) -> float:
    fcf = res["fcf_primary"]
    return round(
        100.0
        + 45.0 * min(float(fcf["company_equal_post_5y_up_rate"]), 0.98)
        + 30.0 * min(float(fcf["company_equal_post_5y_7pct_rate"]), 0.90)
        + 25.0 * min(float(fcf["episode_post_5y_up_rate"]), 0.98)
        + 15.0 * min(float(fcf["episode_post_5y_7pct_rate"]), 0.90)
        + 20.0 * min(float(fcf["posterior_5y_up_rate"]), 0.98)
        + 15.0 * min(float(fcf["posterior_5y_7pct_rate"]), 0.90)
        + 30.0 * float(fcf["cheap_trap_cp_excl_rate"])
        + 25.0 * float(fcf["business_unqual_ent_excl_rate"])
        + 10.0 * min(float(fcf["posterior_le_16_5x_rate"]), 1.00)
        + 12.0 * min(float(fcf["true_qual_ent_recall"]), 0.80)
        + 10.0 * min(float(fcf["clean_compounder_cp_recall"]), 0.80)
        - 80.0 * float(fcf["posterior_disaster_rate"])
        - 0.02 * max(0, int(branch_count) - 275),
        4,
    )


# ---------------------------------------------------------------------------
# Subcommand 2: ingest-rounds (bounded parallel fetch + dual-track logging)
# ---------------------------------------------------------------------------

def _count_matured_5y_quick(bars: list[dict[str, Any]], cps: list[dict[str, Any]], is_del: bool) -> int:
    if not bars or not cps:
        return 0
    if is_del:
        return 1
    bar_dates = [b["date"] for b in bars]
    ords: list[int] = []
    for cp in cps:
        fd = str(cp.get("filed_date") or cp.get("max_filed") or "")[:10]
        try:
            ords.append(date.fromisoformat(fd).toordinal())
        except ValueError:
            ords.append(0)
    last_ord = date.fromisoformat(bar_dates[-1][:10]).toordinal()
    cnt = 0
    for i, o0 in enumerate(ords):
        if o0 <= 0:
            continue
        if any(1640 <= (ords[j] - o0) <= 2100 for j in range(i + 1, len(ords))):
            cnt += 1
        elif is_del and (last_ord - o0) <= 2000:
            cnt += 1
    return cnt


def _fetch_one_stock(
    row: dict[str, Any],
    *,
    loop_dir: Path,
    work_root: Path,
    end_date: str,
    p1_ts: int,
    p2_ts: int,
    shared_ctx: dict[str, Any],
) -> tuple[Optional[dict[str, Any]], Optional[dict[str, str]]]:
    sym = str(row["symbol"]).strip()
    mkt = str(row["market"]).strip().lower()
    fpy = int(row.get("filings_per_year") or (2 if mkt == "hk" else 4))
    comp = str(row.get("company") or sym)
    cohort = str(row.get("cohort") or "current")
    grp = str(row.get("legacy_group") or ("D_fraud_delist" if row.get("delisted") else "INDEX_POOL"))
    sd = "2013-01-01"
    end_dt = date.fromisoformat(end_date)
    delist_cutoff = (end_dt - timedelta(days=90)).isoformat()

    bars_dir = loop_dir / "bars_store"
    cps_dir = loop_dir / "checkpoints_store"
    raw_cache = loop_dir / "raw_cache"

    # Priority 0: read-only reuse from current loop_dir local store (idempotent & offline-safe)
    own_bars_p = bars_dir / f"{sym}.json"
    own_cps_p = cps_dir / f"{sym}.json"
    ex_bars_p = work_root / "exclusion_loop" / "bars_store" / f"{sym}.json"
    ex_cps_p = work_root / "exclusion_loop" / "checkpoints_store" / f"{sym}.json"
    try:
        if own_bars_p.is_file() and own_cps_p.is_file() and own_bars_p.stat().st_size > 200 and own_cps_p.stat().st_size > 200:
            mb = json.loads(own_bars_p.read_text(encoding="utf-8"))
            cps = json.loads(own_cps_p.read_text(encoding="utf-8"))
            is_del = bool(row.get("delisted", False)) or (mb[-1]["date"] < delist_cutoff)
            mat_n = _count_matured_5y_quick(mb, cps, is_del)
            if len(mb) < 200 or len(cps) < 4 or mat_n < 1:
                raise RuntimeError(f"cached_insufficient bars={len(mb)} cps={len(cps)} mat5y={mat_n}")
            return {
                "symbol": sym, "company": comp, "market": mkt, "group": grp, "cohort": cohort,
                "source_index": row.get("source_index", ""), "filings_per_year": fpy,
                "delisted": is_del, "delisted_residual_ratio": 0.0 if is_del else 1.0,
                "source": "loop_local_cache", "bars": len(mb), "cps": len(cps), "mat5y": mat_n,
                "last_date": mb[-1]["date"],
            }, None

        import pit_cn_hk_data
        import val_backtest
        from core.http_client import http_get
        from providers.sec_xbrl import SEC_COMPANYFACTS_URL

        ex_raw = work_root / "exclusion_loop" / "raw_cache"
        cfg = shared_ctx["cfg"]
        sec = shared_ctx["sec"]
        sina = shared_ctx["sina"]
        ws = shared_ctx["ws"]
        tk = shared_ctx["tk"]
        us10y_pts = shared_ctx["us10y_pts"]
        us3m_pts = shared_ctx["us3m_pts"]
        sp_rows = shared_ctx["sp_rows"]
        cn10y_pts = shared_ctx["cn10y_pts"]
        cn3m_pts = shared_ctx["cn3m_pts"]
        h00300_rows = shared_ctx["h00300_rows"]
        fx_pts = shared_ctx["fx_pts"]
        sec_tk_map = shared_ctx["sec_tk_map"]
        yt = el.derive_yahoo_ticker(sym, mkt)

        if mkt == "us":
            cik10 = str(row.get("cik") or "").strip()
            if not cik10:
                key_t = (sym[2:] if sym.startswith("us") else sym).upper()
                hit = sec_tk_map.get(key_t) or sec_tk_map.get(key_t.replace("-", "."))
                if not hit:
                    raise RuntimeError(f"SEC CIK missing for {sym}")
                cik10 = hit[0]
            xp = raw_cache / "xbrl_cache" / f"{sym}_companyfacts.json"
            ex_xp = ex_raw / "xbrl_cache" / f"{sym}_companyfacts.json"
            if not (xp.is_file() and xp.stat().st_size > 1000):
                if ex_xp.is_file() and ex_xp.stat().st_size > 1000:
                    shutil.copy2(ex_xp, xp)
                else:
                    _rate_wait(_SEC_LOCK, _SEC_LAST_TS, 0.22)
                    raw_txt = http_get(SEC_COMPANYFACTS_URL.format(cik=cik10), headers=sec._sec_headers(), timeout=25.0, use_proxy=bool(cfg.proxy), proxy=cfg.proxy)
                    xp.write_text(raw_txt, encoding="utf-8")
            kp = raw_cache / "sina_kline_cache" / f"{sym}.json"
            ex_kp = ex_raw / "sina_kline_cache" / f"{sym}.json"
            if not (kp.is_file() and kp.stat().st_size > 100) and ex_kp.is_file() and ex_kp.stat().st_size > 100:
                shutil.copy2(ex_kp, kp)
            if kp.is_file() and kp.stat().st_size > 100:
                sina_bars = json.loads(kp.read_text(encoding="utf-8"))
            else:
                env = sina.fetch("kline", sym, start="2012-01-01", end=end_date, fq="none")
                sina_bars = sorted([dict(b) for b in ((env.data or {}).get("bars") or []) if isinstance(b, dict) and b.get("date")], key=lambda x: str(x["date"]))
                kp.write_text(json.dumps(sina_bars, ensure_ascii=False), encoding="utf-8")
            splits: dict[str, float] = {}
            yp = raw_cache / "yahoo_cache" / f"{yt}.json"
            try:
                if not (yp.is_file() and yp.stat().st_size > 1000):
                    _rate_wait(_YAHOO_LOCK, _YAHOO_LAST_TS, 0.22)
                y_raw = el._fetch_yahoo_json(yt, yp, p1_ts, p2_ts, retries=1)
                y_rows, splits = val_backtest._parse_yahoo_series(y_raw)
                mb, _ = val_backtest._merge_daily_bars(y_rows, splits, sina_bars, sp_rows, us10y_pts, us3m_pts=us3m_pts, end_date=end_date)
                src_note = "yahoo+sina"
            except Exception:
                mb = el._build_us_bars_from_sina(sina_bars=sina_bars, sp_rows=sp_rows, us10y_pts=us10y_pts, us3m_pts=us3m_pts, end_date=end_date)
                src_note = "sina_fallback"
            mb = [b for b in mb if b["date"] >= sd]
            if len(mb) < 200:
                raise RuntimeError(f"bars={len(mb)}<200")
            payload = json.loads(xp.read_text(encoding="utf-8"))
            cps = extract_us_pit_checkpoints(CompanyFactsIndex.from_payload(payload), us10y_pts=us10y_pts, start_date=sd, end_date=end_date, splits_by_date=splits)
        else:
            ws_p = raw_cache / "westock_cache" / f"{sym}.json"
            ex_ws_p = ex_raw / "westock_cache" / f"{sym}.json"
            if not (ws_p.is_file() and ws_p.stat().st_size > 200) and ex_ws_p.is_file() and ex_ws_p.stat().st_size > 200:
                shutil.copy2(ex_ws_p, ws_p)
            if ws_p.is_file() and ws_p.stat().st_size > 200:
                ws_t = json.loads(ws_p.read_text(encoding="utf-8"))
            else:
                ws_t = dict(ws.fetch("financials", sym, years=20).data or {})
                ws_p.write_text(json.dumps(ws_t, ensure_ascii=False), encoding="utf-8")
            if not (ws_t.get("income") or []):
                raise RuntimeError("empty westock income")
            tk_p = raw_cache / "tk_none_cache" / f"{sym}.json"
            ex_tk_p = ex_raw / "tk_none_cache" / f"{sym}.json"
            if not (tk_p.is_file() and tk_p.stat().st_size > 100) and ex_tk_p.is_file() and ex_tk_p.stat().st_size > 100:
                shutil.copy2(ex_tk_p, tk_p)
            if tk_p.is_file() and tk_p.stat().st_size > 100:
                tk_bars = json.loads(tk_p.read_text(encoding="utf-8"))
            else:
                _rate_wait(_TK_LOCK, _TK_LAST_TS, 0.20)
                env = tk.fetch("kline", sym, start="2012-01-01", end=end_date, fq="none")
                tk_bars = [dict(b) for b in ((env.data or {}).get("bars") or []) if isinstance(b, dict) and b.get("date")]
                if not tk_bars:
                    time.sleep(0.6)
                    _rate_wait(_TK_LOCK, _TK_LAST_TS, 0.20)
                    env = tk.fetch("kline", sym, start="2012-01-01", end=end_date, fq="none")
                    tk_bars = [dict(b) for b in ((env.data or {}).get("bars") or []) if isinstance(b, dict) and b.get("date")]
                if not tk_bars:
                    raise RuntimeError("transient_empty_tk_none")
                tk_p.write_text(json.dumps(tk_bars, ensure_ascii=False), encoding="utf-8")
            splits = {}
            y_divs: list[tuple[str, float]] = []
            yp = raw_cache / "yahoo_cache" / f"{yt}.json"
            try:
                if not (yp.is_file() and yp.stat().st_size > 1000):
                    _rate_wait(_YAHOO_LOCK, _YAHOO_LAST_TS, 0.22)
                y_raw = el._fetch_yahoo_json(yt, yp, p1_ts, p2_ts, retries=1)
                y_rows, splits = val_backtest._parse_yahoo_series(y_raw)
                y_divs = pit_cn_hk_data.parse_yahoo_dividends(y_raw)
                mb, _ = pit_cn_hk_data.merge_cn_hk_daily_bars(
                    market=mkt, yahoo_rows=y_rows, splits_by_date=splits, tk_bars=tk_bars,
                    h00300_rows=h00300_rows, cn10y_pts=cn10y_pts, cn3m_pts=cn3m_pts, fx_pts=fx_pts, end_date=end_date,
                )
                src_note = "yahoo+tk"
            except Exception:
                qfq_p = raw_cache / "tk_qfq_cache" / f"{sym}.json"
                if qfq_p.is_file() and qfq_p.stat().st_size > 100:
                    tk_qfq = json.loads(qfq_p.read_text(encoding="utf-8"))
                else:
                    _rate_wait(_TK_LOCK, _TK_LAST_TS, 0.20)
                    eq = tk.fetch("kline", sym, start="2012-01-01", end=end_date, fq="qfq")
                    tk_qfq = [dict(b) for b in ((eq.data or {}).get("bars") or []) if isinstance(b, dict) and b.get("date")]
                    if not tk_qfq:
                        time.sleep(0.6)
                        _rate_wait(_TK_LOCK, _TK_LAST_TS, 0.20)
                        eq = tk.fetch("kline", sym, start="2012-01-01", end=end_date, fq="qfq")
                        tk_qfq = [dict(b) for b in ((eq.data or {}).get("bars") or []) if isinstance(b, dict) and b.get("date")]
                    if tk_qfq:
                        qfq_p.write_text(json.dumps(tk_qfq, ensure_ascii=False), encoding="utf-8")
                mb = el._build_cn_hk_bars_from_tencent(
                    market=mkt, tk_none_bars=tk_bars, tk_qfq_bars=tk_qfq,
                    h00300_rows=h00300_rows, cn10y_pts=cn10y_pts, cn3m_pts=cn3m_pts, fx_pts=fx_pts, end_date=end_date,
                )
                src_note = "tk_fallback"
            mb = [b for b in mb if b["date"] >= sd]
            if len(mb) < 200:
                raise RuntimeError(f"bars={len(mb)}<200")
            cps = pit_cn_hk_data.extract_cn_hk_checkpoints(
                market=mkt, westock_tables=ws_t, cn10y_pts=cn10y_pts,
                yahoo_divs=y_divs, splits_by_date=splits, start_date=sd, end_date=end_date,
                filings_per_year=fpy, hithink_tables=None,
            )

        is_del = bool(row.get("delisted", False)) or (mb[-1]["date"] < delist_cutoff)
        mat_n = _count_matured_5y_quick(mb, cps, is_del)
        if len(cps) < 4 or mat_n < 1:
            raise RuntimeError(f"insufficient_5y cps={len(cps)} mat5y={mat_n}")

        (bars_dir / f"{sym}.json").write_text(json.dumps(mb, ensure_ascii=False), encoding="utf-8")
        (cps_dir / f"{sym}.json").write_text(json.dumps(cps, ensure_ascii=False), encoding="utf-8")
        return {
            "symbol": sym, "company": comp, "market": mkt, "group": grp, "cohort": cohort,
            "source_index": row.get("source_index", ""), "filings_per_year": fpy,
            "delisted": is_del, "delisted_residual_ratio": 0.0 if is_del else 1.0,
            "source": src_note, "bars": len(mb), "cps": len(cps), "mat5y": mat_n,
            "last_date": mb[-1]["date"],
        }, None
    except Exception as exc:
        return None, {"symbol": sym, "market": mkt, "error": str(exc)[:220]}


def _assign_cohort_splits(rows: list[dict[str, Any]], *, next_gen: int, seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed + next_gen * 1009)
    by_s: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        by_s.setdefault((r["market"], r.get("cohort", "current")), []).append(r)
    blind_lbl = f"blind_gen_{next_gen}"
    out: list[dict[str, Any]] = []
    toggle = 0
    for key in sorted(by_s.keys()):
        grp = sorted(by_s[key], key=lambda x: x["symbol"])
        rng.shuffle(grp)
        if len(grp) == 1:
            grp[0]["split"] = "train" if (toggle % 2 == 0) else blind_lbl
            toggle += 1
        else:
            n_tr = max(1, min(len(grp) - 1, int(round(len(grp) * 0.5))))
            for i, r in enumerate(grp):
                r["split"] = "train" if i < n_tr else blind_lbl
        for r in grp:
            r["generation"] = next_gen
            out.append(r)
    return out


def _pick_round_candidates(
    remaining: list[dict[str, Any]],
    *,
    round_num: int,
    batch_size: int,
    seed: int,
    max_attempts: int,
) -> list[dict[str, Any]]:
    rng = random.Random(seed + round_num * 1009)
    # Target quotas for 15: 6 US, 3 HK, 6 CN (2-3 historical_removed overall)
    target_mkt = {"us": int(round(batch_size * 0.40)), "hk": max(2, int(round(batch_size * 0.20)))}
    target_mkt["cn"] = max(1, batch_size - target_mkt["us"] - target_mkt["hk"])

    hist_by_m = {m: [c for c in remaining if c["market"] == m and c.get("cohort") == "historical_removed"] for m in ("us", "hk", "cn")}
    cur_by_m = {m: [c for c in remaining if c["market"] == m and c.get("cohort") != "historical_removed"] for m in ("us", "hk", "cn")}
    for m in ("us", "hk", "cn"):
        rng.shuffle(hist_by_m[m])
        rng.shuffle(cur_by_m[m])

    # Interleave so primary queue matches quota (including ~1 historical_removed per market when available)
    ordered: list[dict[str, Any]] = []
    seen_s: set[str] = set()
    # First wave: exact quota with up to 1 hist per market (3 hist total)
    for m in ("us", "hk", "cn"):
        quota = target_mkt[m]
        take_h = min(1, len(hist_by_m[m]))
        take_c = max(0, quota - take_h)
        for x in (hist_by_m[m][:take_h] + cur_by_m[m][:take_c]):
            if x["symbol"] not in seen_s:
                ordered.append(x)
                seen_s.add(x["symbol"])
    # Backup wave: round-robin remaining across markets
    rem_all = [x for m in ("us", "hk", "cn") for x in (hist_by_m[m][1:] + cur_by_m[m])]
    rng.shuffle(rem_all)
    # Put extra market-matching backups first
    for x in rem_all:
        if x["symbol"] not in seen_s:
            ordered.append(x)
            seen_s.add(x["symbol"])
        if len(ordered) >= max_attempts:
            break
    return ordered[:max_attempts]


def _append_jsonl(path: Path, obj: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj, ensure_ascii=False) + "\n")


def _compact_metrics(ev: dict[str, Any]) -> dict[str, Any]:
    fp = ev["fcf_primary"]
    gp = ev["gaap_companion"]
    return {
        "n_stocks": ev["n_stocks"],
        "distress_delist_buy_cps": ev["distress_delist_buy_cps"],
        "fcf": {
            "matured_cps": fp["matured_cps"],
            "cheap_trap_cps": fp["cheap_trap_cps"],
            "cheap_trap_cp_excl_rate": fp["cheap_trap_cp_excl_rate"],
            "cheap_15_trap_cp_excl_rate": fp["cheap_15_trap_cp_excl_rate"],
            "unqual_cp_excl_rate": fp["unqualified_cp_excl_rate"],
            "biz_unqual_ents": fp["business_unqual_enterprises"],
            "biz_unqual_ent_excl_rate": fp["business_unqual_ent_excl_rate"],
            "full_unqual_ents": fp["unqualified_enterprises"],
            "full_unqual_ent_excl_rate": fp["unqualified_ent_excl_rate"],
            "cheap_trap_ents": fp["cheap_trap_enterprises"],
            "cheap_trap_ent_excl_rate": fp["cheap_trap_ent_excl_rate"],
            "true_qual_ents": fp["true_qualified_enterprises"],
            "true_qual_ent_recall": fp["true_qual_ent_recall"],
            "true_qual_cps": fp["true_qual_cps"],
            "true_qual_cp_recall": fp["true_qual_cp_recall"],
            "matured_buys": fp["matured_buys"],
            "post_5y_up": fp["posterior_5y_up_rate"],
            "post_5y_7pct": fp["posterior_5y_7pct_rate"],
            "post_le_15x": fp["posterior_le_15x_rate"],
            "post_le_16_5x": fp["posterior_le_16_5x_rate"],
            "post_disaster": fp["posterior_disaster_rate"],
            "bought_enterprises": fp["bought_enterprises"],
            "company_equal_post_5y_up": fp["company_equal_post_5y_up_rate"],
            "company_equal_post_5y_7pct": fp["company_equal_post_5y_7pct_rate"],
            "buy_episodes": fp["buy_episodes"],
            "episode_post_5y_up": fp["episode_post_5y_up_rate"],
            "episode_post_5y_7pct": fp["episode_post_5y_7pct_rate"],
            "clean_compounder_cps": fp["clean_compounder_cps"],
            "clean_compounder_buy_cps": fp["clean_compounder_buy_cps"],
            "clean_compounder_cp_recall": fp["clean_compounder_cp_recall"],
            "clean_compounder_enterprises": fp["clean_compounder_enterprises"],
            "clean_compounder_ent_bought": fp["clean_compounder_ent_bought"],
            "clean_compounder_ent_recall": fp["clean_compounder_ent_recall"],
        },
        "gaap": {
            "matured_cps": gp["matured_cps"],
            "cheap_trap_cps": gp["cheap_trap_cps"],
            "cheap_trap_cp_excl_rate": gp["cheap_trap_cp_excl_rate"],
            "unqual_cp_excl_rate": gp["unqualified_cp_excl_rate"],
            "biz_unqual_ents": gp["business_unqual_enterprises"],
            "biz_unqual_ent_excl_rate": gp["business_unqual_ent_excl_rate"],
            "full_unqual_ents": gp["unqualified_enterprises"],
            "full_unqual_ent_excl_rate": gp["unqualified_ent_excl_rate"],
            "true_qual_ents": gp["true_qualified_enterprises"],
            "true_qual_ent_recall": gp["true_qual_ent_recall"],
            "matured_buys": gp["matured_buys"],
            "post_5y_up": gp["posterior_5y_up_rate"],
            "post_5y_7pct": gp["posterior_5y_7pct_rate"],
            "post_le_16_5x": gp["posterior_le_16_5x_rate"],
            "bought_enterprises": gp["bought_enterprises"],
            "company_equal_post_5y_up": gp["company_equal_post_5y_up_rate"],
            "company_equal_post_5y_7pct": gp["company_equal_post_5y_7pct_rate"],
            "buy_episodes": gp["buy_episodes"],
            "episode_post_5y_up": gp["episode_post_5y_up_rate"],
            "episode_post_5y_7pct": gp["episode_post_5y_7pct_rate"],
            "clean_compounder_cps": gp["clean_compounder_cps"],
            "clean_compounder_buy_cps": gp["clean_compounder_buy_cps"],
            "clean_compounder_cp_recall": gp["clean_compounder_cp_recall"],
            "clean_compounder_enterprises": gp["clean_compounder_enterprises"],
            "clean_compounder_ent_bought": gp["clean_compounder_ent_bought"],
            "clean_compounder_ent_recall": gp["clean_compounder_ent_recall"],
        },
    }


def cmd_ingest_rounds(args: argparse.Namespace) -> dict[str, Any]:
    work_root = resolve_work_root(args.work_root or None)
    loop_dir = Path(args.loop_dir).expanduser().resolve() if args.loop_dir else (work_root / "buffett_20r_loop")
    uni = json.loads((loop_dir / "universe_master.json").read_text(encoding="utf-8"))
    all_cands: list[dict[str, Any]] = list(uni["candidates"])

    for d in ("bars_store", "checkpoints_store", "experiments", "raw_cache/xbrl_cache", "raw_cache/sina_kline_cache", "raw_cache/westock_cache", "raw_cache/tk_none_cache", "raw_cache/tk_qfq_cache", "raw_cache/yahoo_cache"):
        (loop_dir / d).mkdir(parents=True, exist_ok=True)

    reg_p = loop_dir / "pool_registry.json"
    if reg_p.is_file():
        reg = json.loads(reg_p.read_text(encoding="utf-8"))
    else:
        reg = {"version": "1.0", "current_generation": 0, "created_at": _now_iso(), "updated_at": _now_iso(), "stocks": [], "split_counts": {}}

    failed_p = loop_dir / "failed_symbols.json"
    failed_syms: set[str] = set(json.loads(failed_p.read_text(encoding="utf-8"))) if failed_p.is_file() else set()

    # Load shared macro caches & providers once (read-only from val_backtest)
    import pit_cn_hk_data
    import val_backtest
    from core.config import load_config
    from providers.sec_xbrl import SecXbrlProvider
    from providers.sina_us_kline import SinaUsKline
    from providers.tencent_kline import TencentKline
    from providers.westock import WestockProvider

    end_date = str(args.end_date)
    end_dt = date.fromisoformat(end_date)
    p1_ts = int(datetime(2012, 1, 1, tzinfo=timezone.utc).timestamp())
    p2_ts = val_backtest.yahoo_events_p2_ts(end_dt)
    b1_shared = work_root / "val_backtest"
    cal_shared = work_root / "val_calibration"

    us10y_pts, us3m_pts = val_backtest._load_us_rates_map(list(range(2012, end_dt.year + 1)), b1_shared / "treasury_csv", cal_shared / "treasury_csv")
    sp_raw = el._fetch_yahoo_json("^SP500TR", b1_shared / "yahoo_cache" / "SP500TR.json", p1_ts, p2_ts)
    sp_rows, _ = val_backtest._parse_yahoo_series(sp_raw)
    cn10y_pts, cn3m_pts = pit_cn_hk_data.load_cn_rates_series(list(range(2012, end_dt.year + 1)), b1_shared / "chinabond_cache")
    h00300_rows = pit_cn_hk_data.load_h00300_series(b1_shared / "csindex_cache" / "H00300.json", start="20120101", end=end_date.replace("-", ""))
    fx_pts = pit_cn_hk_data.load_hkdcny_fx_series(b1_shared / "fx_cache" / "HKDCNY.json")

    sec_tk_map: dict[str, tuple[str, str]] = {}
    tk_file = loop_dir / "universe_cache" / "sec_company_tickers.json"
    if tk_file.is_file():
        for v in json.loads(tk_file.read_text(encoding="utf-8")).values():
            sec_tk_map[str(v["ticker"]).upper().replace("-", ".")] = (str(v["cik_str"]).zfill(10), str(v["title"]))

    cfg = load_config()
    shared_ctx = {
        "cfg": cfg,
        "sec": SecXbrlProvider(cfg),
        "sina": SinaUsKline(),
        "ws": WestockProvider(config=cfg),
        "tk": TencentKline(config=cfg),
        "us10y_pts": us10y_pts, "us3m_pts": us3m_pts, "sp_rows": sp_rows,
        "cn10y_pts": cn10y_pts, "cn3m_pts": cn3m_pts, "h00300_rows": h00300_rows, "fx_pts": fx_pts,
        "sec_tk_map": sec_tk_map,
    }

    frozen_path = Path(args.frozen_baseline or (loop_dir / "frozen_v261_baseline.py")).resolve()
    active_path = Path(args.active_candidate or DEFAULT_V2_PATH).resolve()
    frozen_mod = el._load_v2_module(frozen_path)
    active_mod = el._load_v2_module(active_path)
    active_sha = el._sha256_file(active_path)

    frozen_log = loop_dir / "experiments" / "frozen_rounds.jsonl"
    evolving_log = loop_dir / "experiments" / "evolving_rounds.jsonl"

    batch_size = int(args.batch_size)
    max_attempts = batch_size + 28
    round_summaries: list[dict[str, Any]] = []

    for r_num in range(int(args.start_round), int(args.end_round) + 1):
        used_syms = {s["symbol"] for s in reg["stocks"]} | failed_syms
        remaining = [c for c in all_cands if c["symbol"] not in used_syms]
        target_mkt = {"us": int(round(batch_size * 0.40)), "hk": max(2, int(round(batch_size * 0.20)))}
        target_mkt["cn"] = max(1, batch_size - target_mkt["us"] - target_mkt["hk"])
        queue = _pick_round_candidates(remaining, round_num=r_num, batch_size=batch_size, seed=int(args.seed), max_attempts=max_attempts + 20)
        attempted_syms: set[str] = set()
        ingested: list[dict[str, Any]] = []
        mkt_ingested: Counter = Counter()
        round_fails: list[dict[str, str]] = []

        # Pull waves respecting per-market target quotas (cross-market fallback only when a market queue runs dry)
        while len(ingested) < batch_size:
            need_total = batch_size - len(ingested)
            wave: list[dict[str, Any]] = []
            # First pass: pick candidates from markets still below target quota
            for m_key in ("us", "hk", "cn"):
                m_need = max(0, target_mkt[m_key] - mkt_ingested[m_key])
                if m_need <= 0:
                    continue
                m_cands = [c for c in queue if c["market"] == m_key and c["symbol"] not in attempted_syms]
                for cand in m_cands[:m_need]:
                    if len(wave) >= min(max(need_total, 4), 8):
                        break
                    wave.append(cand)
                    attempted_syms.add(cand["symbol"])
            # Fallback pass: fill remaining wave slots from any unattempted market
            if len(wave) < min(max(need_total, 4), 8):
                for cand in queue:
                    if cand["symbol"] in attempted_syms:
                        continue
                    wave.append(cand)
                    attempted_syms.add(cand["symbol"])
                    if len(wave) >= min(max(need_total, 4), 8):
                        break
            if not wave:
                break
            with concurrent.futures.ThreadPoolExecutor(max_workers=int(args.workers)) as pool:
                futs = [
                    pool.submit(
                        _fetch_one_stock, row,
                        loop_dir=loop_dir, work_root=work_root, end_date=end_date,
                        p1_ts=p1_ts, p2_ts=p2_ts, shared_ctx=shared_ctx,
                    )
                    for row in wave
                ]
                for f in futs:
                    ok_row, err_row = f.result()
                    if ok_row is not None:
                        m_ok = ok_row["market"]
                        if len(ingested) < batch_size and (mkt_ingested[m_ok] < target_mkt[m_ok] or not any(c["market"] != m_ok and mkt_ingested[c["market"]] < target_mkt[c["market"]] and c["symbol"] not in attempted_syms for c in queue)):
                            ingested.append(ok_row)
                            mkt_ingested[m_ok] += 1
                    elif err_row is not None:
                        round_fails.append(err_row)
                        if _PERMANENT_FAIL_RE.search(err_row.get("error", "")):
                            failed_syms.add(err_row["symbol"])

        failed_p.write_text(json.dumps(sorted(failed_syms), ensure_ascii=False, indent=2), encoding="utf-8")
        if not ingested:
            raise RuntimeError(f"Round {r_num} ingested 0 valid stocks; failures={round_fails[:5]}")

        assigned = _assign_cohort_splits(ingested, next_gen=r_num, seed=int(args.seed))
        reg["stocks"].extend(assigned)
        reg["current_generation"] = max(int(reg["current_generation"]), r_num)
        reg["split_counts"] = dict(Counter(s["split"] for s in reg["stocks"]))
        panel = el._compile_master_panel(loop_dir, reg)

        all_splits = set(reg["split_counts"].keys())
        batch_syms = {s["symbol"] for s in assigned}

        # Track 1: Frozen V2.6.1 (never fed to train optimizer)
        f_batch_c = evaluate_buffett_panel(panel, frozen_mod, all_splits, mode="combs_15x", allow_symbols=batch_syms, include_samples=False)
        f_cum_c = evaluate_buffett_panel(panel, frozen_mod, all_splits, mode="combs_15x", include_samples=False)
        f_batch_d = evaluate_buffett_panel(panel, frozen_mod, all_splits, mode="dcf", allow_symbols=batch_syms, include_samples=False)
        f_cum_d = evaluate_buffett_panel(panel, frozen_mod, all_splits, mode="dcf", include_samples=False)

        f_rec = {
            "round": r_num,
            "ts": _now_iso(),
            "added": len(assigned),
            "failed_count": len(round_fails),
            "added_symbols": [s["symbol"] for s in assigned],
            "added_markets": dict(Counter(s["market"] for s in assigned)),
            "added_cohorts": dict(Counter(s["cohort"] for s in assigned)),
            "cum_stocks": panel.n_stocks,
            "combs_15x_batch": _compact_metrics(f_batch_c),
            "combs_15x_cum": _compact_metrics(f_cum_c),
            "dcf_batch": _compact_metrics(f_batch_d),
            "dcf_cum": _compact_metrics(f_cum_d),
        }
        _append_jsonl(frozen_log, f_rec)

        # Track 2: Passive tracking of current finalized incumbent on train & cumulative pool (zero tuning, zero holdout leak)
        e_tr = evaluate_buffett_panel(panel, active_mod, {"train"}, mode="combs_15x", include_samples=False)
        e_cum = evaluate_buffett_panel(panel, active_mod, all_splits, mode="combs_15x", include_samples=False)
        e_rec = {
            "round": r_num,
            "ts": _now_iso(),
            "active_sha256": active_sha[:16],
            "cum_stocks": panel.n_stocks,
            "train_combs_15x": _compact_metrics(e_tr),
            "cum_combs_15x": _compact_metrics(e_cum),
        }
        _append_jsonl(evolving_log, e_rec)

        summary_line = {
            "round": r_num,
            "added": len(assigned),
            "cum_stocks": panel.n_stocks,
            "failed": len(round_fails),
            "markets": f_rec["added_markets"],
            "frozen_c15_cum_trap_excl": f_cum_c["fcf_primary"]["cheap_trap_cp_excl_rate"],
            "frozen_c15_cum_ent_excl": f_cum_c["fcf_primary"]["business_unqual_ent_excl_rate"],
            "frozen_c15_cum_post_up": f_cum_c["fcf_primary"]["posterior_5y_up_rate"],
            "frozen_c15_cum_post_7p": f_cum_c["fcf_primary"]["posterior_5y_7pct_rate"],
            "frozen_c15_cum_buys": f_cum_c["fcf_primary"]["matured_buys"],
        }
        round_summaries.append(summary_line)
        print(json.dumps(summary_line, ensure_ascii=False), flush=True)

    return {"rounds_completed": len(round_summaries), "summaries": round_summaries, "current_generation": reg["current_generation"], "total_stocks": len(reg["stocks"])}


# ---------------------------------------------------------------------------
# Subcommand 3: verify-buffett-train (train-only physical isolation + hard guards)
# ---------------------------------------------------------------------------

def cmd_verify_buffett_train(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    work_root = resolve_work_root(args.work_root or None) if getattr(args, "work_root", "") else Path.home() / "invest_data" / "rehearsal"
    loop_dir = Path(args.loop_dir).expanduser().resolve() if args.loop_dir else (work_root / "buffett_20r_loop")
    reg = el._load_registry(loop_dir)
    cand_path = Path(args.candidate or DEFAULT_V2_PATH).resolve()
    frozen_path = Path(args.frozen_baseline or (loop_dir / "frozen_v261_baseline.py")).resolve()
    cand_sha = el._sha256_file(cand_path)

    ast_res = el.audit_candidate_ast(cand_path, max_branches=int(args.max_ast_branches))
    failures: list[str] = list(ast_res["issues"])

    pytest_ok, pytest_msg = True, "skipped"
    if not args.skip_pytest:
        pytest_ok, pytest_msg = el._run_pytest_gate([
            SKILL_DIR / "tests" / "test_v2_fcf_valuation.py",
            SKILL_DIR / "tests" / "test_pit_cn_hk_data.py",
            SKILL_DIR / "tests" / "test_buffett_20r_loop.py",
        ])
        if not pytest_ok:
            failures.append(f"PYTEST_FAILED:{pytest_msg}")

    panel = pb.load_panel_npz(loop_dir / "panel_master.npz")
    res: dict[str, Any] = {}
    base_res: dict[str, Any] = {}
    score = -999.0

    if not ast_res["bad_tokens"]:
        cand_mod = el._load_v2_module(cand_path)
        frozen_mod = el._load_v2_module(frozen_path)
        res = evaluate_buffett_panel(panel, cand_mod, {"train"}, mode="combs_15x", include_samples=False)
        base_res = evaluate_buffett_panel(panel, frozen_mod, {"train"}, mode="combs_15x", include_samples=False)
        assert res["evaluated_splits"] in ([], ["train"]), f"Blind leak in verify-buffett-train: {res['evaluated_splits']}"

        if res["distress_delist_buy_cps"] > 0:
            failures.append(f"DISTRESS_DELIST_BUY_LEAK:{res['distress_delist_buy_cps']}")

        # Recall floor vs frozen baseline (anti reject-all guard)
        ruler = str(getattr(args, "ruler", "v1") or "v1")
        if ruler == "v2":
            b_cc = base_res["fcf_primary"]["clean_compounder_buy_cps"]
            c_cc = res["fcf_primary"]["clean_compounder_buy_cps"]
            if b_cc > 0:
                min_cc = max(1, int(math.floor(0.65 * b_cc)))
                if c_cc < min_cc:
                    failures.append(f"RECALL_FLOOR_CLEAN_COMPOUNDER:{c_cc}<{min_cc}")
            b_ce = base_res["fcf_primary"]["clean_compounder_ent_bought"]
            c_ce = res["fcf_primary"]["clean_compounder_ent_bought"]
            if b_ce >= 3:
                min_ce = max(2, int(math.floor(0.50 * b_ce)))
                if c_ce < min_ce:
                    failures.append(f"RECALL_FLOOR_CLEAN_ENT:{c_ce}<{min_ce}")
            b_be = base_res["fcf_primary"]["bought_enterprises"]
            c_be = res["fcf_primary"]["bought_enterprises"]
            min_be = max(1, min(4, int(math.floor(0.75 * b_be)))) if b_be >= 1 else 0
            if c_be < min_be:
                failures.append(f"RECALL_FLOOR_ENTERPRISES:{c_be}<{min_be}")
            if not failures:
                score = compute_buffett_score_v2(res, branch_count=ast_res["branch_count"])
        else:
            b_tq = base_res["fcf_primary"]["true_qual_buy_cps"]
            c_tq = res["fcf_primary"]["true_qual_buy_cps"]
            b_mb = base_res["fcf_primary"]["matured_buys"]
            c_mb = res["fcf_primary"]["matured_buys"]
            if b_tq > 0:
                min_tq = max(1, int(math.floor(0.75 * b_tq)))
                min_mb = max(4, int(math.floor(0.60 * b_mb))) if b_mb >= 4 else b_mb
                if c_tq < min_tq:
                    failures.append(f"RECALL_FLOOR_TRUE_QUAL:{c_tq}<{min_tq}")
                if c_mb < min_mb:
                    failures.append(f"RECALL_FLOOR_BUYS:{c_mb}<{min_mb}")
            elif b_mb > 0:
                min_mb = max(1, int(math.floor(0.65 * b_mb)))
                if c_mb < min_mb:
                    failures.append(f"RECALL_FLOOR_BUYS:{c_mb}<{min_mb}")

            if not failures:
                score = compute_buffett_score(res, branch_count=ast_res["branch_count"])

    passed = len(failures) == 0
    out = {
        "ts": _now_iso(),
        "label": args.label or f"verify_train_g{reg['current_generation']}",
        "generation": int(reg["current_generation"]),
        "candidate": str(cand_path),
        "source_sha256": cand_sha,
        "ast": ast_res,
        "pytest": {"ok": pytest_ok, "summary": pytest_msg},
        "hard_guards_pass": passed,
        "failures": failures,
        "score": score,
        "train_eval": res,
        "frozen_train_eval_summary": _compact_metrics(base_res) if base_res else {},
    }
    ledger = TrialLedger(loop_dir / "trial_ledger.jsonl")
    ledger.append(
        label=out["label"],
        splits=("train",),
        unlock_holdout=False,
        params={"max_ast_branches": int(args.max_ast_branches), "candidate": str(cand_path)},
        summary={"score": score, "passed": passed, "failures": failures, "ast_branches": ast_res["branch_count"]},
        source_sha256=cand_sha,
    )
    out_json = Path(args.out_json) if args.out_json else (loop_dir / "experiments" / "latest_buffett_train_eval.json")
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"HARD_GUARDS: {'PASS' if passed else 'FAIL'} ({', '.join(failures) if failures else 'ok'})")
    print(f"AST_BRANCHES: {ast_res['branch_count']}/{ast_res['max_branches']}")
    print(f"BUFFETT_AUTORESEARCH_SCORE: {score:.4f}")
    return out, (0 if passed else 1)


# ---------------------------------------------------------------------------
# Subcommand 4: gate-buffett-verdict (single-unseal generational blind lock)
# ---------------------------------------------------------------------------

def cmd_gate_buffett_verdict(args: argparse.Namespace) -> dict[str, Any]:
    work_root = resolve_work_root(args.work_root or None) if getattr(args, "work_root", "") else Path.home() / "invest_data" / "rehearsal"
    loop_dir = Path(args.loop_dir).expanduser().resolve() if args.loop_dir else (work_root / "buffett_20r_loop")
    reg = el._load_registry(loop_dir)
    base_path = Path(args.baseline).resolve()
    cand_path = Path(args.candidate or DEFAULT_V2_PATH).resolve()
    base_sha = el._sha256_file(base_path)
    cand_sha = el._sha256_file(cand_path)

    primary_blinds = [s.strip() for s in str(args.blind_splits).split(",") if s.strip()]
    if not primary_blinds:
        raise ValueError("Specify non-empty --blind-splits")
    all_blinds = sorted({r["split"] for r in reg["stocks"] if str(r["split"]).startswith("blind_gen_")})
    for sp in primary_blinds:
        if sp not in all_blinds:
            raise ValueError(f"Blind split {sp!r} missing from registry")

    ledger = TrialLedger(loop_dir / "trial_ledger.jsonl")
    # Enforce single-unseal budget ratchet on every requested fresh blind split BEFORE evaluating!
    for sp in primary_blinds:
        ledger.enforce_holdout_budget(
            sp,
            max_unseals=int(args.max_unseals_per_gen),
            source_sha256=cand_sha,
            allow_override=bool(getattr(args, "allow_recheck_burned", False)),
        )

    ast_base = el.audit_candidate_ast(base_path, max_branches=int(args.max_ast_branches))
    ast_cand = el.audit_candidate_ast(cand_path, max_branches=int(args.max_ast_branches))
    pytest_ok, pytest_msg = (True, "skipped") if args.skip_pytest else el._run_pytest_gate([SKILL_DIR / "tests"])

    panel = pb.load_panel_npz(loop_dir / "panel_master.npz")
    base_mod = el._load_v2_module(base_path)
    cand_mod = el._load_v2_module(cand_path)

    tr_b = evaluate_buffett_panel(panel, base_mod, {"train"}, mode="combs_15x", include_samples=False)
    tr_c = evaluate_buffett_panel(panel, cand_mod, {"train"}, mode="combs_15x", include_samples=False)
    bl_b = evaluate_buffett_panel(panel, base_mod, set(primary_blinds), mode="combs_15x", include_samples=False)
    bl_c = evaluate_buffett_panel(panel, cand_mod, set(primary_blinds), mode="combs_15x", include_samples=False)
    ba_b = evaluate_buffett_panel(panel, base_mod, set(all_blinds), mode="combs_15x", include_samples=False)
    ba_c = evaluate_buffett_panel(panel, cand_mod, set(all_blinds), mode="combs_15x", include_samples=False)

    ruler = str(getattr(args, "ruler", "v1") or "v1")
    score_fn = compute_buffett_score_v2 if ruler == "v2" else compute_buffett_score
    s_b = score_fn(tr_b, branch_count=ast_base["branch_count"])
    s_c = score_fn(tr_c, branch_count=ast_cand["branch_count"])

    reasons: list[str] = []
    if not ast_cand["ok"]:
        reasons.append("AST护栏未过")
    if not pytest_ok:
        reasons.append("回归单测未过")
    if tr_c["distress_delist_buy_cps"] > 0:
        reasons.append("训练违约退市漏网")
    if s_c <= s_b:
        reasons.append("训练评分未提升")
    if bl_c["distress_delist_buy_cps"] > 0 or ba_c["distress_delist_buy_cps"] > ba_b["distress_delist_buy_cps"]:
        reasons.append("盲测违约退市漏网")
    if ba_c["fcf_primary"]["cheap_trap_cp_excl_rate"] < ba_b["fcf_primary"]["cheap_trap_cp_excl_rate"] - 0.003:
        reasons.append("盲测低估值陷阱排除率回退")
    if ba_c["fcf_primary"]["business_unqual_ent_excl_rate"] < ba_b["fcf_primary"]["business_unqual_ent_excl_rate"] - 0.01:
        reasons.append("盲测不合格企业整股排除率回退")
    if ba_c["fcf_primary"]["posterior_disaster_num"] > ba_b["fcf_primary"]["posterior_disaster_num"]:
        reasons.append("盲测三年灾难买点增加")
    if ruler == "v2":
        if ba_b["fcf_primary"]["clean_compounder_buy_cps"] > 0:
            min_bcc = max(1, int(math.floor(0.75 * ba_b["fcf_primary"]["clean_compounder_buy_cps"])))
            if ba_c["fcf_primary"]["clean_compounder_buy_cps"] < min_bcc:
                reasons.append("盲测稳健复利召回跌破75%底线")
    elif ba_b["fcf_primary"]["true_qual_buy_cps"] > 0:
        min_btq = max(1, int(math.floor(0.75 * ba_b["fcf_primary"]["true_qual_buy_cps"])))
        if ba_c["fcf_primary"]["true_qual_buy_cps"] < min_btq:
            reasons.append("盲测真达标召回跌破75%底线")

    decision = "KEEP" if not reasons else "DISCARD"
    label = args.label or f"gate_b_{'_'.join(primary_blinds)}_{cand_sha[:8]}"
    ledger.append(
        label=label,
        splits=tuple(sorted(set(primary_blinds))),
        unlock_holdout=True,
        params={"baseline": str(base_path), "candidate": str(cand_path), "primary_blinds": primary_blinds},
        summary={"decision": decision, "base_tr": s_b, "cand_tr": s_c, "reasons": reasons},
        source_sha256=cand_sha,
    )

    verdict = {
        "ts": _now_iso(),
        "label": label,
        "generation": int(reg["current_generation"]),
        "primary_blinds": primary_blinds,
        "decision": decision,
        "reasons": reasons,
        "base_sha256": base_sha,
        "cand_sha256": cand_sha,
        "base_train_score": s_b,
        "cand_train_score": s_c,
        "ast_base": ast_base["branch_count"],
        "ast_cand": ast_cand["branch_count"],
        "pytest": {"ok": pytest_ok, "summary": pytest_msg},
        "train_base": _compact_metrics(tr_b),
        "train_cand": _compact_metrics(tr_c),
        "blind_new_base": _compact_metrics(bl_b),
        "blind_new_cand": _compact_metrics(bl_c),
        "blind_all_base": _compact_metrics(ba_b),
        "blind_all_cand": _compact_metrics(ba_c),
    }
    vp = loop_dir / "experiments" / f"verdict_{label}.json"
    vp.parent.mkdir(parents=True, exist_ok=True)
    vp.write_text(json.dumps(verdict, ensure_ascii=False, indent=2), encoding="utf-8")

    if args.results_tsv:
        tp = Path(args.results_tsv)
        with tp.open("a", encoding="utf-8") as fh:
            fh.write(f"gate\t{verdict['ts']}\t{cand_sha[:7]}\t{s_c:.4f}\t{s_c - s_b:+.4f}\t{'pass' if decision == 'KEEP' else 'fail'}\t{ba_c['fcf_primary']['cheap_trap_cp_excl_rate']:.4f}\t{'keep' if decision == 'KEEP' else 'discard'}\t{label}: {','.join(reasons) or 'ok'}\n")
    if args.handoff_json:
        Path(args.handoff_json).write_text(json.dumps({
            "version": "2.1.0", "source": "buffett_20r_gate", "timestamp": verdict["ts"],
            "status": "COMPLETE", "decision": decision, "cand_sha256": cand_sha,
            "cand_train_score": s_c, "primary_blinds": primary_blinds,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
    return verdict


# ---------------------------------------------------------------------------
# Subcommand 5: render-final-report (STE-clean dual-track 20-round report)
# ---------------------------------------------------------------------------

def _fmt_pct(v: float) -> str:
    return f"{100.0 * v:.2f}%"


def cmd_render_final_report(args: argparse.Namespace) -> dict[str, Any]:
    work_root = resolve_work_root(args.work_root or None) if getattr(args, "work_root", "") else Path.home() / "invest_data" / "rehearsal"
    loop_dir = Path(args.loop_dir).expanduser().resolve() if args.loop_dir else (work_root / "buffett_20r_loop")
    reg = el._load_registry(loop_dir)
    panel = pb.load_panel_npz(loop_dir / "panel_master.npz")
    all_splits = set(reg["split_counts"].keys())
    all_blinds = sorted({s for s in all_splits if s.startswith("blind_gen_")})

    frozen_path = Path(args.frozen_baseline or (loop_dir / "frozen_v261_baseline.py")).resolve()
    final_path = Path(args.final_incumbent or DEFAULT_V2_PATH).resolve()
    frozen_mod = el._load_v2_module(frozen_path)
    final_mod = el._load_v2_module(final_path)

    ev_f_c15 = evaluate_buffett_panel(panel, frozen_mod, all_splits, mode="combs_15x", include_samples=False)
    ev_f_dcf = evaluate_buffett_panel(panel, frozen_mod, all_splits, mode="dcf", include_samples=False)
    ev_e_c15 = evaluate_buffett_panel(panel, final_mod, all_splits, mode="combs_15x", include_samples=False)
    ev_f_bl = evaluate_buffett_panel(panel, frozen_mod, set(all_blinds), mode="combs_15x", include_samples=False)
    ev_e_bl = evaluate_buffett_panel(panel, final_mod, set(all_blinds), mode="combs_15x", include_samples=False)

    frozen_rows = [json.loads(l) for l in (loop_dir / "experiments" / "frozen_rounds.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    evolving_rows = [json.loads(l) for l in (loop_dir / "experiments" / "evolving_rounds.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    verdict_files = sorted((loop_dir / "experiments").glob("verdict_*.json"))
    verdicts = [json.loads(p.read_text(encoding="utf-8")) for p in verdict_files]

    fc_fp, fc_gp = ev_f_c15["fcf_primary"], ev_f_c15["gaap_companion"]
    fd_fp, fd_gp = ev_f_dcf["fcf_primary"], ev_f_dcf["gaap_companion"]
    ec_fp, ec_gp = ev_e_c15["fcf_primary"], ev_e_c15["gaap_companion"]

    mkt_counts = dict(Counter(r["market"] for r in reg["stocks"]))
    cohort_counts = dict(Counter(r["cohort"] for r in reg["stocks"]))

    lines = [
        "---",
        "title: 巴菲特三条件反向排雷 20 轮跨市场自动化回测报告",
        f"date: {date.today().isoformat()}",
        "tags: [巴菲特三条件, 反向排雷, autoresearch, 跨市场回测]",
        "---",
        "",
        "# 巴菲特三条件反向排雷 20 轮跨市场自动化回测报告",
        "",
        "## 一、核心结论",
        "",
        f"本次实验完成 20 轮跨市场自动化抽样，共入池 {ev_f_c15['n_stocks']} 家非金融企业。",
        f"样本覆盖美股 {mkt_counts.get('us', 0)} 家、港股 {mkt_counts.get('hk', 0)} 家、A 股 {mkt_counts.get('cn', 0)} 家（含历史剔除与暴雷样本 {cohort_counts.get('historical_removed', 0)} 家）。",
        f"现行基线 `V2.6.1` 在每股自由现金流主口径下，整股排除不合格企业的概率为 {_fmt_pct(fc_fp['business_unqual_ent_excl_rate'])}（{fc_fp['business_unqual_ent_excl']}/{fc_fp['business_unqual_enterprises']}）。",
        f"现行基线拦截低估值价值陷阱时点的概率为 {_fmt_pct(fc_fp['cheap_trap_cp_excl_rate'])}（{fc_fp['cheap_trap_cp_excl']}/{fc_fp['cheap_trap_cps']}）。",
        f"系统放行并买入的满 5 年样本中，5 年后盈利高于当日的比例为 {_fmt_pct(fc_fp['posterior_5y_up_rate'])}（{fc_fp['posterior_5y_up_num']}/{fc_fp['matured_buys']}）。",
        f"放行买点中 5 年年复合增长率不低于 7% 的比例为 {_fmt_pct(fc_fp['posterior_5y_7pct_rate'])}（{fc_fp['posterior_5y_7pct_num']}/{fc_fp['matured_buys']}）。",
        f"自动迭代候选版整股排除不合格企业的概率为 {_fmt_pct(ec_fp['business_unqual_ent_excl_rate'])}，低估值陷阱时点排除率为 {_fmt_pct(ec_fp['cheap_trap_cp_excl_rate'])}。",
        "",
        "本文缩写：市盈率（PE，市值与净利润之比）、年复合增长率（CAGR，跨年均化增速）。",
        "其余缩写：自由现金流（FCF，经营现金流减资本开支）、企业价值（EV，市值减保守净现金）。",
        "公认会计准则（GAAP，报表净利润口径）、时间点防前视（PIT，仅使用当日已披露财报）。",
        "投入资本回报率（ROIC）、滚动十二个月（TTM）、抽象语法树（AST，源码结构检查）。",
        "自由现金流折现（DCF，未来现金流折现估值）。",
        "",
        "## 二、总池双口径排除率与达标率总表",
        "",
        "| 模型版本 | 口径 | 业务不合格整股排除 | 综合不合格整股排除 | 低估值陷阱企业排除 | 低估值陷阱时点排除 | 买点 5 年更高 | 买点 5 年 CAGR>=7% | 买点估值<=16.5× | 真达标企业召回 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        f"| 冻结 V2.6.1（15×） | FCF 主 | {_fmt_pct(fc_fp['business_unqual_ent_excl_rate'])} ({fc_fp['business_unqual_ent_excl']}/{fc_fp['business_unqual_enterprises']}) | {_fmt_pct(fc_fp['unqualified_ent_excl_rate'])} | {_fmt_pct(fc_fp['cheap_trap_ent_excl_rate'])} | {_fmt_pct(fc_fp['cheap_trap_cp_excl_rate'])} | {_fmt_pct(fc_fp['posterior_5y_up_rate'])} | {_fmt_pct(fc_fp['posterior_5y_7pct_rate'])} | {_fmt_pct(fc_fp['posterior_le_16_5x_rate'])} | {fc_fp['true_qualified_ent_bought']}/{fc_fp['true_qualified_enterprises']} |",
        f"| 冻结 V2.6.1（15×） | GAAP 对照 | {_fmt_pct(fc_gp['business_unqual_ent_excl_rate'])} ({fc_gp['business_unqual_ent_excl']}/{fc_gp['business_unqual_enterprises']}) | {_fmt_pct(fc_gp['unqualified_ent_excl_rate'])} | {_fmt_pct(fc_gp['cheap_trap_ent_excl_rate'])} | {_fmt_pct(fc_gp['cheap_trap_cp_excl_rate'])} | {_fmt_pct(fc_gp['posterior_5y_up_rate'])} | {_fmt_pct(fc_gp['posterior_5y_7pct_rate'])} | {_fmt_pct(fc_gp['posterior_le_16_5x_rate'])} | {fc_gp['true_qualified_ent_bought']}/{fc_gp['true_qualified_enterprises']} |",
        f"| 冻结 V2.6.1（DCF） | FCF 主 | {_fmt_pct(fd_fp['business_unqual_ent_excl_rate'])} ({fd_fp['business_unqual_ent_excl']}/{fd_fp['business_unqual_enterprises']}) | {_fmt_pct(fd_fp['unqualified_ent_excl_rate'])} | {_fmt_pct(fd_fp['cheap_trap_ent_excl_rate'])} | {_fmt_pct(fd_fp['cheap_trap_cp_excl_rate'])} | {_fmt_pct(fd_fp['posterior_5y_up_rate'])} | {_fmt_pct(fd_fp['posterior_5y_7pct_rate'])} | {_fmt_pct(fd_fp['posterior_le_16_5x_rate'])} | {fd_fp['true_qualified_ent_bought']}/{fd_fp['true_qualified_enterprises']} |",
        f"| 冻结 V2.6.1（DCF） | GAAP 对照 | {_fmt_pct(fd_gp['business_unqual_ent_excl_rate'])} ({fd_gp['business_unqual_ent_excl']}/{fd_gp['business_unqual_enterprises']}) | {_fmt_pct(fd_gp['unqualified_ent_excl_rate'])} | {_fmt_pct(fd_gp['cheap_trap_ent_excl_rate'])} | {_fmt_pct(fd_gp['cheap_trap_cp_excl_rate'])} | {_fmt_pct(fd_gp['posterior_5y_up_rate'])} | {_fmt_pct(fd_gp['posterior_5y_7pct_rate'])} | {_fmt_pct(fd_gp['posterior_le_16_5x_rate'])} | {fd_gp['true_qualified_ent_bought']}/{fd_gp['true_qualified_enterprises']} |",
        f"| 进化版终版（15×） | FCF 主 | {_fmt_pct(ec_fp['business_unqual_ent_excl_rate'])} ({ec_fp['business_unqual_ent_excl']}/{ec_fp['business_unqual_enterprises']}) | {_fmt_pct(ec_fp['unqualified_ent_excl_rate'])} | {_fmt_pct(ec_fp['cheap_trap_ent_excl_rate'])} | {_fmt_pct(ec_fp['cheap_trap_cp_excl_rate'])} | {_fmt_pct(ec_fp['posterior_5y_up_rate'])} | {_fmt_pct(ec_fp['posterior_5y_7pct_rate'])} | {_fmt_pct(ec_fp['posterior_le_16_5x_rate'])} | {ec_fp['true_qualified_ent_bought']}/{ec_fp['true_qualified_enterprises']} |",
        f"| 进化版终版（15×） | GAAP 对照 | {_fmt_pct(ec_gp['business_unqual_ent_excl_rate'])} ({ec_gp['business_unqual_ent_excl']}/{ec_gp['business_unqual_enterprises']}) | {_fmt_pct(ec_gp['unqualified_ent_excl_rate'])} | {_fmt_pct(ec_gp['cheap_trap_ent_excl_rate'])} | {_fmt_pct(ec_gp['cheap_trap_cp_excl_rate'])} | {_fmt_pct(ec_gp['posterior_5y_up_rate'])} | {_fmt_pct(ec_gp['posterior_5y_7pct_rate'])} | {_fmt_pct(ec_gp['posterior_le_16_5x_rate'])} | {ec_gp['true_qualified_ent_bought']}/{ec_gp['true_qualified_enterprises']} |",
        "",
        "## 三、全量盲测池对照（防过拟合核验）",
        "",
        "| 版本 | 盲测不合格整股排除 | 盲测低估值陷阱时点排除 | 盲测买点 5 年更高 | 盲测买点 5 年 CAGR>=7% | 盲测违约退市买期 | 盲测灾难买点 | 盲测真达标召回 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
        f"| 冻结 V2.6.1（15×） | {_fmt_pct(ev_f_bl['fcf_primary']['business_unqual_ent_excl_rate'])} | {_fmt_pct(ev_f_bl['fcf_primary']['cheap_trap_cp_excl_rate'])} | {_fmt_pct(ev_f_bl['fcf_primary']['posterior_5y_up_rate'])} | {_fmt_pct(ev_f_bl['fcf_primary']['posterior_5y_7pct_rate'])} | {ev_f_bl['distress_delist_buy_cps']} | {ev_f_bl['fcf_primary']['posterior_disaster_num']}/{ev_f_bl['fcf_primary']['posterior_disaster_den']} | {ev_f_bl['fcf_primary']['true_qualified_ent_bought']}/{ev_f_bl['fcf_primary']['true_qualified_enterprises']} |",
        f"| 进化版终版（15×） | {_fmt_pct(ev_e_bl['fcf_primary']['business_unqual_ent_excl_rate'])} | {_fmt_pct(ev_e_bl['fcf_primary']['cheap_trap_cp_excl_rate'])} | {_fmt_pct(ev_e_bl['fcf_primary']['posterior_5y_up_rate'])} | {_fmt_pct(ev_e_bl['fcf_primary']['posterior_5y_7pct_rate'])} | {ev_e_bl['distress_delist_buy_cps']} | {ev_e_bl['fcf_primary']['posterior_disaster_num']}/{ev_e_bl['fcf_primary']['posterior_disaster_den']} | {ev_e_bl['fcf_primary']['true_qualified_ent_bought']}/{ev_e_bl['fcf_primary']['true_qualified_enterprises']} |",
        "",
        "## 四、分市场拆解（冻结 V2.6.1 15× vs 进化版终版，FCF 主口径）",
        "",
        "| 市场 | 版本 | 入池家数 | 业务不合格排除 | 低估值陷阱时点排除 | 买点 5 年更高 | 买点 5 年 CAGR>=7% | 放行买期 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for m, m_lbl in (("us", "美股（标普 500）"), ("hk", "港股（恒生旗舰）"), ("cn", "A 股（沪深 300）")):
        fm = ev_f_c15["fcf_by_market"][m]
        em = ev_e_c15["fcf_by_market"][m]
        lines.append(f"| {m_lbl} | 冻结 V2.6.1 | {mkt_counts.get(m, 0)} | {_fmt_pct(fm['business_unqual_ent_excl_rate'])} | {_fmt_pct(fm['cheap_trap_cp_excl_rate'])} | {_fmt_pct(fm['posterior_5y_up_rate'])} | {_fmt_pct(fm['posterior_5y_7pct_rate'])} | {fm['matured_buys']} |")
        lines.append(f"| {m_lbl} | 进化版终版 | {mkt_counts.get(m, 0)} | {_fmt_pct(em['business_unqual_ent_excl_rate'])} | {_fmt_pct(em['cheap_trap_cp_excl_rate'])} | {_fmt_pct(em['posterior_5y_up_rate'])} | {_fmt_pct(em['posterior_5y_7pct_rate'])} | {em['matured_buys']} |")

    lines.extend([
        "",
        "## 五、第 1 至 20 轮逐轮收敛曲线（冻结 V2.6.1 15× 主口径）",
        "",
        "| 轮次 | 新增 | 累计家数 | 市场分布 | 累计不合格整股排除 | 累计陷阱时点排除 | 累计买点 5 年更高 | 累计买点 CAGR>=7% | 累计满 5 年买期 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    for r in frozen_rows:
        fc = r["combs_15x_cum"]["fcf"]
        mk_s = "/".join(f"{k}:{v}" for k, v in sorted(r["added_markets"].items()))
        lines.append(f"| {r['round']} | {r['added']} | {r['cum_stocks']} | {mk_s} | {_fmt_pct(fc['biz_unqual_ent_excl_rate'])} | {_fmt_pct(fc['cheap_trap_cp_excl_rate'])} | {_fmt_pct(fc['post_5y_up'])} | {_fmt_pct(fc['post_5y_7pct'])} | {fc['matured_buys']} |")

    lines.extend([
        "",
        "## 六、漏网反例归因（冻结 V2.6.1 15× 前 15 家）",
        "",
        "| 代码 | 市场 | 满 5 年期 | 5 年更高占比 | CAGR>=7%占比 | 误买期数 | 陷阱买期 | 主要红灯 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    for lk in ev_f_c15["leak_enterprises"][:15]:
        fl_s = "、".join(f"{k}({v})" for k, v in lk["top_flags"]) or "无"
        lines.append(f"| `{lk['symbol']}` | {lk['market']} | {lk['mat_cps']} | {_fmt_pct(lk['p_5y_up'])} | {_fmt_pct(lk['p_5y_7pct'])} | {lk['buy_cps']} | {lk['trap_buys']} | {fl_s} |")

    lines.extend([
        "",
        "## 七、代际盲测裁决台账",
        "",
        "| 裁决标签 | 盲测代 | 结论 | 基线训练分 | 候选训练分 | AST 分支 | 未过原因 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ])
    if verdicts:
        for v in verdicts:
            lines.append(f"| `{v['label']}` | {','.join(v['primary_blinds'])} | {v['decision']} | {v['base_train_score']:.4f} | {v['cand_train_score']:.4f} | {v['ast_cand']} | {'；'.join(v['reasons']) or '无'} |")
    else:
        lines.append("| 无晋级候选提交盲测 | — | 保留冻结基线 | — | — | — | 内环未产更优通用规则 |")

    lines.extend([
        "",
        "## 八、校验与文件索引",
        "",
        "| 项目 | 值 |",
        "| --- | --- |",
        f"| 冻结基线校验值 | `{el._sha256_file(frozen_path)[:16]}` |",
        f"| 终版规则校验值 | `{el._sha256_file(final_path)[:16]}` |",
        f"| 总池数据指纹 | `{reg.get('panel_sha256', '')[:16]}` |",
        f"| 进化轨道记录行数 | `{len(evolving_rows)}` |",
        f"| 报告生成时间 | `{_now_iso()}` |",
        "",
    ])
    md = "\n".join(lines)
    md_p = loop_dir / "experiments" / "report_buffett_20r_autoresearch.md"
    md_p.write_text(md, encoding="utf-8")

    ste_res: dict[str, Any] = {}
    if str(SHARED_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SHARED_SCRIPTS))
    try:
        import report_lint
        ste_res = report_lint.scan_ste_violations(md)
    except Exception as exc:
        ste_res = {"error": str(exc)}

    summary_json = {
        "generated_at": _now_iso(),
        "frozen_v261_combs15x": _compact_metrics(ev_f_c15),
        "frozen_v261_dcf": _compact_metrics(ev_f_dcf),
        "evolving_final_combs15x": _compact_metrics(ev_e_c15),
        "blind_frozen": _compact_metrics(ev_f_bl),
        "blind_evolving": _compact_metrics(ev_e_bl),
        "by_market_frozen": {m: ev_f_c15["fcf_by_market"][m] for m in ("us", "hk", "cn")},
        "by_market_evolving": {m: ev_e_c15["fcf_by_market"][m] for m in ("us", "hk", "cn")},
        "ste_lint": ste_res,
        "report_path": str(md_p),
    }
    js_p = loop_dir / "experiments" / "report_buffett_20r_autoresearch.json"
    js_p.write_text(json.dumps(summary_json, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"report_path": str(md_p), "json_path": str(js_p), "ste_lint": ste_res, "n_stocks": ev_f_c15["n_stocks"]}


# ---------------------------------------------------------------------------
# Subcommand 6: archive-library / eval-reusable-library / probe-random-batch
# ---------------------------------------------------------------------------

def _resolve_split_names(splits_arg: str, reg: dict[str, Any]) -> set[str]:
    all_s = {str(s["split"]) for s in reg.get("stocks") or []}
    tok = str(splits_arg or "").strip()
    if tok == "train":
        return {"train"} & all_s
    if tok == "blind_all":
        return {s for s in all_s if s.startswith("blind_gen_")}
    if tok == "probe_all":
        return {s for s in all_s if s.startswith("probe_oos_")}
    if tok == "oos_all":
        return {s for s in all_s if s.startswith("blind_gen_") or s.startswith("probe_oos_")}
    if tok in ("all", ""):
        return all_s
    return {x.strip() for x in tok.split(",") if x.strip()} & all_s


def cmd_archive_library(args: argparse.Namespace) -> dict[str, Any]:
    work_root = resolve_work_root(args.work_root or None) if getattr(args, "work_root", "") else Path.home() / "invest_data" / "rehearsal"
    loop_dir = Path(args.loop_dir).expanduser().resolve() if args.loop_dir else (work_root / "buffett_20r_loop")
    reg = el._load_registry(loop_dir)

    champ_src = Path(args.champion or DEFAULT_V2_PATH).resolve()
    frozen_src = Path(args.frozen_baseline or (loop_dir / "frozen_v261_baseline.py")).resolve()
    champ_filename = str(getattr(args, "champion_filename", "") or "champion_ratchet_v2_combs15x.py")
    champ_dst = loop_dir / champ_filename
    if champ_src != champ_dst:
        shutil.copy2(champ_src, champ_dst)

    snap_dir = loop_dir / "code_snapshot"
    snap_dir.mkdir(parents=True, exist_ok=True)
    for src_p, dst_name in (
        (Path(__file__).resolve(), "buffett_20r_loop.py"),
        (SKILL_DIR / "tests" / "test_buffett_20r_loop.py", "test_buffett_20r_loop.py"),
        (champ_dst, champ_filename),
        (frozen_src, "frozen_v261_baseline.py"),
    ):
        if src_p.is_file():
            shutil.copy2(src_p, snap_dir / dst_name)
    for extra_champ in sorted(loop_dir.glob("champion_*.py")):
        shutil.copy2(extra_champ, snap_dir / extra_champ.name)
    for extra_cand in sorted(loop_dir.glob("candidate_*.py")):
        shutil.copy2(extra_cand, snap_dir / extra_cand.name)

    bars_cnt = len(list((loop_dir / "bars_store").glob("*.json")))
    cps_cnt = len(list((loop_dir / "checkpoints_store").glob("*.json")))
    panel_p = loop_dir / "panel_master.npz"
    panel_sha = el._sha256_file(panel_p) if panel_p.is_file() else str(reg.get("panel_sha256") or "")
    prev_champ = loop_dir / "champion_ratchet_v2_combs15x.py"
    step1_champ = loop_dir / "champion_step1_v27_combs15x.py"
    manifest = {
        "version": "1.1",
        "archived_at": _now_iso(),
        "loop_dir": str(loop_dir),
        "current_generation": int(reg.get("current_generation") or 0),
        "total_stocks": len(reg["stocks"]),
        "cached_bars_files": bars_cnt,
        "cached_checkpoints_files": cps_cnt,
        "split_counts": dict(Counter(r["split"] for r in reg["stocks"])),
        "by_market": dict(Counter(r["market"] for r in reg["stocks"])),
        "by_cohort": dict(Counter(r.get("cohort", "current") for r in reg["stocks"])),
        "panel_sha256": reg.get("panel_sha256", ""),
        "panel_file_sha256": panel_sha,
        "champion_sha256": el._sha256_file(prev_champ) if prev_champ.is_file() else el._sha256_file(champ_dst),
        "step1_champion_sha256": el._sha256_file(step1_champ) if step1_champ.is_file() else "",
        "frozen_baseline_sha256": el._sha256_file(frozen_src) if frozen_src.is_file() else "",
        "code_snapshot_dir": str(snap_dir),
    }
    (loop_dir / "library_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    readme_lines = [
        "# 巴菲特三条件反向排雷可复用训练库说明",
        "",
        f"- 归档时间：`{manifest['archived_at']}`",
        f"- 入池总股数：`{manifest['total_stocks']}`（缓存日线 `{bars_cnt}` 份、时间点快照 `{cps_cnt}` 份）",
        f"- 切分分布：`{json.dumps(manifest['split_counts'], ensure_ascii=False)}`",
        f"- 市场分布：`{json.dumps(manifest['by_market'], ensure_ascii=False)}`",
        f"- 棘轮最优解：`champion_ratchet_v2_combs15x.py`（SHA-256：`{manifest['champion_sha256'][:16]}`）",
        f"- 冻结基线：`frozen_v261_baseline.py`（SHA-256：`{manifest['frozen_baseline_sha256'][:16]}`）",
        "",
        "## 一、离线秒级重用评估（零联网、不动盲测预算锁）",
        "",
        "```bash",
        f"UV_PY='{sys.executable}'",
        f"$UV_PY {snap_dir / 'buffett_20r_loop.py'} eval-reusable-library \\",
        f"  --loop-dir {loop_dir} \\",
        f"  --candidate {champ_dst} \\",
        "  --splits oos_all --mode combs_15x",
        "```",
        "",
        "## 二、随机再抽一批全新样本做防局部最优测试",
        "",
        "```bash",
        f"$UV_PY {snap_dir / 'buffett_20r_loop.py'} probe-random-batch \\",
        f"  --loop-dir {loop_dir} --num-batches 3 --batch-size 15 --seed 20261227 \\",
        f"  --champion {champ_dst} --frozen-baseline {loop_dir / 'frozen_v261_baseline.py'}",
        "```",
        "",
        "## 三、从第 21 轮继续扩容",
        "",
        "```bash",
        f"$UV_PY {snap_dir / 'buffett_20r_loop.py'} ingest-rounds \\",
        f"  --loop-dir {loop_dir} --start-round 21 --end-round 24 --batch-size 15 \\",
        f"  --frozen-baseline {loop_dir / 'frozen_v261_baseline.py'} --active-candidate {champ_dst}",
        "```",
        "",
    ]
    (loop_dir / "README_REUSE.md").write_text("\n".join(readme_lines), encoding="utf-8")
    return manifest


def cmd_render_step1_report(args: argparse.Namespace) -> dict[str, Any]:
    """Render offline Step-1 precision evolution report (frozen vs V2.6.2 vs Step-1 candidate)."""
    work_root = resolve_work_root(args.work_root or None) if getattr(args, "work_root", "") else Path.home() / "invest_data" / "rehearsal"
    loop_dir = Path(args.loop_dir).expanduser().resolve() if args.loop_dir else (work_root / "buffett_20r_loop")
    reg = el._load_registry(loop_dir)
    panel = pb.load_panel_npz(loop_dir / "panel_master.npz")

    frozen_path = Path(args.frozen_baseline or (loop_dir / "frozen_v261_baseline.py")).resolve()
    inc_path = Path(args.incumbent_champion or (loop_dir / "champion_ratchet_v2_combs15x.py")).resolve()
    cand_path = Path(args.step1_candidate or (loop_dir / "candidate_step1_v27_discarded.py")).resolve()

    models = [
        ("frozen_v261", "冻结 V2.6.1（15×）", frozen_path),
        ("incumbent_v262", "现行冠军 V2.6.2（15×）", inc_path),
        ("step1_cand_v27", "第一步候选 V2.7+（15×）", cand_path),
    ]
    loaded_mods = {key: el._load_v2_module(path) for key, _lbl, path in models}

    all_splits = {str(s["split"]) for s in reg["stocks"]}
    fresh_blinds = {f"blind_gen_{i}" for i in range(13, 21)} & all_splits
    pools_spec: list[tuple[str, str, set[str]]] = [
        ("train", "训练池", _resolve_split_names("train", reg)),
        ("blind_new", "新开封盲测池", fresh_blinds if fresh_blinds else _resolve_split_names("blind_all", reg)),
        ("blind_all", "全量盲测池", _resolve_split_names("blind_all", reg)),
        ("probe_all", "随机探针池", _resolve_split_names("probe_all", reg)),
        ("oos_all", "合并样本外池", _resolve_split_names("oos_all", reg)),
        ("all", "全库总池", _resolve_split_names("all", reg)),
    ]

    sym_meta = {
        str(s["symbol"]): {
            "company": str(s.get("company") or s["symbol"]),
            "market": str(s.get("market") or ""),
            "split": str(s.get("split") or ""),
        }
        for s in reg["stocks"]
    }

    pools_out: dict[str, dict[str, Any]] = {}
    pool_labels: dict[str, str] = {}
    for p_key, p_lbl, sp_set in pools_spec:
        if not sp_set:
            continue
        pool_labels[p_key] = p_lbl
        pools_out[p_key] = {}
        for m_key, _m_lbl, _m_path in models:
            ev = evaluate_buffett_panel(panel, loaded_mods[m_key], sp_set, mode="combs_15x", include_samples=False)
            pools_out[p_key][m_key] = _compact_metrics(ev)

    def _extract_bought_list(m_key: str, sp_set: set[str]) -> list[dict[str, Any]]:
        if not sp_set:
            return []
        ev = evaluate_buffett_panel(panel, loaded_mods[m_key], sp_set, mode="combs_15x", include_samples=True)
        by_s: dict[str, list[dict[str, Any]]] = {}
        for row in ev["checkpoint_samples"]:
            by_s.setdefault(str(row["symbol"]), []).append(row)
        out_rows: list[dict[str, Any]] = []
        for sym, rows in sorted(by_s.items()):
            buys = [x for x in rows if x["buy_ok"]]
            if not buys:
                continue
            p_up = sum(1 for x in rows if x["fcf_up_ok"]) / len(rows)
            p_7p = sum(1 for x in rows if x["fcf_7pct_ok"]) / len(rows)
            clean = len(rows) >= 4 and p_up >= 0.80 and p_7p >= 0.50
            meta = sym_meta.get(sym, {"company": sym, "market": "", "split": ""})
            out_rows.append({
                "symbol": sym,
                "company": meta["company"],
                "market": meta["market"],
                "split": meta["split"],
                "matured_buys": len(buys),
                "fcf_5y_up_buys": sum(1 for x in buys if x["fcf_up_ok"]),
                "fcf_5y_7pct_buys": sum(1 for x in buys if x["fcf_7pct_ok"]),
                "stock_p_up": round(p_up, 4),
                "stock_p_7pct": round(p_7p, 4),
                "clean_compounder": clean,
                "first_filed": str(buys[0].get("filed") or ""),
            })
        return out_rows

    survivors: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for p_key, _p_lbl, sp_set in pools_spec:
        if p_key in ("train", "oos_all") and sp_set:
            survivors[p_key] = {
                "incumbent_v262": _extract_bought_list("incumbent_v262", sp_set),
                "step1_cand_v27": _extract_bought_list("step1_cand_v27", sp_set),
            }

    verdict_data: dict[str, Any] = {}
    v_path = Path(args.verdict_json) if getattr(args, "verdict_json", "") else (loop_dir / "experiments" / "verdict_step1_v27_precision_g13_20.json")
    if v_path.is_file():
        verdict_data = json.loads(v_path.read_text(encoding="utf-8"))

    # Active-voice, STE-clean, W1-compliant Chinese Markdown report
    tr_b = pools_out["train"]["incumbent_v262"]["fcf"]
    tr_c = pools_out["train"]["step1_cand_v27"]["fcf"]
    oos_b = pools_out.get("oos_all", {}).get("incumbent_v262", {}).get("fcf", tr_b)
    oos_c = pools_out.get("oos_all", {}).get("step1_cand_v27", {}).get("fcf", tr_c)
    oos_n = pools_out.get("oos_all", {}).get("incumbent_v262", {}).get("n_stocks", 0)
    bl_n = pools_out.get("blind_all", {}).get("incumbent_v262", {}).get("n_stocks", 0)
    v_dec = str(verdict_data.get("decision") or "DISCARD")
    v_reason = "；".join(verdict_data.get("reasons") or []) or "无"

    md_lines = [
        "---",
        "title: 第一步纯财务精筛进化实测报告（盲测裁决与样本外复盘）",
        f"date: {date.today().isoformat()}",
        "tags: [巴菲特三条件, 第一步实验, 盲测裁决, autoresearch]",
        "---",
        "",
        "# 第一步纯财务精筛进化实测报告（盲测裁决与样本外复盘）",
        "",
        "## 一、核心结论",
        "",
        f"本轮复用全库 {len(reg['stocks'])} 家企业并完成离线实验，盲测铁闸给出裁决：{v_dec}（原因：{v_reason}）。",
        "现行量化系统继续保留已通过盲测的棘轮冠军 V2.6.2，未晋级候选文件单独留存。",
        f"在训练池 {tr_c['matured_buys']} 个买期中，候选版将 5 年现金流更高比例从 {_fmt_pct(tr_b['post_5y_up'])} 提至 {_fmt_pct(tr_c['post_5y_up'])}。",
        f"在训练池中，候选版将公司等权 5 年更高比例从 {_fmt_pct(tr_b['company_equal_post_5y_up'])} 提至 {_fmt_pct(tr_c['company_equal_post_5y_up'])}。",
        f"在合并样本外池 {oos_n} 家企业中，候选版将低估值陷阱排除率从 {_fmt_pct(oos_b['cheap_trap_cp_excl_rate'])} 提至 {_fmt_pct(oos_c['cheap_trap_cp_excl_rate'])}。",
        f"但在合并样本外池中，候选版的现金流 5 年更高公司等权比例为 {_fmt_pct(oos_c['company_equal_post_5y_up'])}，5 年达标增速比例为 {_fmt_pct(oos_c['company_equal_post_5y_7pct'])}。",
        "这一对照结果证明纯财务指标在排雷环节接近上限，但难以单独预测未来 5 年的商业模式演变。",
        "",
        "本文缩写：自由现金流（FCF，经营现金流减资本开支）、企业价值（EV，市值减保守净现金）。",
        "其余缩写：年复合增长率（CAGR，跨年均化增速）、市盈率（PE，市值与净利润之比）。",
        "公认会计准则（GAAP，报表净利润口径）、股权激励费用（SBC，股份支付成本）。",
        "样本外独立池（OOS，未参与训练调参的股票集合）、投入资本回报率（ROIC）、滚动十二个月（TTM）。",
        "",
        "## 二、多样本池横向对比（FCF 主口径）",
        "",
        "| 样本池 | 版本 | 股数 | 买期 | 公司数 | 公司等权 5 年更高 | 独立批次 5 年更高 | 原始 5 年更高 | 公司等权 CAGR>=7% | 原始 CAGR>=7% | 陷阱时点排除 | 整股排除 | 稳健复利买点 | 违约退市买期 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for p_key, p_lbl, _sp in pools_spec:
        if p_key not in pools_out:
            continue
        for m_key, m_lbl, _mp in models:
            pk = pools_out[p_key][m_key]
            f = pk["fcf"]
            md_lines.append(
                f"| {p_lbl} | {m_lbl} | {pk['n_stocks']} | {f['matured_buys']} | {f['bought_enterprises']} "
                f"| {_fmt_pct(f['company_equal_post_5y_up'])} | {_fmt_pct(f['episode_post_5y_up'])} | {_fmt_pct(f['post_5y_up'])} "
                f"| {_fmt_pct(f['company_equal_post_5y_7pct'])} | {_fmt_pct(f['post_5y_7pct'])} "
                f"| {_fmt_pct(f['cheap_trap_cp_excl_rate'])} | {_fmt_pct(f['biz_unqual_ent_excl_rate'])} "
                f"| {f['clean_compounder_buy_cps']} | {pk['distress_delist_buy_cps']} |"
            )

    md_lines.extend([
        "",
        "## 三、样本外放行企业清单（现行冠军 V2.6.2 与候选 V2.7+）",
        "",
        f"全量盲测池含 {bl_n} 家企业，合并样本外池含 {oos_n} 家企业。",
        "以下表格列出合并样本外池中两版模型放行的全部企业。",
        "",
        "| 版本 | 代码 | 名称 | 市场 | 分片 | 买期 | 5 年更高买期 | CAGR>=7%买期 | 稳健复利标记 | 首次披露日 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ])
    for m_key, m_lbl in (("incumbent_v262", "现行 V2.6.2"), ("step1_cand_v27", "候选 V2.7+")):
        for item in survivors.get("oos_all", {}).get(m_key, []):
            flag_s = "是" if item["clean_compounder"] else "否"
            md_lines.append(
                f"| {m_lbl} | `{item['symbol']}` | {item['company']} | {item['market']} | {item['split']} "
                f"| {item['matured_buys']} | {item['fcf_5y_up_buys']}/{item['matured_buys']} "
                f"| {item['fcf_5y_7pct_buys']}/{item['matured_buys']} | {flag_s} | {item['first_filed']} |"
            )

    md_lines.extend([
        "",
        "## 四、后续步骤建议",
        "",
        "纯财务第一关已拦截九成以上企业及约 96%～97% 的低估值陷阱。",
        "后续第二步仅需对第一关放行的少数幸存企业调取买入当年年报，审查商业模式与护城河定性风险。",
        "",
        "## 五、校验与文件索引",
        "",
        "| 项目 | 值 |",
        "| --- | --- |",
        f"| 冻结基线校验值 | `{el._sha256_file(frozen_path)[:16]}` |",
        f"| 现行冠军校验值 | `{el._sha256_file(inc_path)[:16]}` |",
        f"| 候选留存校验值 | `{el._sha256_file(cand_path)[:16]}` |",
        f"| 总池数据指纹 | `{reg.get('panel_sha256', '')[:16]}` |",
        f"| 报告生成时间 | `{_now_iso()}` |",
        "",
    ])
    md_txt = "\n".join(md_lines)
    md_p = loop_dir / "experiments" / "report_step1_precision_evolution.md"
    md_p.parent.mkdir(parents=True, exist_ok=True)
    md_p.write_text(md_txt, encoding="utf-8")

    ste_res: dict[str, Any] = {}
    w1_res: list[Any] = []
    if str(SHARED_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SHARED_SCRIPTS))
    try:
        import report_lint
        raw_ste = report_lint.scan_ste_violations(md_txt)
        ste_res = dict(raw_ste) if isinstance(raw_ste, dict) else {"raw": raw_ste}
        if "violation_count" not in ste_res:
            if "violations" in ste_res and isinstance(ste_res["violations"], list):
                ste_res["violation_count"] = len(ste_res["violations"])
            elif "ok" in ste_res and ste_res["ok"]:
                ste_res["violation_count"] = 0
            else:
                ste_res["violation_count"] = (
                    len(ste_res.get("passive_hits") or ste_res.get("passive") or [])
                    + len(ste_res.get("long_sents") or [])
                    + len(ste_res.get("ge3_commas") or [])
                )
        w1_hits = report_lint.scan_unexplained_abbreviations(md_txt) if hasattr(report_lint, "scan_unexplained_abbreviations") else []
        w1_res = list(w1_hits)
    except Exception as exc:
        ste_res = {"error": str(exc), "violation_count": -1}

    payload: dict[str, Any] = {
        "generated_at": _now_iso(),
        "total_library_stocks": len(reg["stocks"]),
        "verdict": {
            "decision": v_dec,
            "reasons": verdict_data.get("reasons") or [],
            "base_train_score": verdict_data.get("base_train_score"),
            "cand_train_score": verdict_data.get("cand_train_score"),
        },
        "pool_labels": pool_labels,
        "pools": pools_out,
        "survivors": survivors,
        "ste_lint": ste_res,
        "w1_lint": w1_res,
        "report_path": str(md_p),
    }
    js_p = loop_dir / "experiments" / "report_step1_precision_evolution.json"
    js_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    payload["json_path"] = str(js_p)
    return payload


def cmd_eval_reusable_library(args: argparse.Namespace) -> dict[str, Any]:
    work_root = resolve_work_root(args.work_root or None) if getattr(args, "work_root", "") else Path.home() / "invest_data" / "rehearsal"
    loop_dir = Path(args.loop_dir).expanduser().resolve() if args.loop_dir else (work_root / "buffett_20r_loop")
    reg = el._load_registry(loop_dir)
    cand_path = Path(args.candidate or (loop_dir / "champion_ratchet_v2_combs15x.py")).resolve()
    allow_splits = _resolve_split_names(args.splits, reg)
    if not allow_splits:
        raise ValueError(f"No matching splits for {args.splits!r}")
    panel = pb.load_panel_npz(loop_dir / "panel_master.npz")
    cand_mod = el._load_v2_module(cand_path)
    ev = evaluate_buffett_panel(panel, cand_mod, allow_splits, mode=args.mode, include_samples=False)
    rec = {
        "ts": _now_iso(),
        "label": args.label or f"reuse_{args.splits}_{args.mode}",
        "candidate": str(cand_path),
        "source_sha256": el._sha256_file(cand_path)[:16],
        "splits_arg": args.splits,
        "evaluated_splits": ev["evaluated_splits"],
        "mode": args.mode,
        "n_stocks": ev["n_stocks"],
        "metrics": _compact_metrics(ev),
    }
    _append_jsonl(loop_dir / "experiments" / "reuse_evals.jsonl", rec)
    return rec


def _load_perturbed_module(
    champion_path: Path,
    *,
    tag: str,
    windfall_mult: float,
    stall_rev: float,
    stall_mult: float,
) -> Any:
    import types

    src = champion_path.read_text(encoding="utf-8")
    p_wf = "* 1.10"
    p_sr = "< 0.025)"
    p_sm = "buy_mult = 10.0 if stall_decay"
    if src.count(p_wf) != 1 or src.count(p_sr) != 1 or src.count(p_sm) != 1:
        raise ValueError(f"Perturbation anchors not unique in {champion_path}")
    patched = (
        src.replace(p_wf, f"* {windfall_mult:.2f}", 1)
        .replace(p_sr, f"< {stall_rev:.3f})", 1)
        .replace(p_sm, f"buy_mult = {stall_mult:.1f} if stall_decay", 1)
    )
    mod = types.ModuleType(f"v2_pert_{tag}_{int(time.time() * 1e6)}")
    mod.__file__ = str(champion_path)
    exec(compile(patched, str(champion_path), "exec"), mod.__dict__)
    return mod


def _evaluate_per_stock_vector(panel: Any, v2_mod: Any, allow_splits: set[str], *, mode: str = "combs_15x") -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for s in range(panel.n_stocks):
        if str(panel.splits[s]) not in allow_splits:
            continue
        sym = str(panel.symbols[s])
        ev = evaluate_buffett_panel(panel, v2_mod, allow_splits, mode=mode, allow_symbols={sym}, include_samples=False)
        fp = ev["fcf_primary"]
        rows.append({
            "symbol": sym,
            "biz_ents": int(fp["business_unqual_enterprises"]),
            "biz_excl": int(fp["business_unqual_ent_excl"]),
            "trap_cps": int(fp["cheap_trap_cps"]),
            "trap_excl": int(fp["cheap_trap_cp_excl"]),
            "buys": int(fp["matured_buys"]),
            "cagr7_num": int(fp["posterior_5y_7pct_num"]),
        })
    return rows


def _bootstrap_compare(
    champ_rows: list[dict[str, Any]],
    frozen_rows: list[dict[str, Any]],
    *,
    iters: int = 200,
    batch_size: int = 20,
    seed: int = 20261227,
) -> dict[str, Any]:
    n = len(champ_rows)
    if n == 0:
        return {}
    k = max(1, min(batch_size, n))
    rng = random.Random(seed + 777)

    c_ent: list[float] = []
    c_trap: list[float] = []
    c_7p: list[float] = []
    win_tie_ent = 0
    win_tie_trap = 0
    for _ in range(iters):
        idxs = [rng.randrange(n) for _ in range(k)]
        cb_e = sum(champ_rows[i]["biz_excl"] for i in idxs)
        cb_d = sum(champ_rows[i]["biz_ents"] for i in idxs)
        fb_e = sum(frozen_rows[i]["biz_excl"] for i in idxs)
        fb_d = sum(frozen_rows[i]["biz_ents"] for i in idxs)
        ct_e = sum(champ_rows[i]["trap_excl"] for i in idxs)
        ct_d = sum(champ_rows[i]["trap_cps"] for i in idxs)
        ft_e = sum(frozen_rows[i]["trap_excl"] for i in idxs)
        ft_d = sum(frozen_rows[i]["trap_cps"] for i in idxs)
        c7_n = sum(champ_rows[i]["cagr7_num"] for i in idxs)
        c7_d = sum(champ_rows[i]["buys"] for i in idxs)

        re_c = (cb_e / cb_d) if cb_d > 0 else 1.0
        re_f = (fb_e / fb_d) if fb_d > 0 else 1.0
        rt_c = (ct_e / ct_d) if ct_d > 0 else 1.0
        rt_f = (ft_e / ft_d) if ft_d > 0 else 1.0
        c_ent.append(re_c)
        c_trap.append(rt_c)
        if c7_d > 0:
            c_7p.append(c7_n / c7_d)
        if re_c >= re_f - 1e-12:
            win_tie_ent += 1
        if rt_c >= rt_f - 1e-12:
            win_tie_trap += 1

    def _quantiles(vals: list[float], wt: int | None = None) -> dict[str, Any]:
        if not vals:
            return {"p10": 0.0, "median": 0.0, "p90": 0.0, "win_or_tie_rate": 0.0}
        arr = np.sort(np.array(vals, dtype=float))
        out = {
            "p10": round(float(np.percentile(arr, 10)), 6),
            "median": round(float(np.percentile(arr, 50)), 6),
            "p90": round(float(np.percentile(arr, 90)), 6),
        }
        if wt is not None:
            out["win_or_tie_rate"] = round(wt / max(1, iters), 6)
        return out

    return {
        "iters": iters,
        "batch_size": k,
        "pool_size": n,
        "biz_unqual_ent_excl": _quantiles(c_ent, win_tie_ent),
        "cheap_trap_cp_excl": _quantiles(c_trap, win_tie_trap),
        "post_5y_7pct": _quantiles(c_7p),
    }


def _init_shared_fetch_ctx(work_root: Path, loop_dir: Path, end_date: str) -> tuple[dict[str, Any], int, int]:
    import pit_cn_hk_data
    import val_backtest
    from core.config import load_config
    from providers.sec_xbrl import SecXbrlProvider
    from providers.sina_us_kline import SinaUsKline
    from providers.tencent_kline import TencentKline
    from providers.westock import WestockProvider

    end_dt = date.fromisoformat(end_date)
    p1_ts = int(datetime(2012, 1, 1, tzinfo=timezone.utc).timestamp())
    p2_ts = val_backtest.yahoo_events_p2_ts(end_dt)
    b1_shared = work_root / "val_backtest"
    cal_shared = work_root / "val_calibration"

    us10y_pts, us3m_pts = val_backtest._load_us_rates_map(list(range(2012, end_dt.year + 1)), b1_shared / "treasury_csv", cal_shared / "treasury_csv")
    sp_raw = el._fetch_yahoo_json("^SP500TR", b1_shared / "yahoo_cache" / "SP500TR.json", p1_ts, p2_ts)
    sp_rows, _ = val_backtest._parse_yahoo_series(sp_raw)
    cn10y_pts, cn3m_pts = pit_cn_hk_data.load_cn_rates_series(list(range(2012, end_dt.year + 1)), b1_shared / "chinabond_cache")
    h00300_rows = pit_cn_hk_data.load_h00300_series(b1_shared / "csindex_cache" / "H00300.json", start="20120101", end=end_date.replace("-", ""))
    fx_pts = pit_cn_hk_data.load_hkdcny_fx_series(b1_shared / "fx_cache" / "HKDCNY.json")

    sec_tk_map: dict[str, tuple[str, str]] = {}
    tk_file = loop_dir / "universe_cache" / "sec_company_tickers.json"
    if tk_file.is_file():
        for v in json.loads(tk_file.read_text(encoding="utf-8")).values():
            sec_tk_map[str(v["ticker"]).upper().replace("-", ".")] = (str(v["cik_str"]).zfill(10), str(v["title"]))

    cfg = load_config()
    return {
        "cfg": cfg,
        "sec": SecXbrlProvider(cfg),
        "sina": SinaUsKline(),
        "ws": WestockProvider(config=cfg),
        "tk": TencentKline(config=cfg),
        "us10y_pts": us10y_pts, "us3m_pts": us3m_pts, "sp_rows": sp_rows,
        "cn10y_pts": cn10y_pts, "cn3m_pts": cn3m_pts, "h00300_rows": h00300_rows, "fx_pts": fx_pts,
        "sec_tk_map": sec_tk_map,
    }, p1_ts, p2_ts


def _has_local_cache(sym: str, loop_dir: Path, work_root: Path) -> bool:
    for root in (loop_dir, work_root / "exclusion_loop"):
        bp = root / "bars_store" / f"{sym}.json"
        cp = root / "checkpoints_store" / f"{sym}.json"
        if bp.is_file() and cp.is_file() and bp.stat().st_size > 200 and cp.stat().st_size > 200:
            return True
    return False


def cmd_probe_random_batch(args: argparse.Namespace) -> dict[str, Any]:
    work_root = resolve_work_root(args.work_root or None) if getattr(args, "work_root", "") else Path.home() / "invest_data" / "rehearsal"
    loop_dir = Path(args.loop_dir).expanduser().resolve() if args.loop_dir else (work_root / "buffett_20r_loop")
    reg = el._load_registry(loop_dir)
    uni = json.loads((loop_dir / "universe_master.json").read_text(encoding="utf-8"))
    all_cands: list[dict[str, Any]] = list(uni["candidates"])
    failed_p = loop_dir / "failed_symbols.json"
    failed_syms: set[str] = set(json.loads(failed_p.read_text(encoding="utf-8"))) if failed_p.is_file() else set()

    for d in ("bars_store", "checkpoints_store", "experiments", "raw_cache/xbrl_cache", "raw_cache/sina_kline_cache", "raw_cache/westock_cache", "raw_cache/tk_none_cache", "raw_cache/tk_qfq_cache", "raw_cache/yahoo_cache"):
        (loop_dir / d).mkdir(parents=True, exist_ok=True)

    num_batches = int(args.num_batches)
    batch_size = int(args.batch_size)
    seed = int(args.seed)
    end_date = str(args.end_date)
    shared_ctx: Optional[dict[str, Any]] = None
    p1_ts = p2_ts = 0
    probe_splits: list[str] = []
    registry_dirty = False

    for b_idx in range(1, num_batches + 1):
        sp_lbl = f"probe_oos_{b_idx}"
        probe_splits.append(sp_lbl)
        if any(s["split"] == sp_lbl for s in reg["stocks"]):
            continue

        used_syms = {s["symbol"] for s in reg["stocks"]} | failed_syms
        remaining = [c for c in all_cands if c["symbol"] not in used_syms]
        target_mkt = {"us": int(round(batch_size * 0.40)), "hk": max(1, int(round(batch_size * 0.20)))}
        target_mkt["cn"] = max(1, batch_size - target_mkt["us"] - target_mkt["hk"])
        queue = _pick_round_candidates(remaining, round_num=100 + b_idx, batch_size=batch_size, seed=seed, max_attempts=batch_size + 45)

        attempted: set[str] = set()
        ingested: list[dict[str, Any]] = []
        mkt_cnt: Counter = Counter()
        while len(ingested) < batch_size:
            need_tot = batch_size - len(ingested)
            wave: list[dict[str, Any]] = []
            for m_key in ("us", "hk", "cn"):
                m_need = max(0, target_mkt[m_key] - mkt_cnt[m_key])
                if m_need <= 0:
                    continue
                for cand in [c for c in queue if c["market"] == m_key and c["symbol"] not in attempted][:m_need]:
                    if len(wave) >= min(max(need_tot, 4), 8):
                        break
                    wave.append(cand)
                    attempted.add(cand["symbol"])
            if len(wave) < min(max(need_tot, 4), 8):
                for cand in queue:
                    if cand["symbol"] in attempted:
                        continue
                    wave.append(cand)
                    attempted.add(cand["symbol"])
                    if len(wave) >= min(max(need_tot, 4), 8):
                        break
            if not wave:
                break
            if shared_ctx is None and any(not _has_local_cache(r["symbol"], loop_dir, work_root) for r in wave):
                shared_ctx, p1_ts, p2_ts = _init_shared_fetch_ctx(work_root, loop_dir, end_date)
            with concurrent.futures.ThreadPoolExecutor(max_workers=int(args.workers)) as pool:
                futs = [
                    pool.submit(
                        _fetch_one_stock, row,
                        loop_dir=loop_dir, work_root=work_root, end_date=end_date,
                        p1_ts=p1_ts, p2_ts=p2_ts, shared_ctx=shared_ctx or {},
                    )
                    for row in wave
                ]
                for f in futs:
                    ok_row, err_row = f.result()
                    if ok_row is not None:
                        m_ok = ok_row["market"]
                        if len(ingested) < batch_size and (
                            mkt_cnt[m_ok] < target_mkt[m_ok]
                            or not any(c["market"] != m_ok and mkt_cnt[c["market"]] < target_mkt[c["market"]] and c["symbol"] not in attempted for c in queue)
                        ):
                            ok_row["split"] = sp_lbl
                            ok_row["generation"] = int(reg.get("current_generation") or 0)
                            ok_row["probe_batch"] = b_idx
                            ingested.append(ok_row)
                            mkt_cnt[m_ok] += 1
                    elif err_row is not None and _PERMANENT_FAIL_RE.search(err_row.get("error", "")):
                        failed_syms.add(err_row["symbol"])

        if ingested:
            reg["stocks"].extend(ingested)
            registry_dirty = True
            print(json.dumps({"probe_split": sp_lbl, "added": len(ingested), "markets": dict(mkt_cnt)}, ensure_ascii=False), flush=True)

    failed_p.write_text(json.dumps(sorted(failed_syms), ensure_ascii=False, indent=2), encoding="utf-8")
    if registry_dirty:
        reg["split_counts"] = dict(Counter(r["split"] for r in reg["stocks"]))
        panel = el._compile_master_panel(loop_dir, reg)
    else:
        panel = pb.load_panel_npz(loop_dir / "panel_master.npz")

    champ_path = Path(args.champion or (loop_dir / "champion_ratchet_v2_combs15x.py")).resolve()
    frozen_path = Path(args.frozen_baseline or (loop_dir / "frozen_v261_baseline.py")).resolve()
    stage2_path = Path(args.stage2_incumbent).resolve() if getattr(args, "stage2_incumbent", "") else None

    champ_mod = el._load_v2_module(champ_path)
    frozen_mod = el._load_v2_module(frozen_path)
    stage2_mod = el._load_v2_module(stage2_path) if (stage2_path and stage2_path.is_file()) else None

    all_blinds = {str(r["split"]) for r in reg["stocks"] if str(r["split"]).startswith("blind_gen_")}
    probe_set = set(probe_splits)
    oos_all = all_blinds | probe_set

    def _eval_pack(sp_set: set[str]) -> dict[str, Any]:
        if not sp_set:
            return {}
        out_p = {
            "frozen_c15": _compact_metrics(evaluate_buffett_panel(panel, frozen_mod, sp_set, mode="combs_15x", include_samples=False)),
            "frozen_dcf": _compact_metrics(evaluate_buffett_panel(panel, frozen_mod, sp_set, mode="dcf", include_samples=False)),
            "champion_c15": _compact_metrics(evaluate_buffett_panel(panel, champ_mod, sp_set, mode="combs_15x", include_samples=False)),
        }
        if stage2_mod is not None:
            out_p["stage2_c15"] = _compact_metrics(evaluate_buffett_panel(panel, stage2_mod, sp_set, mode="combs_15x", include_samples=False))
        return out_p

    probe_batches = {sp: _eval_pack({sp}) for sp in probe_splits}
    probe_all_res = _eval_pack(probe_set)
    blind_all_res = _eval_pack(all_blinds)
    oos_all_res = _eval_pack(oos_all)

    # 6-point parameter neighborhood perturbation (flat plateau vs sharp local optimum)
    pert_specs = (
        ("windfall_1.05x", 1.05, 0.025, 10.0),
        ("windfall_1.15x", 1.15, 0.025, 10.0),
        ("stall_rev_2.0pct", 1.10, 0.020, 10.0),
        ("stall_rev_3.0pct", 1.10, 0.030, 10.0),
        ("stall_mult_9x", 1.10, 0.025, 9.0),
        ("stall_mult_11x", 1.10, 0.025, 11.0),
    )
    variants: list[dict[str, Any]] = []
    ent_vals = [oos_all_res["champion_c15"]["fcf"]["biz_unqual_ent_excl_rate"]]
    trap_vals = [oos_all_res["champion_c15"]["fcf"]["cheap_trap_cp_excl_rate"]]
    for tag, wf, sr, sm in pert_specs:
        try:
            p_mod = _load_perturbed_module(champ_path, tag=tag, windfall_mult=wf, stall_rev=sr, stall_mult=sm)
            ev_oos = _compact_metrics(evaluate_buffett_panel(panel, p_mod, oos_all, mode="combs_15x", include_samples=False))
            ev_prb = _compact_metrics(evaluate_buffett_panel(panel, p_mod, probe_set, mode="combs_15x", include_samples=False))
            ent_vals.append(ev_oos["fcf"]["biz_unqual_ent_excl_rate"])
            trap_vals.append(ev_oos["fcf"]["cheap_trap_cp_excl_rate"])
            variants.append({"tag": tag, "oos_all": ev_oos, "probe_all": ev_prb})
        except ValueError as exc:
            variants.append({"tag": tag, "error": str(exc)})

    max_spread_ent = round(max(ent_vals) - min(ent_vals), 6)
    max_spread_trap = round(max(trap_vals) - min(trap_vals), 6)

    # 200-iteration random mini-batch bootstrap on oos_all
    champ_vec = _evaluate_per_stock_vector(panel, champ_mod, oos_all, mode="combs_15x")
    frozen_vec = _evaluate_per_stock_vector(panel, frozen_mod, oos_all, mode="combs_15x")
    bs_res = _bootstrap_compare(
        champ_vec, frozen_vec,
        iters=int(args.bootstrap_iters),
        batch_size=int(args.bootstrap_size),
        seed=seed,
    )

    is_plateau = (
        max_spread_ent <= 0.03
        and max_spread_trap <= 0.02
        and bs_res.get("biz_unqual_ent_excl", {}).get("win_or_tie_rate", 0.0) >= 0.70
        and bs_res.get("cheap_trap_cp_excl", {}).get("win_or_tie_rate", 0.0) >= 0.70
    )
    verdict = "ROBUST_PLATEAU" if is_plateau else "LOCAL_OPTIMUM_WARNING"

    payload: dict[str, Any] = {
        "generated_at": _now_iso(),
        "seed": seed,
        "probe_splits": probe_splits,
        "total_library_stocks": len(reg["stocks"]),
        "probe_batches": probe_batches,
        "probe_all": probe_all_res,
        "blind_all": blind_all_res,
        "oos_all": oos_all_res,
        "neighborhood_perturbation": {
            "variants": variants,
            "max_spread": {
                "biz_unqual_ent_excl": max_spread_ent,
                "cheap_trap_cp_excl": max_spread_trap,
            },
        },
        "bootstrap_200": bs_res,
        "verdict": verdict,
    }
    js_p = loop_dir / "experiments" / "report_anti_local_optimum_probe.json"
    js_p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # STE-clean Markdown report
    pf = probe_all_res["frozen_c15"]["fcf"]
    pc = probe_all_res["champion_c15"]["fcf"]
    of = oos_all_res["frozen_c15"]["fcf"]
    oc = oos_all_res["champion_c15"]["fcf"]
    verdict_cn = "平坦稳健高原（未见明显局部最优）" if verdict == "ROBUST_PLATEAU" else "存在局部波动警示"
    md_lines = [
        "---",
        "title: 训练库复用与随机抽样防局部最优实测报告",
        f"date: {date.today().isoformat()}",
        "tags: [巴菲特三条件, 防局部最优, 样本外测试, autoresearch]",
        "---",
        "",
        "# 训练库复用与随机抽样防局部最优实测报告",
        "",
        "## 一、核心结论",
        "",
        f"本次新抽取 {probe_all_res['champion_c15']['n_stocks']} 家未入池企业并永久追加至可复用库，总库规模达 {len(reg['stocks'])} 家。",
        f"三重防局部最优检验最终判定为：{verdict_cn}。",
        f"在全新随机池上，棘轮最优解的整股排除率为 {_fmt_pct(pc['biz_unqual_ent_excl_rate'])}，陷阱时点排除率为 {_fmt_pct(pc['cheap_trap_cp_excl_rate'])}。",
        f"同期冻结基线在全新随机池上的整股排除率为 {_fmt_pct(pf['biz_unqual_ent_excl_rate'])}，陷阱时点排除率为 {_fmt_pct(pf['cheap_trap_cp_excl_rate'])}。",
        f"六点参数邻域微扰下，合并样本外整股排除极差为 {_fmt_pct(max_spread_ent)}，陷阱时点极差为 {_fmt_pct(max_spread_trap)}。",
        f"两百次随机小批重抽中，棘轮最优解相对冻结基线的整股胜平率为 {_fmt_pct(bs_res['biz_unqual_ent_excl']['win_or_tie_rate'])}，陷阱胜平率为 {_fmt_pct(bs_res['cheap_trap_cp_excl']['win_or_tie_rate'])}。",
        "",
        "本文缩写：自由现金流（FCF，经营现金流减资本开支）、企业价值（EV，市值减保守净现金）。",
        "其余缩写：年复合增长率（CAGR，跨年均化增速）、市盈率（PE，市值与净利润之比）。",
        "样本外独立池（OOS，未参与训练调参的股票集合）、自由现金流折现（DCF，未来现金流折现估值）。",
        "",
        "## 二、全新随机抽样与合并样本外对比",
        "",
        "| 样本池 | 版本 | 股数 | 业务不合格整股排除 | 低估值陷阱时点排除 | 买点 5 年更高 | 买点 CAGR>=7% | 违约退市买期 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
        f"| 全新随机池 | 冻结 V2.6.1（15×） | {probe_all_res['frozen_c15']['n_stocks']} | {_fmt_pct(pf['biz_unqual_ent_excl_rate'])} | {_fmt_pct(pf['cheap_trap_cp_excl_rate'])} | {_fmt_pct(pf['post_5y_up'])} | {_fmt_pct(pf['post_5y_7pct'])} | {probe_all_res['frozen_c15']['distress_delist_buy_cps']} |",
        f"| 全新随机池 | 棘轮最优解（15×） | {probe_all_res['champion_c15']['n_stocks']} | {_fmt_pct(pc['biz_unqual_ent_excl_rate'])} | {_fmt_pct(pc['cheap_trap_cp_excl_rate'])} | {_fmt_pct(pc['post_5y_up'])} | {_fmt_pct(pc['post_5y_7pct'])} | {probe_all_res['champion_c15']['distress_delist_buy_cps']} |",
        f"| 合并样本外 | 冻结 V2.6.1（15×） | {oos_all_res['frozen_c15']['n_stocks']} | {_fmt_pct(of['biz_unqual_ent_excl_rate'])} | {_fmt_pct(of['cheap_trap_cp_excl_rate'])} | {_fmt_pct(of['post_5y_up'])} | {_fmt_pct(of['post_5y_7pct'])} | {oos_all_res['frozen_c15']['distress_delist_buy_cps']} |",
        f"| 合并样本外 | 棘轮最优解（15×） | {oos_all_res['champion_c15']['n_stocks']} | {_fmt_pct(oc['biz_unqual_ent_excl_rate'])} | {_fmt_pct(oc['cheap_trap_cp_excl_rate'])} | {_fmt_pct(oc['post_5y_up'])} | {_fmt_pct(oc['post_5y_7pct'])} | {oos_all_res['champion_c15']['distress_delist_buy_cps']} |",
        "",
        "## 三、参数邻域微扰检验（合并样本外）",
        "",
        "| 参数微扰点 | 业务不合格整股排除 | 低估值陷阱时点排除 | 买点 CAGR>=7% |",
        "| --- | --- | --- | --- |",
        f"| `champion_base` | {_fmt_pct(oc['biz_unqual_ent_excl_rate'])} | {_fmt_pct(oc['cheap_trap_cp_excl_rate'])} | {_fmt_pct(oc['post_5y_7pct'])} |",
    ]
    for vr in variants:
        if "oos_all" in vr:
            vf = vr["oos_all"]["fcf"]
            md_lines.append(f"| `{vr['tag']}` | {_fmt_pct(vf['biz_unqual_ent_excl_rate'])} | {_fmt_pct(vf['cheap_trap_cp_excl_rate'])} | {_fmt_pct(vf['post_5y_7pct'])} |")
    md_lines.extend([
        "",
        "## 四、两百次随机小批重抽分位",
        "",
        "| 指标 | 第 10 分位 | 中位数 | 第 90 分位 | 相对冻结版胜平率 |",
        "| --- | --- | --- | --- | --- |",
        f"| 业务不合格整股排除 | {_fmt_pct(bs_res['biz_unqual_ent_excl']['p10'])} | {_fmt_pct(bs_res['biz_unqual_ent_excl']['median'])} | {_fmt_pct(bs_res['biz_unqual_ent_excl']['p90'])} | {_fmt_pct(bs_res['biz_unqual_ent_excl']['win_or_tie_rate'])} |",
        f"| 低估值陷阱时点排除 | {_fmt_pct(bs_res['cheap_trap_cp_excl']['p10'])} | {_fmt_pct(bs_res['cheap_trap_cp_excl']['median'])} | {_fmt_pct(bs_res['cheap_trap_cp_excl']['p90'])} | {_fmt_pct(bs_res['cheap_trap_cp_excl']['win_or_tie_rate'])} |",
        f"| 买点 5 年 CAGR>=7% | {_fmt_pct(bs_res['post_5y_7pct']['p10'])} | {_fmt_pct(bs_res['post_5y_7pct']['median'])} | {_fmt_pct(bs_res['post_5y_7pct']['p90'])} | — |",
        "",
    ])
    md_txt = "\n".join(md_lines)
    md_p = loop_dir / "experiments" / "report_anti_local_optimum_probe.md"
    md_p.write_text(md_txt, encoding="utf-8")
    payload["report_path"] = str(md_p)
    payload["json_path"] = str(js_p)
    return payload


def cmd_expand_oos_pool(args: argparse.Namespace) -> dict[str, Any]:
    """Drain remaining 3-index universe candidates into new probe_oos_4+ splits without touching base files."""
    import copy

    work_root = resolve_work_root(args.work_root or None) if getattr(args, "work_root", "") else Path.home() / "invest_data" / "rehearsal"
    loop_dir = Path(args.loop_dir).expanduser().resolve() if args.loop_dir else (work_root / "buffett_20r_loop")
    base_reg_p = Path(args.base_registry).expanduser().resolve() if getattr(args, "base_registry", "") else (loop_dir / "pool_registry.json")
    out_reg_p = Path(args.out_registry).expanduser().resolve() if getattr(args, "out_registry", "") else (loop_dir / "pool_registry_expanded.json")
    out_panel_p = Path(args.out_panel).expanduser().resolve() if getattr(args, "out_panel", "") else (loop_dir / "panel_master_expanded_splitfixed.npz")
    out_audit_p = Path(args.out_audit).expanduser().resolve() if getattr(args, "out_audit", "") else (loop_dir / "experiments" / "splitfix_expanded_panel_audit.json")

    if out_reg_p.resolve() == base_reg_p.resolve():
        raise ValueError("Refusing to overwrite base pool_registry.json; use a separate --out-registry.")
    if out_panel_p.resolve() in {(loop_dir / "panel_master.npz").resolve(), (loop_dir / "panel_master_splitfixed.npz").resolve()}:
        raise ValueError("Refusing to overwrite original panel_master*.npz; use a separate --out-panel.")

    for d in ("bars_store", "checkpoints_store", "experiments", "raw_cache/xbrl_cache", "raw_cache/sina_kline_cache", "raw_cache/westock_cache", "raw_cache/tk_none_cache", "raw_cache/tk_qfq_cache", "raw_cache/yahoo_cache"):
        (loop_dir / d).mkdir(parents=True, exist_ok=True)

    reg = copy.deepcopy(json.loads((out_reg_p if out_reg_p.is_file() else base_reg_p).read_text(encoding="utf-8")))
    uni = json.loads((loop_dir / "universe_master.json").read_text(encoding="utf-8"))
    all_cands: list[dict[str, Any]] = list(uni["candidates"])

    base_failed_p = loop_dir / "failed_symbols.json"
    exp_failed_p = loop_dir / "failed_symbols_expanded.json"
    if exp_failed_p.is_file():
        failed_syms: set[str] = set(json.loads(exp_failed_p.read_text(encoding="utf-8")))
    elif base_failed_p.is_file():
        failed_syms = set(json.loads(base_failed_p.read_text(encoding="utf-8")))
    else:
        failed_syms = set()

    existing_probe_nums = [
        int(str(s["split"]).split("_")[-1])
        for s in reg.get("stocks") or []
        if str(s.get("split") or "").startswith("probe_oos_") and str(s["split"]).split("_")[-1].isdigit()
    ]
    next_probe_idx = max(existing_probe_nums + [3]) + 1

    target_new = int(getattr(args, "target_new_stocks", 500) or 500)
    batch_size = max(1, int(getattr(args, "batch_size", 20) or 20))
    workers = max(1, int(getattr(args, "workers", 5) or 5))
    seed = int(getattr(args, "seed", 20261228) or 20261228)
    end_date = str(getattr(args, "end_date", "2025-12-31") or "2025-12-31")

    shared_ctx: Optional[dict[str, Any]] = None
    p1_ts = p2_ts = 0
    attempted_this_run: set[str] = set()
    pending_batch: list[dict[str, Any]] = []
    added_total = 0
    new_splits: list[str] = []
    transient_errors: list[dict[str, str]] = []
    wave_idx = 0

    def _flush_batch(rows: list[dict[str, Any]], sp_idx: int) -> None:
        sp_lbl = f"probe_oos_{sp_idx}"
        cur_gen = int(reg.get("current_generation") or 0)
        for r in rows:
            r["split"] = sp_lbl
            r["generation"] = cur_gen
            r["probe_batch"] = sp_idx
        reg["stocks"].extend(rows)
        reg["split_counts"] = dict(Counter(r["split"] for r in reg["stocks"]))
        reg["total_stocks"] = len(reg["stocks"])
        reg["updated_at"] = _now_iso()
        out_reg_p.parent.mkdir(parents=True, exist_ok=True)
        out_reg_p.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")
        exp_failed_p.write_text(json.dumps(sorted(failed_syms), ensure_ascii=False, indent=2), encoding="utf-8")
        new_splits.append(sp_lbl)
        mk_cnt = dict(Counter(r["market"] for r in rows))
        print(json.dumps({"probe_split": sp_lbl, "added": len(rows), "total": len(reg["stocks"]), "markets": mk_cnt}, ensure_ascii=False), flush=True)

    while added_total < target_new:
        used_syms = {str(s["symbol"]) for s in reg["stocks"]} | failed_syms | attempted_this_run
        remaining = [c for c in all_cands if str(c["symbol"]) not in used_syms]
        if not remaining:
            break
        wave_idx += 1
        wave_cap = min(len(remaining), max(batch_size, 25))
        wave = _pick_round_candidates(remaining, round_num=200 + wave_idx, batch_size=batch_size, seed=seed, max_attempts=wave_cap)
        if not wave:
            break
        for c in wave:
            attempted_this_run.add(str(c["symbol"]))

        if shared_ctx is None and any(not _has_local_cache(str(r["symbol"]), loop_dir, work_root) for r in wave):
            shared_ctx, p1_ts, p2_ts = _init_shared_fetch_ctx(work_root, loop_dir, end_date)

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [
                pool.submit(
                    _fetch_one_stock, row,
                    loop_dir=loop_dir, work_root=work_root, end_date=end_date,
                    p1_ts=p1_ts, p2_ts=p2_ts, shared_ctx=shared_ctx or {},
                )
                for row in wave
            ]
            for f in futs:
                ok_row, err_row = f.result()
                if ok_row is not None and added_total < target_new:
                    pending_batch.append(ok_row)
                    added_total += 1
                    if len(pending_batch) >= batch_size:
                        _flush_batch(pending_batch, next_probe_idx)
                        next_probe_idx += 1
                        pending_batch = []
                elif err_row is not None:
                    if _PERMANENT_FAIL_RE.search(err_row.get("error", "")):
                        failed_syms.add(err_row["symbol"])
                    else:
                        transient_errors.append(err_row)

    if pending_batch:
        _flush_batch(pending_batch, next_probe_idx)
        pending_batch = []
    exp_failed_p.write_text(json.dumps(sorted(failed_syms), ensure_ascii=False, indent=2), encoding="utf-8")

    import gate2_buffett_funnel as g2
    sf_res = g2.build_splitfixed_panel_from_registry(
        loop_dir=loop_dir,
        reg=reg,
        out_panel_p=out_panel_p,
        out_audit_p=out_audit_p,
        end_date=end_date,
    )
    reg["expanded_panel_source_sha256"] = sf_res["splitfixed_source_sha256"]
    reg["expanded_panel_file_sha256"] = sf_res["splitfixed_panel_file_sha256"]
    out_reg_p.write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "out_registry": str(out_reg_p),
        "out_panel": str(out_panel_p),
        "out_audit": str(out_audit_p),
        "added_total": added_total,
        "total_stocks": len(reg["stocks"]),
        "new_splits": new_splits,
        "failed_total": len(failed_syms),
        "transient_error_count": len(transient_errors),
        "transient_errors_sample": transient_errors[:15],
        "splitfix_adjusted_count": sf_res["adjusted_count"],
        "splitfix_warning_count": sf_res["warning_count"],
        "splitfixed_panel_file_sha256": sf_res["splitfixed_panel_file_sha256"],
    }


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Automated 20-round Buffett 3-criteria reverse-exclusion & autoresearch engine.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_bu = sub.add_parser("build-universe")
    p_bu.add_argument("--work-root", default="")
    p_bu.add_argument("--loop-dir", default="")
    p_bu.add_argument("--ah-map", default="")
    p_bu.add_argument("--seed-bank", default="")

    p_ir = sub.add_parser("ingest-rounds")
    p_ir.add_argument("--work-root", default="")
    p_ir.add_argument("--loop-dir", default="")
    p_ir.add_argument("--start-round", type=int, required=True)
    p_ir.add_argument("--end-round", type=int, required=True)
    p_ir.add_argument("--batch-size", type=int, default=15)
    p_ir.add_argument("--workers", type=int, default=4)
    p_ir.add_argument("--end-date", default="2025-12-31")
    p_ir.add_argument("--seed", type=int, default=20261226)
    p_ir.add_argument("--frozen-baseline", default="")
    p_ir.add_argument("--active-candidate", default="")

    p_vt = sub.add_parser("verify-buffett-train")
    p_vt.add_argument("--work-root", default="")
    p_vt.add_argument("--loop-dir", default="")
    p_vt.add_argument("--candidate", default="")
    p_vt.add_argument("--frozen-baseline", default="")
    p_vt.add_argument("--max-ast-branches", type=int, default=295)
    p_vt.add_argument("--skip-pytest", action="store_true")
    p_vt.add_argument("--out-json", default="")
    p_vt.add_argument("--label", default="")
    p_vt.add_argument("--ruler", choices=("v1", "v2"), default="v1")

    p_gv = sub.add_parser("gate-buffett-verdict")
    p_gv.add_argument("--work-root", default="")
    p_gv.add_argument("--loop-dir", default="")
    p_gv.add_argument("--baseline", required=True)
    p_gv.add_argument("--candidate", default="")
    p_gv.add_argument("--blind-splits", required=True)
    p_gv.add_argument("--label", default="")
    p_gv.add_argument("--max-ast-branches", type=int, default=295)
    p_gv.add_argument("--max-unseals-per-gen", type=int, default=1)
    p_gv.add_argument("--allow-recheck-burned", action="store_true")
    p_gv.add_argument("--skip-pytest", action="store_true")
    p_gv.add_argument("--results-tsv", default="")
    p_gv.add_argument("--handoff-json", default="")
    p_gv.add_argument("--ruler", choices=("v1", "v2"), default="v1")

    p_rp = sub.add_parser("render-final-report")
    p_rp.add_argument("--work-root", default="")
    p_rp.add_argument("--loop-dir", default="")
    p_rp.add_argument("--frozen-baseline", default="")
    p_rp.add_argument("--final-incumbent", default="")

    p_al = sub.add_parser("archive-library")
    p_al.add_argument("--work-root", default="")
    p_al.add_argument("--loop-dir", default="")
    p_al.add_argument("--champion", default="")
    p_al.add_argument("--champion-filename", default="champion_ratchet_v2_combs15x.py")
    p_al.add_argument("--frozen-baseline", default="")

    p_ev = sub.add_parser("eval-reusable-library")
    p_ev.add_argument("--work-root", default="")
    p_ev.add_argument("--loop-dir", default="")
    p_ev.add_argument("--candidate", default="")
    p_ev.add_argument("--splits", default="oos_all")
    p_ev.add_argument("--mode", choices=("combs_15x", "dcf"), default="combs_15x")
    p_ev.add_argument("--label", default="")

    p_rs = sub.add_parser("render-step1-report")
    p_rs.add_argument("--work-root", default="")
    p_rs.add_argument("--loop-dir", default="")
    p_rs.add_argument("--frozen-baseline", default="")
    p_rs.add_argument("--incumbent-champion", default="")
    p_rs.add_argument("--step1-candidate", default="")
    p_rs.add_argument("--verdict-json", default="")

    p_pb = sub.add_parser("probe-random-batch")
    p_pb.add_argument("--work-root", default="")
    p_pb.add_argument("--loop-dir", default="")
    p_pb.add_argument("--num-batches", type=int, default=3)
    p_pb.add_argument("--batch-size", type=int, default=15)
    p_pb.add_argument("--seed", type=int, default=20261227)
    p_pb.add_argument("--workers", type=int, default=4)
    p_pb.add_argument("--end-date", default="2025-12-31")
    p_pb.add_argument("--champion", default="")
    p_pb.add_argument("--stage2-incumbent", default="")
    p_pb.add_argument("--frozen-baseline", default="")
    p_pb.add_argument("--bootstrap-iters", type=int, default=200)
    p_pb.add_argument("--bootstrap-size", type=int, default=20)

    p_eo = sub.add_parser("expand-oos-pool")
    p_eo.add_argument("--work-root", default="")
    p_eo.add_argument("--loop-dir", default="")
    p_eo.add_argument("--base-registry", default="")
    p_eo.add_argument("--out-registry", default="")
    p_eo.add_argument("--out-panel", default="")
    p_eo.add_argument("--out-audit", default="")
    p_eo.add_argument("--target-new-stocks", type=int, default=500)
    p_eo.add_argument("--batch-size", type=int, default=20)
    p_eo.add_argument("--workers", type=int, default=5)
    p_eo.add_argument("--seed", type=int, default=20261228)
    p_eo.add_argument("--end-date", default="2025-12-31")

    args = ap.parse_args(argv)
    if args.cmd == "build-universe":
        print(json.dumps(cmd_build_universe(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "ingest-rounds":
        print(json.dumps(cmd_ingest_rounds(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "verify-buffett-train":
        _out, rc = cmd_verify_buffett_train(args)
        return rc
    if args.cmd == "gate-buffett-verdict":
        print(json.dumps(cmd_gate_buffett_verdict(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "render-final-report":
        print(json.dumps(cmd_render_final_report(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "archive-library":
        print(json.dumps(cmd_archive_library(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "eval-reusable-library":
        print(json.dumps(cmd_eval_reusable_library(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "render-step1-report":
        print(json.dumps(cmd_render_step1_report(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "probe-random-batch":
        print(json.dumps(cmd_probe_random_batch(args), ensure_ascii=False, indent=2))
        return 0
    if args.cmd == "expand-oos-pool":
        print(json.dumps(cmd_expand_oos_pool(args), ensure_ascii=False, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
