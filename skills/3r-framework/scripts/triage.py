#!/usr/bin/env python3
"""3R 分诊器——下次分析前一条命令决定走哪条路（FULL / REVERDICT / INCREMENT / FAST）。

用法（路径相对本 skill 目录）:
    python3 scripts/triage.py <bundle.json> --db-root <dir> [--events-file <公告全表.json>] [--pretty]

流程: 读 snapshot_3r.json → skill 版本比对 → 最新财报期（包内 meta.data_through）→ 扫描快照归档后的公告 → 输出路径与 next_actions。
输入: 数据包 bundle.json（../invest-shared/data-bundle.md）+ 快照库（作者本机编排，见 references/local-orchestration.md §一）
      + 公告全表（随包非标量材料，data-requirements.md §二: JSON 数组 [{"time": "YYYY-MM-DD ...", "title": "..."}]）。
输出: stdout 一个 JSON（--pretty 缩进）；stderr 四行人可读摘要。
"""
import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve()
SKILL_MD = HERE.parents[1] / "SKILL.md"

# 复用 snapshot_3r 的单一事实源（代码归一化 + 快照路径解析），避免两处口径漂移
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))
from snapshot_3r import normalize_code, resolve_snapshot_path  # noqa: E402

PERIOD_RE = re.compile(r"^\d{4}-?(\d{2})-?(\d{2})")
PERIOD_RANK = {"Q1": 0, "H1": 1, "Q3": 2, "FY": 3}
MONTH_DAY_PERIOD = {"03-31": "Q1", "06-30": "H1", "09-30": "Q3", "12-31": "FY"}
PERIOD_ALIAS = {"Q2": "H1", "H2": "FY", "Q4": "FY"}   # 数据包期间键的各种写法 → 分诊用期名

# 顺序匹配，命中即归类；大小写不敏感（英文标题也吃得住），含繁体
CATEGORIES = [
    ("财报类", ["業績", "业绩", "季度更新", "季報", "季报", "中期報告", "中期报告",
               "年度報告", "年度报告", "盈利預告", "盈利预告", "盈利警告", "盈喜", "盈警"]),
    ("回购类", ["購回", "购回", "回购"]),
    ("资本运作类", ["收購", "收购", "出售", "合併", "合并", "配售", "增發", "增发",
                   "認購", "认购", "須予披露", "须予披露"]),
    ("人事类", ["辭任", "辞任", "委任", "任命", "離職", "离职"]),
    ("监管风险类", ["監管", "监管", "處罰", "处罚", "訴訟", "诉讼", "調查", "调查", "禁制"]),
]


def symbol_for(code):
    """3R 规范代码 → 市场代码：hk00700→00700.HK，sh600519→600519，usAAPL→AAPL（报告标注用）。"""
    if code.startswith("hk"):
        return f"{code[2:]}.HK"
    if code[:2] in ("sh", "sz", "bj") or code.startswith("us"):
        return code[2:]
    return code


def skill_version():
    for line in SKILL_MD.read_text(encoding="utf-8").splitlines()[:40]:
        m = re.match(r'^version:\s*"?([^"\n]+)"?', line)
        if m:
            return m.group(1).strip()
    return None


def period_of(datestr):
    """'2026-06-30' / '2026-06-30T00:00:00' → '2026H1'；非期末日返回 None。"""
    m = PERIOD_RE.match(str(datestr or ""))
    if not m:
        return None
    suffix = MONTH_DAY_PERIOD.get(f"{m.group(1)}-{m.group(2)}")
    return str(datestr)[:4] + suffix if suffix else None


_FY_PERIOD_RE = re.compile(r"^FY(\d{4})(H[12]|Q[1-4])?$")
_LEGACY_PERIOD_RE = re.compile(r"^(\d{4})(FY|H[12]|Q[1-4])$")


def norm_period(period):
    """数据包期间键 → 分诊期名（2026Q2→2026H1，2026Q4/2026H2/FY2025→2026FY/2025FY）；非法返回 None。

    财年键 `FY2025` / `FY2026Q2` 与旧键 `2025FY` / `2026Q2` 都认（契约 §3 C14）；输出仍是分诊自己的 `YYYY<期名>` 标签。
    """
    s = str(period or "")
    m = _FY_PERIOD_RE.match(s)
    if m:
        suf = m.group(2) or "FY"
        return f"{m.group(1)}{PERIOD_ALIAS.get(suf, suf)}"
    m = _LEGACY_PERIOD_RE.match(s)
    if m:
        return f"{m.group(1)}{PERIOD_ALIAS.get(m.group(2), m.group(2))}"
    return None


def period_key(period):
    """年+期序比较。纯字符串比较同年内会错（'Q1' > 'H1'、'FY' < 'H1'），故拆元组。"""
    if not isinstance(period, str):
        return None
    m = _FY_PERIOD_RE.match(period)
    if m:
        suf = m.group(2) or "FY"
        return (int(m.group(1)), PERIOD_RANK[suf]) if suf in PERIOD_RANK else None
    m = _LEGACY_PERIOD_RE.match(period)
    if m and m.group(2) in PERIOD_RANK:
        return (int(m.group(1)), PERIOD_RANK[m.group(2)])
    return None


def classify(title):
    low = str(title or "").lower()
    for name, keywords in CATEGORIES:
        if any(k.lower() in low for k in keywords):
            return name
    return "其他"


def load_bundle(path):
    """(bundle, None) 或 (None, 错误串)。"""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")), None
    except OSError as exc:
        return None, f"bundle: 数据包读取失败（{exc}）→ 路径降级 FULL"
    except json.JSONDecodeError as exc:
        return None, f"bundle: 数据包 JSON 解析失败（{exc}）→ 路径降级 FULL"


def load_events(path):
    """公告全表（随包材料）→ ([{time, title}], None) 或 ([], 错误串)。接受数组或 {"notices": [...]} 包装。"""
    if path is None:
        return [], "events: 未提供公告全表（随包材料，data-requirements.md §二）——FAST 路径的事件增量节无法扫描"
    try:
        rows = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        return [], f"events: 公告全表读取失败（{exc}）"
    except json.JSONDecodeError as exc:
        return [], f"events: 公告全表解析失败（{exc}）"
    if isinstance(rows, dict):
        rows = rows.get("notices") or rows.get("data") or []
    return [r for r in rows if isinstance(r, dict)], None


def latest_period(bundle):
    """包内最新财报期 = max(meta.data_through, 各字段期间键) → '2026H1'；空包 → None。"""
    meta = bundle.get("meta") or {}
    periods = {norm_period(meta.get("data_through"))}
    for f in (bundle.get("fields") or {}).values():
        periods |= {norm_period(p) for p in (f.get("values") or {})}
    periods = [p for p in periods if p]
    return max(periods, key=period_key) if periods else None


def scan_events(rows, archived_at):
    """取 archived_at 之后的公告并分类。shortcut: 按日粒度比较，同日公告算入，改用时间戳。"""
    day = str(archived_at or "")[:10]
    out = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        time = str(row.get("time") or "")
        if day and time[:10] < day:
            continue
        title = str(row.get("title") or "")
        out.append({"date": time, "title": title, "category": classify(title)})
    return sorted(out, key=lambda e: e["date"], reverse=True)


def next_actions(path, code, symbol, latest, events):
    snap = "python3 scripts/snapshot_3r.py"
    db = "--db-root <快照库目录>"
    refresh = (f"{snap} refresh {code} {db} --price <现价> --pe-pct <PE分位> "
               f"--note \"{datetime.now().date()} 刷新\"")
    if path == "FULL":
        return [
            "按 SKILL.md Step 1-7 跑全量 3R（无可用 final 快照）",
            "数据：按 data-requirements.md / markets/{cn,hk,us}/requirements.md 备齐 bundle.json（scripts/validate_market.py 过检）",
            f"定稿后落快照：{snap} init {code} {db} --name <公司名> --period <期> --price-date <YYYY-MM-DD>",
            f"再定稿：{snap} set-final {code} {db}",
        ]
    if path == "REVERDICT":
        return [
            "skill 版本已升级：按 SKILL.md Step 3 计算器全量重算判卷（禁沿用旧分数）",
            f"重跑后更新快照 skill_version：{snap} init {code} {db} --name <公司名> --period <期> "
            f"--price-date <YYYY-MM-DD> --force && {snap} set-final {code} {db}",
            refresh,
        ]
    if path == "INCREMENT":
        return [
            f"增量拆解新期 {latest}：按 earnings-teardown skill（兄弟目录）只拆新期（历史期复用快照结论）",
            "判卷复核：新期数据回填判卷表，核销/升级原证伪条款，不重算历史",
            refresh,
        ]
    actions = [
        "行情 quote：重备数据包——刷新 fields.close（收盘价）、market_series 与 meta.as_of",
        "PE 分位：python3 scripts/pe_percentile.py <bundle.json> --metric pe_ttm",
        refresh,
    ]
    if events:
        kinds = sorted({e["category"] for e in events})
        actions.append(f"逐条研究 {len(events)} 条新公告事件并写增量节（{'、'.join(kinds)}）")
    return actions


def build_report(bundle_path, db_root, events_file=None):
    errors = []
    bundle, err = load_bundle(bundle_path)
    if err:
        errors.append(err)
    code = str(((bundle or {}).get("meta") or {}).get("code") or Path(bundle_path).stem)
    canon = normalize_code(code)
    snap_path, _, legacy_warn = resolve_snapshot_path(db_root, code)
    if legacy_warn:
        print(legacy_warn, file=sys.stderr)
        errors.append(legacy_warn)
    snap = None
    if snap_path.exists():
        try:
            snap = json.loads(snap_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            errors.append(f"快照 JSON 解析失败（{exc}）")
    found = isinstance(snap, dict)
    snap = snap if found else {}
    basis = snap.get("basis") or {}
    basis_period = basis.get("period")
    archived_at = snap.get("archived_at")
    symbol = symbol_for(canon)
    current = skill_version()
    snap_version = snap.get("skill_version") if found else None
    version_match = True if not found else snap_version == current

    path = None
    if not found or snap.get("status") != "final":
        path = "FULL"  # 无快照/未定稿：只能全量
    elif not version_match:
        path = "REVERDICT"

    latest = None if err else latest_period(bundle or {})
    if latest is None:
        if not err:
            errors.append("bundle: 未能解析出最新财报期（meta.data_through / 期间键）→ 路径降级 FULL")
        path = "FULL"
    elif path is None:
        base_key = period_key(basis_period)
        if base_key is None:
            errors.append(f"快照 basis.period 不可用（{basis_period!r}）→ 路径降级 FULL")
            path = "FULL"
        elif period_key(latest) > base_key:
            path = "INCREMENT"

    events = []
    if found:
        rows, err = load_events(events_file)
        if err:
            errors.append(err)
        else:
            events = scan_events(rows, archived_at)

    if path is None:
        path = "FAST"

    return {
        "code": canon,
        "ticker": symbol,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "snapshot": {"found": found, "status": snap.get("status"), "basis_period": basis_period,
                     "archived_at": archived_at},
        "skill_version": {"snapshot": snap_version, "current": current, "match": version_match},
        "latest_period": latest,
        "path": path,
        "events": events,
        "next_actions": next_actions(path, canon, symbol, latest, events),
        "errors": errors,
    }


def main():
    ap = argparse.ArgumentParser(prog="triage", description="3R 分诊：本次该走哪条路")
    ap.add_argument("bundle", help="数据包 bundle.json（最新财报期取 meta.data_through）")
    ap.add_argument("--db-root", required=True, help="快照库根目录（本机位置见 references/local-orchestration.md；测试用 tmp 目录）")
    ap.add_argument("--events-file", dest="events_file", default=None, help="公告全表 JSON（随包材料；缺省则不扫事件）")
    ap.add_argument("--pretty", action="store_true", help="JSON 缩进输出")
    a = ap.parse_args()

    out = build_report(a.bundle, a.db_root, a.events_file)
    print(json.dumps(out, ensure_ascii=False, indent=2 if a.pretty else None))

    kinds = {}
    for e in out["events"]:
        kinds[e["category"]] = kinds.get(e["category"], 0) + 1
    snap = out["snapshot"]
    print(f"{out['code']} → {out['path']}", file=sys.stderr)
    print(f"  快照: {snap['status'] or '缺失'} · {snap['basis_period'] or '-'} · "
          f"归档 {snap['archived_at'] or '-'}", file=sys.stderr)
    print(f"  最新财报期: {out['latest_period'] or '-'} | skill "
          f"{out['skill_version']['snapshot'] or '-'} vs {out['skill_version']['current']} "
          f"({'一致' if out['skill_version']['match'] else '不一致'})", file=sys.stderr)
    print(f"  新公告 {len(out['events'])} 条"
          f"{'：' + '、'.join(f'{k}×{v}' for k, v in kinds.items()) if kinds else ''}", file=sys.stderr)
    if out["errors"]:
        print(f"  ⚠️ errors {len(out['errors'])} 条（见 JSON errors）", file=sys.stderr)


if __name__ == "__main__":
    main()
