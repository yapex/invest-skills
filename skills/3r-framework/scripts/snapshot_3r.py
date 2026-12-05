#!/usr/bin/env python3
"""3R 分析快照（snapshot_3r.json）——定稿时落一份「依据哪期财报/哪天价格」，供下次分析复用。

用法（路径相对本 skill 目录；--db-root 为快照库根目录，作者本机位置见 references/local-orchestration.md §一）:
    python3 scripts/snapshot_3r.py init <代码> --db-root <dir> --name <公司名> \
        --period <期> --price-date <YYYY-MM-DD> [--fx-to-cny <float>] [--force]
    python3 scripts/snapshot_3r.py validate <代码> --db-root <dir>
    python3 scripts/snapshot_3r.py show <代码> --db-root <dir>
    python3 scripts/snapshot_3r.py refresh <代码> --db-root <dir> --price <float> \
        --pe-pct <float> [--implied-g <float>] [--fx-to-cny <float>] [--note <str>]
    python3 scripts/snapshot_3r.py set-final <代码> --db-root <dir>

位置: <db-root>/<规范代码>/snapshots/snapshot_3r.json
口径: 代码先经 canonical_symbol() 归一（600660→sh600660、00700→hk00700、aapl→usAAPL）；
      写（init）一律落规范目录，读兼容历史非规范目录并告警。
      只有 status=final 的快照会被 triage.py 认可；draft 视为未定稿。
"""
import argparse
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

SKILL_MD = Path(__file__).resolve().parents[1] / "SKILL.md"
PERIOD_RE = re.compile(r"^\d{4}(FY|H1|Q1|Q3)$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_A_SHARE = (("sh", "6"), ("sz", "0"), ("sz", "3"), ("bj", "4"), ("bj", "8"))  # 裸 6 位代码首号 → 市场


def canonical_symbol(code):
    """外部代码 → 规范目录名：600660→sh600660、000858→sz000858、430047→bj430047、00700.HK/00700→hk00700、
    aapl/AAPL→usAAPL；已是规范形原样返回；无法识别抛 ValueError。与数据包 meta.code 同一套写法。"""
    raw = str(code or "").strip()
    if re.fullmatch(r"(sh|sz|bj)\d{6}|hk\d{5}|us[A-Z][A-Z.\-]{0,9}", raw):
        return raw
    if re.fullmatch(r"\d{6}", raw):
        for mk, first in _A_SHARE:
            if raw.startswith(first):
                return mk + raw
        raise ValueError(f"A 股代码无法判定市场: {raw}")
    m = re.fullmatch(r"(\d{1,5})\.HK", raw, re.I)
    if m:
        return "hk" + m.group(1).zfill(5)
    if re.fullmatch(r"\d{5}", raw):
        return "hk" + raw
    if re.fullmatch(r"[A-Za-z][A-Za-z.\-]{0,9}", raw):
        return "us" + raw.upper()
    raise ValueError(f"无法识别的代码: {raw}")


def skill_version():
    """从 SKILL.md frontmatter 的 version: 行解析（前 40 行足够，别全文件扫）。"""
    head = SKILL_MD.read_text(encoding="utf-8").splitlines()[:40]
    for line in head:
        m = re.match(r'^version:\s*"?([^"\n]+)"?', line)
        if m:
            return m.group(1).strip()
    sys.exit(f"❌ 无法从 {SKILL_MD} 解析 version")


def normalize_code(code):
    """外部代码 → 快照库规范目录名（600660→sh600660，00700.HK/00700→hk00700，aapl→usAAPL）。

    无法识别的特殊代码（canonical_symbol 抛 ValueError）安全回退原串 strip，不崩溃。
    """
    raw = str(code or "").strip()
    try:
        return canonical_symbol(raw)
    except ValueError:
        return raw


def resolve_snapshot_path(db_root, code, *, for_write=False):
    """定位快照：返回 (path, canon_code, legacy_warn)。

    for_write=True（init）：永远写 canonical 目录，杜绝再生成裸码非规范目录。
    for_write=False（validate/show/refresh/set-final/triage）：先找 canonical；
      不存在且裸码目录（历史非规范）有快照时兼容回退，并返回告警串供调用方打 stderr。
    """
    canon = normalize_code(code)
    raw = str(code or "").strip()
    root = Path(db_root).expanduser()
    path = root / canon / "snapshots" / "snapshot_3r.json"
    if for_write or path.exists() or raw == canon:
        return path, canon, None
    legacy = root / raw / "snapshots" / "snapshot_3r.json"
    if legacy.exists():
        warn = f"⚠️ 命中历史非规范目录 {raw}，建议迁移为 {canon}"
        return legacy, canon, warn
    return path, canon, None


def snapshot_path(db_root, code):
    """向后兼容入口：等价于 canonical 路径（读路径的历史回退见 resolve_snapshot_path）。"""
    return resolve_snapshot_path(db_root, code)[0]


def dump(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load(path):
    if not path.exists():
        sys.exit(f"❌ 快照不存在: {path}（先 init）")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        sys.exit(f"❌ 快照不是合法 JSON: {path}（{exc}）")


def validate(doc):
    """逐条报错不短路；返回错误列表（空=通过）。"""
    errs = []
    if not isinstance(doc, dict):
        return ["快照顶层必须是 JSON 对象"]
    if doc.get("schema_version") != "1.0":
        errs.append(f"schema_version 必须为 \"1.0\"（当前 {doc.get('schema_version')!r}）")
    if doc.get("status") not in ("draft", "final"):
        errs.append(f"status 必须为 draft|final（当前 {doc.get('status')!r}）")
    for k in ("code", "name", "skill_version", "archived_at"):
        v = doc.get(k)
        if not isinstance(v, str) or not v.strip():
            errs.append(f"{k} 必填且非空")
    at = doc.get("archived_at")
    if isinstance(at, str) and at.strip():
        try:
            datetime.fromisoformat(at)
        except ValueError:
            errs.append(f"archived_at 不是可解析的 ISO 时间: {at!r}")
    basis = doc.get("basis")
    if not isinstance(basis, dict):
        errs.append("basis 必须是对象")
    else:
        period = basis.get("period")
        if not (isinstance(period, str) and PERIOD_RE.match(period)):
            errs.append(f"basis.period 格式须为 YYYY+FY|H1|Q1|Q3（当前 {period!r}）")
        price_date = basis.get("price_date")
        if not (isinstance(price_date, str) and DATE_RE.match(price_date)):
            errs.append(f"basis.price_date 格式须为 YYYY-MM-DD（当前 {price_date!r}）")
        else:
            try:
                date.fromisoformat(price_date)
            except ValueError:
                errs.append(f"basis.price_date 不是合法日期: {price_date!r}")
        fx = basis.get("fx_to_cny")
        if fx is not None and (isinstance(fx, bool) or not isinstance(fx, (int, float))
                               or not 0 < fx < 20):
            errs.append(f"basis.fx_to_cny 须为 0<x<20 的数或 null（当前 {fx!r}）")
    for k in ("report", "price_model", "volatile", "refresh_log"):
        if k not in doc:
            errs.append(f"{k} 键必须存在")
    log = doc.get("refresh_log")
    if log is not None and not isinstance(log, list):
        errs.append("refresh_log 必须是数组")
    elif isinstance(log, list):
        for i, row in enumerate(log):
            if not isinstance(row, dict):
                errs.append(f"refresh_log[{i}] 必须是对象")
                continue
            for k in ("date", "price", "pe_pct"):
                if row.get(k) in (None, ""):
                    errs.append(f"refresh_log[{i}].{k} 缺失")
    return errs


def cmd_init(a):
    path, canon, _ = resolve_snapshot_path(a.db_root, a.code, for_write=True)
    if path.exists() and not a.force:
        print(f"❌ 快照已存在: {path}（不覆盖；要重建加 --force）", file=sys.stderr)
        sys.exit(2)
    doc = {
        "schema_version": "1.0",
        "status": "draft",
        "code": canon,
        "name": a.name,
        "skill_version": skill_version(),
        "archived_at": datetime.now().isoformat(timespec="seconds"),
        "basis": {"period": a.period, "price_date": a.price_date, "fx_to_cny": a.fx_to_cny},
        "report": {"md_path": None, "eo_slug": None},
        "price_model": {"owner_earnings_base": None, "discount_rate": None, "params": {}},
        "volatile": {"price": None, "ccy": None, "mkt_cap": None,
                     "pe_pct_10y": None, "implied_g": None, "buy_zone": None},
        "refresh_log": [],
    }
    # init 就尽快暴露坏参数（exit 1），别等 validate
    errs = validate(doc)
    if errs:
        print("❌ init 参数不合格：", file=sys.stderr)
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        sys.exit(1)
    dump(path, doc)
    print(f"✅ 已生成 draft 快照: {path}")
    print(f"   依据 {a.period} · 价格日 {a.price_date} · skill {doc['skill_version']}"
          "（定稿后 set-final 才会被 triage 认可）")


def _read_path(a):
    """读类命令统一入口：canonical 优先，历史裸码目录回退并告警。"""
    path, canon, legacy_warn = resolve_snapshot_path(a.db_root, a.code)
    if legacy_warn:
        print(legacy_warn, file=sys.stderr)
    return path, canon


def cmd_validate(a):
    path, canon = _read_path(a)
    doc = load(path)
    errs = validate(doc)
    if errs:
        print(f"❌ {canon} 快照校验失败 {len(errs)} 项：", file=sys.stderr)
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        sys.exit(1)
    print(f"OK {canon} 快照符合 schema v{doc['schema_version']}（status={doc['status']}）")


def cmd_show(a):
    path, canon = _read_path(a)
    doc = load(path)
    basis = doc.get("basis") or {}
    print(f"== {canon} {doc.get('name')} ==")
    if doc.get("code") != canon:
        print(f"code 字段: {doc.get('code')}（历史非规范值，建议迁移为 {canon}）")
    print(f"status: {doc.get('status')} | schema {doc.get('schema_version')} | skill {doc.get('skill_version')}")
    print(f"archived_at: {doc.get('archived_at')}")
    print(f"basis: period={basis.get('period')} price_date={basis.get('price_date')}"
          f" fx_to_cny={basis.get('fx_to_cny')}")
    vol = doc.get("volatile") or {}
    print(f"volatile: price={vol.get('price')} pe_pct_10y={vol.get('pe_pct_10y')}"
          f" implied_g={vol.get('implied_g')}")
    log = doc.get("refresh_log") or []
    print(f"refresh_log: {log[-1] if log else '（空）'}")


def cmd_refresh(a):
    path, canon = _read_path(a)
    doc = load(path)
    vol = doc.setdefault("volatile", {})
    vol["price"] = a.price
    vol["pe_pct_10y"] = a.pe_pct
    if a.implied_g is not None:
        vol["implied_g"] = a.implied_g
    if a.fx_to_cny is not None:
        doc.setdefault("basis", {})["fx_to_cny"] = a.fx_to_cny
    doc.setdefault("refresh_log", []).append({
        "date": date.today().isoformat(), "price": a.price, "pe_pct": a.pe_pct, "note": a.note})
    dump(path, doc)
    print(f"✅ {canon} volatile 已刷新（price={a.price} pe_pct={a.pe_pct}），"
          f"refresh_log 共 {len(doc['refresh_log'])} 条")


def cmd_set_final(a):
    path, canon = _read_path(a)
    doc = load(path)
    errs = validate(doc)
    if errs:
        print(f"❌ 不能定稿，快照校验失败 {len(errs)} 项：", file=sys.stderr)
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        sys.exit(1)
    basis = doc.get("basis") or {}
    if not basis.get("period") or not basis.get("price_date"):
        sys.exit("❌ 不能定稿：basis.period / basis.price_date 不能为空")
    doc["status"] = "final"
    dump(path, doc)
    print(f"✅ {canon} 快照已定稿（status=final）；triage.py 现在会认可它")


def main():
    ap = argparse.ArgumentParser(prog="snapshot_3r", description="3R 分析快照读写")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, help_):
        p = sub.add_parser(name, help=help_)
        p.add_argument("code")
        p.add_argument("--db-root", required=True, help="快照库根目录（本机位置见 references/local-orchestration.md；测试用 tmp 目录）")
        return p

    p = add("init", "生成 draft 快照模板")
    p.add_argument("--name", required=True)
    p.add_argument("--period", required=True, help="如 2026H1 / 2025FY")
    p.add_argument("--price-date", required=True, help="YYYY-MM-DD")
    p.add_argument("--fx-to-cny", type=float, default=None)
    p.add_argument("--force", action="store_true", help="覆盖已有快照")
    p.set_defaults(func=cmd_init)

    add("validate", "schema 校验").set_defaults(func=cmd_validate)
    add("show", "人可读摘要").set_defaults(func=cmd_show)

    p = add("refresh", "刷新 volatile + append refresh_log")
    p.add_argument("--price", type=float, required=True)
    p.add_argument("--pe-pct", type=float, required=True, dest="pe_pct")
    p.add_argument("--implied-g", type=float, default=None, dest="implied_g")
    p.add_argument("--fx-to-cny", type=float, default=None)
    p.add_argument("--note", default=None)
    p.set_defaults(func=cmd_refresh)

    add("set-final", "draft → final").set_defaults(func=cmd_set_final)

    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()
