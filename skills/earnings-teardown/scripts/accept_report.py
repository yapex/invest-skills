#!/usr/bin/env python3
"""拆解报告验收（本机执行器）：机械断言 + 禁词扫描 + 勘查记录块检查，逐条给 PASS/FAIL/SKIP。

断言本体只有一份，住在同目录 `report_assertions.py`；本文件是薄壳：
读文件 → 调 assertions → 打印 → 退出码，另负责本机才有的 ACCEPT 落盘 / 侧车 JSON / 转写根目录默认值。

用法：
    python3 accept_report.py --md 报告.md [--out ACCEPT.md] \
        [--charts CHARTS-XX.md] [--skip-fieldwork] [--skip-h8] [--transcripts-dir DIR] [--metrics-json 报告.accept.json]

硬断言 H1-H8 不受 --skip-fieldwork 影响；新稿检查 F1-F3 在 --skip-fieldwork 时
状态一律 SKIP。任一 FAIL 退出码 1；--out 时无论 PASS/FAIL 都写 ACCEPT 文件。

H8（转写留档，默认强制）：报告含 `[call ` 标记（引用电话会）时，该期间必须存在**主稿**转写，
且主稿头部（前 12 行：无围栏 `Key: Value` 或 `---` YAML Frontmatter 均可）四项齐全：来源 / URL / 拉取日 / 层级。
标记内未带期间（`[call Q&A 第三问]` / `[call L155]`——转写无 mm:ss 时间戳时按 SKILL §7.7② 的
「节名」写法，两种写法二选一）→ **期间回落到报告期**，并在说明里注明「H8 期间取报告期（标记未带期间）」。
主稿 = 文件名恰为 `{YYYYQn|YYYYHn|YYYYFY}_transcript.md` 或 `..._transcript_L1.md`（官方一手转写，
同期两者并存时 `_L1` 优先）；带 `_src2` / `_src3` / `_summary` / `_zh` / `_ir` 等后缀的一律算辅助源，
**辅助源头部齐全不能替代主稿**。
三类 FAIL 分别报：缺主稿（仅有辅助源）/ 主稿文件不存在（该期无任何文件）/
主稿头字段不全（列出缺哪几项）。无 `[call ` 标记 → SKIP。
转写根目录默认 <报告同目录>/transcripts/，可用 --transcripts-dir 覆盖；两级查找：
  ① 优先扁平目录：root 下直接有 `*_transcript*.md`（即 <transcripts_dir>/{期间}_transcript.md）→ 以 root 本身检查；
  ② 否则回退子目录：root/<公司目录>/{期间}_transcript.md（多公司总库布局，公司目录按正文引用定位）；
    公司目录自身没有转写文件时再回落 root/<公司目录>/transcripts/（ir-materials 嵌套布局）。
--skip-h8：显式人工跳过，H8 标 SKIP 且说明以「(manual override)」开头，绝不标 PASS。

--metrics-json（可选）：把本次验收结果写成侧车 JSON，供
  record_audit_metrics.py --accept-json 直接读取，省掉手填 L0 计数：
  {"report": <绝对路径>, "l0_pass": n, "l0_fail": n, "exit": 0|1,
   "skill_version": "...", "timestamp": "..."}
  不传则不写任何文件，stdout / 退出码 / ACCEPT 文件内容与不传时逐字一致。
  传了但写不成功 → stderr 报错、退出码 1（不让记账悄悄缺档）。
"""
import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

# 以脚本方式直接运行与被 pytest 导入都要能找到同目录的 _transcript_util / report_assertions
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from report_assertions import check  # noqa: E402
# 历史调用方与测试从本模块 import 这些 helper；判据实现只在 report_assertions 一份，这里只做转发。
from report_assertions import (  # noqa: E402,F401
    BARE_Q_RE,
    CALL_RE,
    DEFAULT_TRANSCRIPTS_DIRNAME,
    EXEMPT_MARKS,
    FALSIFY_KEYS,
    FIELDWORK_SECTIONS,
    FORBIDDEN_RE,
    HEADING2_RE,
    SEP_ROW_RE,
    _call_marks_without_period,
    _call_periods,
    _check_transcript_archive,
    _company_dir,
    _falsify_section,
    _report_period,
    _section,
    _table_data_rows,
    _transcript_header_missing,
    check_f1,
    check_f2,
    check_f3,
    check_h1,
    check_h2,
    check_h3,
    check_h4,
    check_h5,
    check_h6,
    check_h7,
    check_h8,
)

SKILL_DIR = Path(__file__).resolve().parents[1]


def check_report(md_text, charts_exists, skip_fieldwork=False, md_path=None, transcripts_dir=None,
                 skip_h8=False):
    """兼容旧调用：返回 [(状态, 编号, 说明)]，状态 ∈ PASS/FAIL/SKIP。

    判据全部在 report_assertions.check（返回 [(编号, 状态, 说明)]）；本函数只调序，
    保留旧元组顺序以免打断历史调用方与测试。
    """
    return [(st, code, desc) for code, st, desc in check(
        md_text, charts_exists, skip_fieldwork=skip_fieldwork, md_path=md_path,
        transcripts_dir=transcripts_dir, skip_h8=skip_h8)]


def read_version():
    """从 SKILL.md frontmatter 读 version 字段。"""
    m = re.search(r"^version:\s*(\S+)", (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else "unknown"


def write_metrics_json(path, report_path, npass, nfail, code, version):
    """写 L0 侧车 JSON：给 record_audit_metrics.py --accept-json 吃。"""
    dst = Path(path).expanduser()
    dst.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "report": str(report_path),
        "l0_pass": npass,
        "l0_fail": nfail,
        "exit": code,
        "skill_version": version,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
    }
    dst.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description="拆解报告机械验收（断言 + 禁词 + 勘查记录）")
    ap.add_argument("--md", required=True, help="待验收的报告 md")
    ap.add_argument("--out", help="ACCEPT 文件路径（PASS/FAIL 都写）")
    ap.add_argument("--charts", help="配图评审清单路径（缺省时在 md 同目录 glob CHARTS-*.md）")
    ap.add_argument("--skip-fieldwork", action="store_true", help="F1-F3 一律 SKIP")
    ap.add_argument("--metrics-json", dest="metrics_json",
                    help="把 L0 结果写成侧车 JSON（给 record_audit_metrics.py --accept-json 吃）")
    ap.add_argument("--transcripts-dir", default=None,
                    help="电话会转写根目录（H8 用；默认 <报告同目录>/transcripts，扁平 {期间}_transcript.md 优先、回退 <公司>/ 子目录）")
    ap.add_argument("--skip-h8", action="store_true",
                    help="人工跳过 H8 转写留档检查（结果标 SKIP manual override，不会标 PASS）")
    a = ap.parse_args()

    md = Path(a.md).expanduser().resolve()
    md_text = md.read_text(encoding="utf-8")

    if a.charts:
        c = Path(a.charts).expanduser()
        charts_exists = c.is_file() and c.stat().st_size > 0
    else:
        charts_exists = any(f.is_file() and f.stat().st_size > 0
                            for f in md.parent.glob("CHARTS-*.md"))

    results = check_report(md_text, charts_exists, skip_fieldwork=a.skip_fieldwork,
                           md_path=md, transcripts_dir=a.transcripts_dir, skip_h8=a.skip_h8)
    out_lines = [f"{st}  {code} {desc}" for st, code, desc in results]
    npass = sum(1 for r in results if r[0] == "PASS")
    nfail = sum(1 for r in results if r[0] == "FAIL")
    nskip = sum(1 for r in results if r[0] == "SKIP")
    code = 1 if nfail else 0
    out_lines.append(f"SUMMARY: PASS={npass} FAIL={nfail} SKIP={nskip} exit={code}")
    print("\n".join(out_lines))

    if a.out:
        dst = Path(a.out).expanduser()
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text("\n".join([
            "ACCEPT 验收记录",
            f"时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            f"报告: {md}",
            f"SKILL version: {read_version()}",
            "",
            *out_lines,
        ]) + "\n", encoding="utf-8")

    if a.metrics_json:
        try:
            write_metrics_json(a.metrics_json, md, npass, nfail, code, read_version())
        except OSError as exc:
            print(f"错误：写侧车 JSON 失败（{a.metrics_json}）：{exc}", file=sys.stderr)
            sys.exit(1)

    sys.exit(code)


if __name__ == "__main__":
    main()
