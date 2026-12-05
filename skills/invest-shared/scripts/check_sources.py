#!/usr/bin/env python3
"""溯源锚校验器（只读、独立于 validate_bundle）。契约见 ../data-bundle.md §4。

用法:
    python3 scripts/check_sources.py <bundle.json> --root <材料根目录> [--tolerance 2] [--limit N] [-v]

做三件事（只对 tier == L1 的条目）:
  1. 定位 `file`：先相对 `--root` 解析，找不到就逐级向上找祖先目录（老包常把
     `ir-materials/<code>/...` 整段写进 `file`，而 `--root` 已经指向该目录）；
  2. `quote` 双匹配：在 `line` 前后 ±tolerance 行内找该片段（NFKC + 去空白 +
     大小写不敏感）。找不到 → MISMATCH，并打印命中行的实际内容；
  3. `column` 提示：该行出现 ≥2 个数字时，`cur` 应命中第一个、`prev` 第二个
     （按常见版式「左本期右上期」；数字按 千分位/万元/百万元 等常见量级放宽比对）。
     对不上只报 COLUMN_UNSURE，不判错。

另外两类非致命提示：
  - `file` 名含 `_derived` 却没写 `render_of` → WARN；
  - `quote` 短于 6 字符（契约 §4）→ WARN。

输出汇总：OK / MISMATCH / COLUMN_UNSURE / SKIP （附 MISSING_FILE / WARN 计数），
**exit 1 当且仅当存在 MISMATCH**。MISSING_FILE 只提示不改退出码：三份示例包用合成
路径（sz000000/...），把「文件找不到」判死会让示例包永久变红；真正的溯源责任由
生产者/业务侧决定（详见 contract-fix/C7-REPORT.md）。
"""
import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

_HERE = Path(__file__).resolve()
for _p in (_HERE.parent, _HERE.parents[1]):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
from bundle_io import metric_currency, scale_factor  # noqa: E402

try:  # 复用 invest-shared 的唯一文本归一（NFKC）；缺依赖时退回 unicodedata
    from textnorm import nfkc  # noqa: E402
except ImportError:  # pragma: no cover
    def nfkc(s):
        return unicodedata.normalize("NFKC", s)

OK = "OK"
MISMATCH = "MISMATCH"
COLUMN_UNSURE = "COLUMN_UNSURE"
SKIP = "SKIP"
MISSING_FILE = "MISSING_FILE"
WARN = "WARN"

_STATUSES = (OK, MISMATCH, COLUMN_UNSURE, SKIP, MISSING_FILE, WARN)
_COLUMN_VALUES = ("cur", "prev", "na")
# 数字：可选正负号/括号负数/千分位/小数；NFKC 已把全角数字转半角
_NUM_RE = re.compile(r"\(?-?\d[\d,]*(?:\.\d+)?\)?")
_WS_RE = re.compile(r"\s+")
# quote 少于 6 字符视为无效锚（契约 §4）
MIN_QUOTE_LEN = 6


class Result:
    def __init__(self, loc, status, detail=""):
        self.loc = loc
        self.status = status
        self.detail = detail

    def __repr__(self):  # pragma: no cover - 调试用
        return f"Result({self.loc!r}, {self.status!r})"


class Report:
    def __init__(self, results=()):
        self.results = list(results)

    def add(self, loc, status, detail=""):
        r = Result(loc, status, detail)
        self.results.append(r)
        return r

    def count(self, status):
        return sum(1 for r in self.results if r.status == status)

    @property
    def exit_code(self):
        return 1 if self.count(MISMATCH) else 0

    def summary(self):
        parts = [f"{s} {self.count(s)}" for s in (OK, MISMATCH, COLUMN_UNSURE, SKIP)]
        extra = [f"{s} {self.count(s)}" for s in (MISSING_FILE, WARN)]
        return f"{' / '.join(parts)}（共 {len(self.results)} 条；{' / '.join(extra)}）"


def _norm(text):
    """比对用归一：NFKC（全半角/兼容字符）+ 去全部空白 + 大小写不敏感。"""
    return _WS_RE.sub("", nfkc(str(text))).casefold()


def _numbers(line):
    """抽出该行的数字（去千分位、括号负数已还原）。仅用于 column 提示。

    注意：这里**不能**去掉空白——`1,234.50 1,100.00` 去空白后会粘成
    `1,234.501,100.00`，数字就抽错了。只做 NFKC（全角数字/逗号转半角）。
    """
    out = []
    for m in _NUM_RE.finditer(nfkc(str(line))):
        tok = m.group(0)
        neg = tok.startswith("(") and tok.endswith(")")
        try:
            v = float(tok.strip("()").replace(",", ""))
        except ValueError:  # pragma: no cover - 正则已保证可解析
            continue
        out.append(-v if neg else v)
    return out


def _resolve_file(root, rel):
    """把 source.file 解析成真实文件；`..` 一律拒绝（不许穿出材料根目录）。"""
    p = Path(rel)
    if ".." in p.parts:
        return None
    if p.is_absolute():
        return p if p.is_file() else None
    cur = Path(root).resolve()
    for _ in range(4):  # 自身 + 最多三层祖先
        cand = cur / p
        if cand.is_file():
            return cand
        if cur.parent == cur:
            break
        cur = cur.parent
    return None


def _fmt(n):
    """报错里打印数字用千分位，别把 64,467,425,981.95 显示成 6.44674e+10。"""
    return f"{n:,.2f}"


def _value_matches(value, n, unit, currency):
    """单元格值（按 unit 缩放）是否等于该行某个数字（容忍万元/百万元等常见量级差）。

    相对容差取 0.01%（1e-4）：包里一般保留 2 位小数，舍入误差相对值远小于此；
    而「本期 vs 上期」两列常常只差 0.2%，容差放到 0.5% 就会把两列混为一谈。
    """
    try:
        k = scale_factor(unit or "", currency)
    except (ValueError, KeyError):
        k = 1.0
    for text_scale in (1.0, 1e3, 1e4, 1e6, 1e8):
        cand = float(value) * k / text_scale
        if abs(cand - n) <= max(1e-4 * abs(n), 0.5):
            return True
    return False


def _iter_sources(bundle):
    """产出 (loc, source, cell_value, unit, currency)。

    fields.*.values.* / fields.*.single_quarter.* 按文件顺序，随后 market_series.*。
    market_series 的 source 是 metric 级，没有单元格值（cell_value=None）。
    """
    meta = bundle.get("meta") or {}
    currency = meta.get("currency")
    for field, spec in (bundle.get("fields") or {}).items():
        if not isinstance(spec, dict):
            continue
        unit = spec.get("unit")
        for block in ("values", "single_quarter"):
            cells = spec.get(block)
            if not isinstance(cells, dict):
                continue
            for period, cell in cells.items():
                if not isinstance(cell, dict):
                    continue
                src = cell.get("source")
                if not isinstance(src, dict):
                    continue
                yield f"fields.{field}.{block}.{period}", src, cell.get("value"), unit, currency
    for metric, m in (bundle.get("market_series") or {}).items():
        if not isinstance(m, dict):
            continue
        src = m.get("source")
        if not isinstance(src, dict):
            continue
        yield f"market_series.{metric}", src, None, m.get("unit"), metric_currency(meta, m)


def check_bundle(bundle, root, tolerance=2, limit=None):
    """对已载入的 bundle 跑一遍溯源检查，返回 Report（不抛异常、不改 bundle）。"""
    report = Report()
    cache = {}  # resolved_path -> [lines]
    examined = 0
    for loc, src, value, unit, currency in _iter_sources(bundle):
        if limit is not None and examined >= limit:
            break
        examined += 1
        tier = src.get("tier")
        if tier != "L1":
            report.add(loc, SKIP, f"tier={tier!r} 非 L1，跳过")
            continue
        rel = src.get("file")
        quote = src.get("quote")
        column = src.get("column")
        line = src.get("line")

        if isinstance(quote, str) and 0 < len(quote.strip()) < MIN_QUOTE_LEN:
            report.add(loc, WARN, f"quote 短于 {MIN_QUOTE_LEN} 字符：{quote!r}")
        if isinstance(rel, str) and "_derived" in Path(rel).stem.lower() and not src.get("render_of"):
            report.add(loc, WARN, f"file {rel!r} 像渲染/派生本（名字含 _derived）但缺 render_of（契约 §4）")
        if column is not None and column not in _COLUMN_VALUES:
            report.add(loc, WARN, f"column 取值 {column!r} 不在 cur/prev/na 内（契约 §4）")

        path = _resolve_file(root, rel) if isinstance(rel, str) and rel else None
        if path is None:
            report.add(loc, MISSING_FILE, f"找不到 file {rel!r}（--root {root} 及其祖先）")
            continue
        lines = cache.get(path)
        if lines is None:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            cache[path] = lines

        if not isinstance(line, int) or isinstance(line, bool) or line < 1:
            report.add(loc, MISMATCH, f"line {line!r} 不是正整数，无法定位")
            continue
        if line > len(lines):
            report.add(loc, MISMATCH, f"line {line} 超出文件行数 {len(lines)}（{path.name}）")
            continue
        actual = lines[line - 1]

        has_quote = isinstance(quote, str) and quote.strip()
        if not has_quote:
            report.add(loc, SKIP, "无 quote，跳过原文比对")
            continue

        needle = _norm(quote)
        lo = max(1, line - tolerance)
        hi = min(len(lines), line + tolerance)
        hit_line = None
        for ln in range(lo, hi + 1):
            if needle in _norm(lines[ln - 1]):
                hit_line = ln
                break
        if hit_line is None:
            snippet = actual.strip()
            if len(snippet) > 240:
                snippet = snippet[:240] + "…"
            report.add(
                loc,
                MISMATCH,
                f"L{line} ±{tolerance} 行内找不到 quote {quote!r}；该行实际：{snippet!r}",
            )
            continue

        status, detail = OK, f"quote 命中 L{hit_line}"
        if column in ("cur", "prev"):
            nums = _numbers(lines[hit_line - 1])
            if len(nums) < 2:
                status = COLUMN_UNSURE
                detail += f"；该行只有 {len(nums)} 个数字，无法区分本期/上期"
            else:
                idx = 0 if column == "cur" else 1
                if value is None or _value_matches(value, nums[idx], unit, currency):
                    detail += f"；column={column} 命中第 {idx + 1} 个数字 {_fmt(nums[idx])}"
                else:
                    status = COLUMN_UNSURE
                    shown = ", ".join(_fmt(n) for n in nums[:4])
                    detail += (
                        f"；column={column} 期望第 {idx + 1} 个数字 {_fmt(nums[idx])}，"
                        f"但单元格值 {value!r} 对不上（该行数字：{shown}）"
                    )
        report.add(loc, status, detail)
    return report


def _print_report(report, verbose=False, bundle_path=None, root=None, stream=None):
    stream = sys.stdout if stream is None else stream
    if bundle_path is not None:
        print(f"bundle: {bundle_path}", file=stream)
    if root is not None:
        print(f"root:   {root}", file=stream)
    for r in report.results:
        if r.status in (OK, SKIP) and not verbose:
            continue
        print(f"{r.status:14s} {r.loc}: {r.detail}", file=stream)
    print(f"汇总：{report.summary()}", file=stream)


def main(argv=None):
    ap = argparse.ArgumentParser(description="数据包溯源锚校验（只读，契约 §4）")
    ap.add_argument("bundle", help="bundle.json 路径")
    ap.add_argument("--root", required=True, help="材料根目录（source.file 相对它解析）")
    ap.add_argument("--tolerance", type=int, default=2, help="quote 行号容差（默认 2 行）")
    ap.add_argument("--limit", type=int, default=None, help="最多检查多少条 source（默认全部）")
    ap.add_argument("-v", "--verbose", action="store_true", help="逐条打印（含 OK/SKIP）")
    args = ap.parse_args(argv)

    path = Path(args.bundle)
    try:
        bundle = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"读不了 {path}: {exc}", file=sys.stderr)
        return 2
    report = check_bundle(bundle, args.root, tolerance=args.tolerance, limit=args.limit)
    _print_report(report, bundle_path=path, root=args.root, verbose=args.verbose)
    return report.exit_code


if __name__ == "__main__":
    sys.exit(main())
