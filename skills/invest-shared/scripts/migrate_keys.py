#!/usr/bin/env python3
"""期间键迁移（契约 §3，C14）：旧键 `2026Q3` → 财年键 `FY2026Q3`，并给每个期间条目补 `period_end`。

用法:
    python3 migrate_keys.py <bundle.json>                # 迁移结果打印到 stdout（不落盘）
    python3 migrate_keys.py <bundle.json> --in-place     # 就地改写
    python3 migrate_keys.py <bundle.json> --check        # 只报告要改什么，不改、不打印包

规则（契约 §3）：
  - `2026FY` / `2026H1` / `2026Q3` → `FY2026` / `FY2026H1` / `FY2026Q3`；`meta.data_through`
    与 `meta.disclosures` 的键同步改；
  - 每个期间条目补 `period_end`：**只对日历财年**按名义期末补（Q1 03-31 / H1·Q2 06-30 /
    Q3 09-30 / FY·H2·Q4 12-31）。已有 `period_end` 的不动；
  - 非日历财年（`meta.fiscal_label` 存在且与 `meta.period_end` 推出的日历期间不符，或
    `meta.fiscal_year_end` 声明为 12-31 以外的月日）**拒绝自动迁移**：旧键是「日历标签」，
    直接加 FY 前缀会把苹果 FY2026Q1 写成 FY2026Q2 这种错标签，必须人工按 period_end 映射。
    退出码 2，并把需要人工确认的键与期末打印出来。
  - 其余字段一律不动（不改值、不改来源、不改 meta 其它键）。

退出码：0 无需迁移或迁移成功；1 `--check` 发现差异；2 拒绝迁移（非日历财年）；3 读入失败。
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bundle_io import canonical_period, period_key, period_parts, period_style  # noqa: E402

# 日历财年的名义期末（非日历财年不自动补——见 _non_calendar_reason）
NOMINAL_END = {"Q1": "03-31", "H1": "06-30", "Q2": "06-30", "Q3": "09-30",
               "FY": "12-31", "H2": "12-31", "Q4": "12-31"}
LABEL_RE = re.compile(r"^FY\s*(\d{4})(?:\s*(Q[1-4]|H[12]))?$")
# 期末月日 → 日历期间（用来判断 fiscal_label 是不是日历口径）
_MONTH_SUFFIX = {3: "Q1", 6: "H1", 9: "Q3", 12: "FY"}


def _non_calendar_reason(meta):
    """非日历财年的判定：返回原因串（拒绝自动迁移），日历财年返回 None。"""
    fye = meta.get("fiscal_year_end")
    if isinstance(fye, str) and fye.strip() and fye.strip() != "12-31":
        return f"meta.fiscal_year_end={fye}"
    if meta.get("fiscal_calendar") == "52_53_week":
        return "meta.fiscal_calendar=52_53_week"
    label = meta.get("fiscal_label")
    end = meta.get("period_end")
    if not isinstance(label, str) or not isinstance(end, str):
        return None
    m = LABEL_RE.match(label.strip())
    e = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", end)
    if not m or not e:
        return None
    label_suffix = m.group(2) or "FY"
    month = int(e.group(2))
    cal_suffix = _MONTH_SUFFIX.get(month)
    # 标签期间与期末月份口径不一致（苹果 FY2026 Q3 期末 2026-06-27）⇒ 非日历财年
    if cal_suffix is None:
        return f"meta.period_end={end} 不是月末"
    same_order = (cal_suffix == "H1" and label_suffix in ("H1", "Q2")) or \
                 (cal_suffix == "FY" and label_suffix in ("FY", "H2", "Q4")) or \
                 (cal_suffix == label_suffix)
    if not same_order:
        return f"meta.fiscal_label={label!r} 与 meta.period_end={end} 不是同一日历期间"
    return None


def _migrate_block(cells, where, changes):
    """一个 {期间: 单元格} 块 → 迁移后的新块（保序）。"""
    out = {}
    for period, cell in cells.items():
        parts = period_parts(period)
        if not parts:
            out[period] = cell          # 非法键原样留（校验器会报）
            changes.append((f"{where}.{period}", period, None, "非法期间键，原样保留"))
            continue
        year, suffix, style = parts
        new_key = period_key(year, suffix)
        cell = dict(cell) if isinstance(cell, dict) else cell
        note = ""
        if isinstance(cell, dict) and not cell.get("period_end"):
            cell["period_end"] = f"{year}-{NOMINAL_END[suffix]}"
            note = f"补 period_end={cell['period_end']}"
        if new_key in out:
            raise ValueError(f"{where}: 迁移后键冲突 {period} → {new_key}（包内已有该键，先人工合并）")
        out[new_key] = cell
        if style == "legacy":
            changes.append((f"{where}.{period}", period, new_key, note))
        elif note:
            changes.append((f"{where}.{period}", period, new_key, note))
    return out


def migrate(bundle):
    """返回 (新包, 变更列表)。变更条目 = (位置, 旧键, 新键|None, 说明)。"""
    changes = []
    out = json.loads(json.dumps(bundle))   # 深拷贝，保序
    for name, f in (out.get("fields") or {}).items():
        if not isinstance(f, dict):
            continue
        for block in ("values", "single_quarter"):
            cells = f.get(block)
            if isinstance(cells, dict):
                f[block] = _migrate_block(cells, f"fields.{name}.{block}", changes)
    meta = out.get("meta") or {}
    if period_style(meta.get("data_through")) == "legacy":
        old = meta["data_through"]
        meta["data_through"] = canonical_period(old)
        changes.append(("meta.data_through", old, meta["data_through"], ""))
    disc = meta.get("disclosures")
    if isinstance(disc, dict):
        new_disc = {}
        for period, disclosed in disc.items():
            if period_style(period) == "legacy":
                new_key = canonical_period(period)
                if new_key in new_disc:
                    raise ValueError(f"meta.disclosures: 迁移后键冲突 {period} → {new_key}")
                new_disc[new_key] = disclosed
                changes.append((f"meta.disclosures.{period}", period, new_key, ""))
            else:
                new_disc[period] = disclosed
        meta["disclosures"] = new_disc
    return out, changes


def _keys_needing_manual_review(bundle):
    """非日历财年：列出每个旧键 + 包内已知期末（或未知），供人工按 period_end 映射。"""
    rows = []
    for name, f in (bundle.get("fields") or {}).items():
        if not isinstance(f, dict):
            continue
        for block in ("values", "single_quarter"):
            block_cells = f.get(block)
            cells = block_cells if isinstance(block_cells, dict) else {}
            for period, cell in cells.items():
                if period_style(period) == "legacy":
                    pe = cell.get("period_end") if isinstance(cell, dict) else None
                    rows.append((f"fields.{name}.{block}.{period}", pe or "未知（需按原文期末补）"))
    meta = bundle.get("meta") or {}
    for key in ("data_through",):
        if period_style(meta.get(key)) == "legacy":
            rows.append((f"meta.{key}", meta.get("period_end") or "未知"))
    disc = meta.get("disclosures")
    if isinstance(disc, dict):
        for period in disc:
            if period_style(period) == "legacy":
                rows.append((f"meta.disclosures.{period}", disc[period]))
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bundle")
    ap.add_argument("--in-place", action="store_true", help="就地改写文件")
    ap.add_argument("--check", action="store_true", help="只报告需要迁移什么，不改文件、不打印包")
    a = ap.parse_args()
    try:
        bundle = json.loads(Path(a.bundle).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        print(f"读入失败: {e}", file=sys.stderr)
        return 3
    meta = bundle.get("meta") or {}
    reason = _non_calendar_reason(meta)
    if reason:
        print(f"拒绝自动迁移：{a.bundle}", file=sys.stderr)
        print(f"  原因：{reason}", file=sys.stderr)
        print(f"  实际财年：fiscal_label={meta.get('fiscal_label')!r} "
              f"period_end={meta.get('period_end')!r} fiscal_year_end={meta.get('fiscal_year_end')!r}",
              file=sys.stderr)
        print("  旧键是「日历标签」，加 FY 前缀会把财年标签写错；需要人工按 period_end 映射的键：",
              file=sys.stderr)
        for where, pe in _keys_needing_manual_review(bundle):
            print(f"    - {where}  期末={pe}", file=sys.stderr)
        return 2
    try:
        new, changes = migrate(bundle)
    except ValueError as e:
        print(f"迁移中止：{e}", file=sys.stderr)
        return 2
    renamed = [c for c in changes if c[2] and c[1] != c[2]]
    filled = [c for c in changes if c[3].startswith("补 period_end")]
    if a.check:
        if not changes:
            print(f"{a.bundle}: 已是财年键，无需迁移")
            return 0
        print(f"{a.bundle}: 需要迁移 {len(renamed)} 个键、补 {len(filled)} 个 period_end")
        for where, old, new_key, note in changes:
            print(f"  {where}: {old} → {new_key or '-'}" + (f"（{note}）" if note else ""))
        return 1
    if a.in_place:
        Path(a.bundle).write_text(json.dumps(new, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"{a.bundle}: 已就地迁移（{len(renamed)} 键改名 / {len(filled)} 处补 period_end）", file=sys.stderr)
        return 0
    sys.stdout.write(json.dumps(new, ensure_ascii=False, indent=1) + "\n")
    print(f"{a.bundle}: 迁移结果已打印到 stdout（{len(renamed)} 键改名 / {len(filled)} 处补 period_end）",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
