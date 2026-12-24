"""earnings-teardown 脚本层全离线单测（2026-11-30）

覆盖：
- accept_report.py：H1-H8 / F1-F3，重点 H2 表格数据行计数、H8 半年报/年报期间与同行多 [call]、
  辅助源不能替代主稿；
- check_transcripts.py：复用 _transcript_util 后的 YYYYQn / YYYYHn / YYYYFY 扫描与 --require；
- calc_verify.py：除零不崩、分部加总核验、剔除明星子项剩余增速、数据包单季倒算与近 3 期序列；
- 固定 HTML 转换脚本与模板移除：已移除 `tools/build_report_html.py` 与各 skill 归档 HTML 模板，改为保留 Markdown 真源并允许 Agent 自主生成 HTML，由离线回归断言守门；
- check_paths.py：collect_paths 与当前 SKILL.md MISS=0；
- calc_verify.py --period / extract_period_inputs：直接读 examples/sample-bundle.json（零手抄），显式 CLI 参数优先；
- examples/sample-bundle.json：过 validate_bundle.py --requirements data-requirements.md（exit 0），删一个必需字段 → exit 1，累计序列单调；
- accept_report.py H8 升级（Gemini 三条）：默认 <报告同目录>/transcripts、扁平 → 公司子目录两级回退、--- Frontmatter、--skip-h8 → SKIP (manual override)。

所有用例只写 tmp_path，不访问网络、不读写真实转写目录。"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_DIR / "scripts"
ROOT = SKILL_DIR.parents[1]
SHARED_SCRIPTS = SKILL_DIR.parent / "invest-shared" / "scripts"
if str(SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SHARED_SCRIPTS))
from bundle_io import resolve_period  # noqa: E402


def load(name):
    """按文件路径加载脚本模块；同时把 scripts/ 放进 sys.path 以支持 _transcript_util。"""
    if str(SCRIPTS) not in sys.path:
        sys.path.insert(0, str(SCRIPTS))
    path = SCRIPTS / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"et_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


# ---------------------------------------------------------------- 公共夹具

TRANSCRIPT_HEADER = {
    "来源": "来源: Yahoo Finance",
    "URL": "URL: https://example.com/call",
    "拉取日": "拉取日: 2026-11-30",
    "层级": "层级: L1.5",
}


def write_transcript(dirpath, name, missing=()):
    dirpath.mkdir(parents=True, exist_ok=True)
    body = ["# 电话会转写"]
    for key, line in TRANSCRIPT_HEADER.items():
        if key not in missing:
            body.append(line)
    body += ["", "Q&A", "管理层：收入增长。"]
    (dirpath / name).write_text("\n".join(body), encoding="utf-8")


def write_frontmatter_transcript(dirpath, name, missing=()):
    """--- YAML Frontmatter 头部（四项必填同上），正文从围栏后开始。"""
    dirpath.mkdir(parents=True, exist_ok=True)
    lines = ["---", "title: 2026Q3 业绩会"]
    for key, line in TRANSCRIPT_HEADER.items():
        if key not in missing:
            lines.append(line)
    lines += ["---", "", "Q&A", "管理层：收入增长。"]
    (dirpath / name).write_text("\n".join(lines), encoding="utf-8")


def make_report(
    *,
    period="2026Q3",
    judgments=3,
    quant_judgments=True,
    falsify_rows=3,
    quant_falsify=True,
    falsify_time=True,
    calls=(),
    company="00700",
    include_conclusion=True,
    conclusion_first=True,
    forbidden=None,
    sec5_extra="",
    single_quarter=True,
    cum_yoy=True,
    ttm=True,
    quality_dims=2,
    primary_source=True,
    silence_section=True,
    silence_lazy=False,
    sec6_py=True,
    sec6_ledger=True,
    fieldwork=False,
):
    """拼一份最小可验收 7 节报告；各参数用于定点制造 FAIL。

    sec6_py：第六节带 `.py` 自算留痕（local 模式 F3 认这个）；sec6_ledger：第六节带手算台账
    正证据（cloud 模式 F3 认这个）。两者都给 = 本机与云端同时可验收的真实稿形状。
    """
    lines = [f"# 测试公司 {period} 财报拆解", ""]

    concl = [
        "## 结论",
        f"**判断：一般，{'收入同比 +12.0%' if cum_yoy else '规模平稳'}、{'单季毛利率 38.00%' if single_quarter else '毛利率稳定'}。**",
        "",
    ]
    for i in range(judgments):
        if quant_judgments:
            concl.append(f"{i + 1}. **判断{i + 1}表现稳健。** 支撑指标 +{i + 1}.5%，占比 {30 + i}%。")
        else:
            concl.append(f"{i + 1}. **判断{i + 1}表现稳健。** 经营趋势延续且保持稳定。")
    concl += ["", "本季最大的未答之问：成本拆项构成（需等明年年度披露核销）", ""]

    sec1 = ["## 一、基本盘与经营质量：核心业务稳健", "**判断：一般——基本盘稳定。**", ""]
    if cum_yoy:
        sec1 += ["前三季累计营业收入 100.00 亿（同比 +2.0%），营业成本 62.00 亿。"]
    if ttm:
        sec1 += ["近 4 季滚动（TTM）营业收入 132.00 亿，对照 FY2025 年报 120.00 亿。" if cum_yoy else "近 4 季滚动（TTM）营业收入 132.00 亿。"]
    if single_quarter:
        sec1 += ["单季营业收入 33.00 亿（环比 +1.5%），单季毛利率 36.36%。"]
    if primary_source:
        sec1 += ["据 2026 年三季报合并利润表及附注，主营收入保持稳健。"]
    if forbidden:
        sec1 += [forbidden]
    sec1 += [""]

    sec2 = ["## 二、盈利与现金质量：盈利承压", "**判断：一般——关注成本变化。**", ""]
    if quality_dims >= 1:
        sec2 += ["毛利率 38.00%（同比 -0.8pp）。" if cum_yoy else "毛利率 38.00%。"]
    if quality_dims >= 2:
        sec2 += ["核心利润 21.50 亿（核心利润率 21.50%）。"]
    if quality_dims >= 3:
        sec2 += ["经营现金流 12.00 亿（收现比 1.05）。"]
    if quality_dims >= 4:
        sec2 += ["自由现金流 10.00 亿（资本开支 2.00 亿）。"]
    sec2 += [""]

    if include_conclusion:
        lines += (concl + sec1 + sec2) if conclusion_first else (sec1 + concl + sec2)
    else:
        lines += sec1 + sec2

    lines += ["## 五、证伪条件、沉默登记与下期跟踪", ""]
    lines += ["### 5.1 判断—证伪对照表", "", "| 判断 | 量化作废条件 | 观察时点 |", "|---|---|---|"]
    when = "2026 年报" if falsify_time else "后续跟踪"
    for i in range(falsify_rows):
        cond = f"毛利率连续两季低于 {35 - i}.0% 且销量跌破 -5.0%" if quant_falsify else "若指标反转"
        lines.append(f"| 判断{i + 1} | {cond} | {when} |")
    lines += ["", sec5_extra, ""] if sec5_extra else [""]

    if silence_section:
        lines += ["### 5.2 沉默登记与未答之问", ""]
        if silence_lazy:
            lines += ["| 问题 | 原因 | 建议 |", "|---|---|---|", "| 成本拆项 | 数据不足 | 等年报 |", ""]
        else:
            lines += ["- 问了没答：本期无（已检索公开公告与电话会渠道；2026 年报复核）。", ""]

    if fieldwork:
        for name in ("报告期事件时间线", "反证搜索", "盲区三分清单", "配图评审清单"):
            lines += [f"### 勘查记录·{name}", "- 记录", ""]

    lines += ["## 六、资料链接与自算留痕", ""]
    if primary_source:
        lines += ["- 一手定位：2026 年三季报合并利润表及附注（L120）。"]
    if company:
        lines += [f"- 转写目录：transcripts/{company}/2026Q3_transcript.md"]
    if calls:
        lines += ["- 电话会定位：" + " ".join(calls)]
    if sec6_py:
        lines += ["- 自算：python3 scripts/calc_verify.py bundle.json --period 2026Q3"]
    if sec6_ledger:
        lines += ["- 手算台账：`references/rules-numeric.md` §2/§3/§4/§7（毛利率 = (100.00 - 62.00) / 100.00 = 38.00%）"]
    if primary_source or company or calls or sec6_py or sec6_ledger:
        lines += [""]
    return "\n".join(lines)


def run_check(md_text, tmp_path, charts=True, skip_fieldwork=False, md_name="测试_2026Q3_拆解.md",
              skip_h8=False, charts_optional=False):
    mod = load("accept_report")
    md = tmp_path / md_name
    md.write_text(md_text, encoding="utf-8")
    return mod.check_report(
        md_text, charts, skip_fieldwork=skip_fieldwork, md_path=md,
        transcripts_dir=str(tmp_path / "transcripts"), skip_h8=skip_h8,
        charts_optional=charts_optional,
    )


def status(results, code):
    return next(st for st, c, _ in results if c == code)


def desc(results, code):
    return next(d for _, c, d in results if c == code)


# ================================================================ accept_report / report_assertions
# ---- H1 结论前置 ----

def test_h1_pass(tmp_path):
    results = run_check(make_report(), tmp_path)
    assert status(results, "H1") == "PASS"


def test_h1_missing_conclusion(tmp_path):
    results = run_check(make_report(include_conclusion=False), tmp_path)
    assert status(results, "H1") == "FAIL"
    assert "缺少" in desc(results, "H1")


def test_h1_conclusion_not_first(tmp_path):
    results = run_check(make_report(conclusion_first=False), tmp_path)
    assert status(results, "H1") == "FAIL"


# ---- Q1 双尺度定量实质门（替代原机械 H2 六维 6 行表） ----

def test_q1_requires_single_quarter_and_cumulative_yoy_and_two_quality_dims(tmp_path):
    ok = run_check(make_report(), tmp_path)
    assert status(ok, "Q1") == "PASS"

    no_sq = run_check(make_report(single_quarter=False), tmp_path)
    assert status(no_sq, "Q1") == "FAIL" and "单季" in desc(no_sq, "Q1")

    no_cum = run_check(make_report(cum_yoy=False), tmp_path)
    assert status(no_cum, "Q1") == "FAIL" and ("累计" in desc(no_cum, "Q1") or "同比" in desc(no_cum, "Q1"))

    low_dims = run_check(make_report(quality_dims=1), tmp_path)
    assert status(low_dims, "Q1") == "FAIL" and "质量维度" in desc(low_dims, "Q1")


def test_q1_hk_quarter_without_ocf_passes_with_two_margin_profit_dims(tmp_path):
    """港股自愿季报无现金流表时，只要有单季+累计定量且含毛利率+核心利润/净利率（2 组）即 PASS。"""
    results = run_check(make_report(quality_dims=2), tmp_path)
    assert status(results, "Q1") == "PASS"


# ---- H3 / H4 ----

def test_h3_requires_three_judgments_and_quantified_support(tmp_path):
    too_few = run_check(make_report(judgments=2), tmp_path)
    assert status(too_few, "H3") == "FAIL"

    no_nums = run_check(make_report(judgments=3, quant_judgments=False), tmp_path)
    assert status(no_nums, "H3") == "FAIL" and "定量" in desc(no_nums, "H3")

    ok = run_check(make_report(judgments=3, quant_judgments=True), tmp_path)
    assert status(ok, "H3") == "PASS"


def test_h4_requires_unanswered_question(tmp_path):
    text = make_report().replace("本季最大的未答之问：成本拆项构成（需等明年年度披露核销）", "本季最大的问题：成本拆项构成")
    results = run_check(text, tmp_path)
    assert status(results, "H4") == "FAIL"


# ---- H5 去重与叙事纯洁门（合并原 H5+H6，精准拦截自我修正语不误杀正常中文） ----

def test_h5_rejects_repeated_score_table(tmp_path):
    results = run_check(make_report(sec5_extra="| 维度 | 评分 | 一句话依据 |"), tmp_path)
    assert status(results, "H5") == "FAIL"


def test_h5_pass_without_repeat(tmp_path):
    results = run_check(make_report(), tmp_path)
    assert status(results, "H5") == "PASS"


def test_h5_rejects_self_correction_and_allows_normal_business_terms(tmp_path):
    for bad in ("此前判断为增长。", "本期改判为一般。", "修正为下降趋势。"):
        results = run_check(make_report(forbidden=bad), tmp_path)
        assert status(results, "H5") == "FAIL", bad

    # 正常中文业务表述不得误杀；上期判据核销台账行豁免
    for benign in (
        "此前公司指引资本开支维持平稳。",
        "子公司借款协议变更为三年期。",
        "算力平台已升级为新一代架构。",
        "上期判据核销：MT-01 此前判断 ✓兑现。",
    ):
        results = run_check(make_report(forbidden=benign), tmp_path)
        assert status(results, "H5") == "PASS", f"误杀正常表述: {benign}"


# ---- H7 证伪闭环实质门 ----

def test_h7_falsify_rows_too_few(tmp_path):
    results = run_check(make_report(judgments=3, falsify_rows=2), tmp_path)
    assert status(results, "H7") == "FAIL"


def test_h7_rejects_vague_falsify_without_quant_threshold_or_time(tmp_path):
    vague = run_check(make_report(quant_falsify=False), tmp_path)
    assert status(vague, "H7") == "FAIL" and "量化阈值" in desc(vague, "H7")

    no_time = run_check(make_report(falsify_time=False), tmp_path)
    assert status(no_time, "H7") == "FAIL" and "时点" in desc(no_time, "H7")


def test_h7_supports_legacy_sec8_falsify_table(tmp_path):
    text = make_report().replace("## 五、证伪条件、沉默登记与下期跟踪", "## 八、判断与证伪条件").replace(
        "### 5.1 判断—证伪对照表", "### 8.3 判断—证伪对照表"
    )
    results = run_check(text, tmp_path)
    assert status(results, "H7") == "PASS"


# ---- Q2 一手溯源实质门 & Q3 沉默与未解闭环门 ----

def test_q2_primary_source_anchors(tmp_path):
    no_src = make_report(primary_source=False, company=None, calls=())
    r_bad = run_check(no_src, tmp_path)
    assert status(r_bad, "Q2") == "FAIL"

    # 行号锚点（置文末第六节）PASS
    r_line = run_check(no_src + "\n- 一手定位：合并利润表（L412）。\n", tmp_path)
    assert status(r_line, "Q2") == "PASS"

    # 财报载体 + 章节附注锚点 PASS
    r_sec = run_check(no_src.replace("营业成本 62.00 亿。", "营业成本 62.00 亿（见三季报利润表附注）。"), tmp_path)
    assert status(r_sec, "Q2") == "PASS"


def test_q3_silence_and_unanswered_closure(tmp_path):
    no_sil = run_check(make_report(silence_section=False), tmp_path)
    assert status(no_sil, "Q3") == "FAIL"

    lazy = run_check(make_report(silence_lazy=True), tmp_path)
    assert status(lazy, "Q3") == "FAIL" and "数据不足" in desc(lazy, "Q3")

    # ### 5.1 有表但 ### 5.2 只有表头没有实质行 → 绝不能借 5.1 蒙混过关
    empty_52 = make_report(silence_section=False).replace(
        "## 六、",
        "### 5.2 沉默登记与未答之问\n\n| 类别 | 内容 | 观察点 |\n|---|---|---|\n\n## 六、",
    )
    r_empty = run_check(empty_52, tmp_path)
    assert status(r_empty, "Q3") == "FAIL"


# ---- H8 转写留档 ----

def test_h8_skip_without_call_marks(tmp_path):
    results = run_check(make_report(), tmp_path)
    assert status(results, "H8") == "SKIP"


def test_h8_half_year_main_transcript_passes(tmp_path):
    tdir = tmp_path / "transcripts" / "00700"
    write_transcript(tdir, "2026H1_transcript.md")
    results = run_check(
        make_report(period="2026H1", calls=["[call 2026H1 00:12]"]),
        tmp_path, md_name="测试_2026H1_拆解.md",
    )
    assert status(results, "H8") == "PASS", desc(results, "H8")


def test_h8_annual_main_transcript_passes(tmp_path):
    tdir = tmp_path / "transcripts" / "00700"
    write_transcript(tdir, "2025FY_transcript.md")
    results = run_check(
        make_report(period="2025FY", calls=["[call 2025FY 00:05]"]),
        tmp_path, md_name="测试_2025FY_拆解.md",
    )
    assert status(results, "H8") == "PASS", desc(results, "H8")


def test_h8_two_calls_on_same_line_both_detected(tmp_path):
    mod = load("accept_report")
    n, periods = mod._call_periods(
        "同期两次引用：[call 2026Q2 01:00] 与 [call 2026Q3 02:00]", "2026Q3"
    )
    assert n == 2
    assert periods == {"2026Q2", "2026Q3"}


def test_h8_two_calls_same_line_end_to_end(tmp_path):
    tdir = tmp_path / "transcripts" / "00700"
    write_transcript(tdir, "2026Q2_transcript.md")
    write_transcript(tdir, "2026Q3_transcript.md")
    results = run_check(
        make_report(calls=["[call 2026Q2 01:00] [call 2026Q3 02:00]"]), tmp_path
    )
    assert status(results, "H8") == "PASS", desc(results, "H8")


def test_h8_auxiliary_source_cannot_replace_main(tmp_path):
    tdir = tmp_path / "transcripts" / "00700"
    write_transcript(tdir, "2026Q3_transcript_src2.md")
    results = run_check(make_report(calls=["[call 2026Q3 00:12]"]), tmp_path)
    assert status(results, "H8") == "FAIL"
    assert "缺主稿" in desc(results, "H8")


def test_h8_no_file_at_all_fails(tmp_path):
    (tmp_path / "transcripts" / "00700").mkdir(parents=True)
    results = run_check(make_report(calls=["[call 2026Q3 00:12]"]), tmp_path)
    assert status(results, "H8") == "FAIL"
    assert "主稿文件不存在" in desc(results, "H8")


def test_h8_main_header_incomplete_fails(tmp_path):
    tdir = tmp_path / "transcripts" / "00700"
    write_transcript(tdir, "2026Q3_transcript.md", missing=("URL",))
    results = run_check(make_report(calls=["[call 2026Q3 00:12]"]), tmp_path)
    assert status(results, "H8") == "FAIL"
    assert "URL" in desc(results, "H8")


def test_h8_bare_quarter_falls_back_to_report_year(tmp_path):
    tdir = tmp_path / "transcripts" / "00700"
    write_transcript(tdir, "2026Q3_transcript.md")
    results = run_check(make_report(calls=["[call Q3 00:12]"]), tmp_path)
    assert status(results, "H8") == "PASS", desc(results, "H8")


# ---- H8 + [call] 二选一（契约 §7.7②：mm:ss 或 节名/行号）----

def test_call_periods_falls_back_to_report_period_when_mark_has_none():
    """标记内没期间（`[call L155]` / `[call Q&A 第三问]`）→ 取报告期；自带期间仍优先。"""
    mod = load("accept_report")
    n, periods = mod._call_periods("退款约 2pp（[call L155]）、内存（[call Q&A 第三问]）", "2026Q2")
    assert n == 2 and periods == {"2026Q2"}
    n2, periods2 = mod._call_periods("[call 2026Q2 L155] 与 [call L313]", "2026Q3")
    assert n2 == 2 and periods2 == {"2026Q2", "2026Q3"}  # 自带期间的不回落


def test_h8_mark_without_period_passes_and_says_fallback(tmp_path):
    """苹果稿的实际写法 `[call L155]`（无期间）→ H8 必须 PASS，并注明期间取报告期。"""
    tdir = tmp_path / "transcripts" / "00700"
    write_transcript(tdir, "2026Q3_transcript.md")
    results = run_check(make_report(calls=["毛利率抬升一半来自关税退款（[call L155]）"]), tmp_path)
    assert status(results, "H8") == "PASS", desc(results, "H8")
    assert "1 处标记未带期间" in desc(results, "H8"), desc(results, "H8")
    assert "H8 期间取报告期（标记未带期间）" in desc(results, "H8"), desc(results, "H8")


def test_h8_section_name_mark_passes(tmp_path):
    """`[call 节名]` 与 `[call mm:ss]` 二选一：节名写法同样 PASS。"""
    tdir = tmp_path / "transcripts" / "00700"
    write_transcript(tdir, "2026Q3_transcript.md")
    results = run_check(make_report(calls=["管理层称 2028 会更好（[call Q&A 第三问]）"]), tmp_path)
    assert status(results, "H8") == "PASS", desc(results, "H8")
    assert "2 处标记未带期间" not in desc(results, "H8")


def test_h8_mixed_marks_keep_explicit_period(tmp_path):
    """同稿混写：带期间的按自报期间查，不带期间的回落到报告期。"""
    tdir = tmp_path / "transcripts" / "00700"
    write_transcript(tdir, "2026Q2_transcript.md")
    write_transcript(tdir, "2026Q3_transcript.md")
    results = run_check(make_report(calls=["[call 2026Q2 L155] [call L313]"]), tmp_path)
    assert status(results, "H8") == "PASS", desc(results, "H8")
    assert "涉及期间 2026Q2、2026Q3" in desc(results, "H8"), desc(results, "H8")
    assert "1 处标记未带期间" in desc(results, "H8"), desc(results, "H8")


# ---- F2-F3（已废除机械 F1 隐藏勘查记录） ----

def test_no_hidden_fieldwork_blocks_required(tmp_path):
    """不写 4 块隐藏勘查记录注释也能全部 PASS，且返回列表不再含 F1。"""
    results = run_check(make_report(fieldwork=False), tmp_path, charts_optional=True)
    codes = [c for _, c, _ in results]
    assert "F1" not in codes
    assert all(st in ("PASS", "SKIP") for st, _, _ in results), results


def test_f2_optional_when_not_explicit_and_fails_when_explicit(tmp_path):
    res_opt = run_check(make_report(), tmp_path, charts=False, charts_optional=True)
    assert status(res_opt, "F2") == "SKIP"
    res_req = run_check(make_report(), tmp_path, charts=False, charts_optional=False)
    assert status(res_req, "F2") == "FAIL"


def test_f3_missing_calc_script(tmp_path):
    results = run_check(make_report(sec6_py=False), tmp_path)
    assert status(results, "F3") == "FAIL"


def test_skip_fieldwork_turns_f_checks_into_skip(tmp_path):
    results = run_check(make_report(fieldwork=False, sec6_py=False), tmp_path,
                        charts=False, skip_fieldwork=True)
    for code in ("F2", "F3"):
        assert status(results, code) == "SKIP"


def test_accept_report_runs_as_direct_script(tmp_path):
    """以脚本方式直接运行也要能找到 _transcript_util（sys.path 局部处理）。"""
    md = tmp_path / "测试_2026Q3_拆解.md"
    md.write_text(make_report(), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "accept_report.py"), "--md", str(md),
         "--skip-fieldwork", "--transcripts-dir", str(tmp_path / "transcripts")],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "SUMMARY:" in proc.stdout
    assert "H8" in proc.stdout


# ================================================================ _transcript_util
# ---- 期间归一 ----

def test_transcript_util_norm_period_variants():
    util = load("_transcript_util")
    assert util.norm_period("2026Q3") == "2026Q3"
    assert util.norm_period("2026q3") == "2026Q3"
    assert util.norm_period("2026h1") == "2026H1"
    assert util.norm_period("2026H2") == "2026H2"
    assert util.norm_period("2025fy") == "2025FY"
    assert util.norm_period("2025FY_transcript.md") == "2025FY"
    assert util.norm_period("没有期间") is None


def test_transcript_util_main_regex():
    util = load("_transcript_util")
    for name in (
        "2026Q3_transcript.md",
        "2026h1_transcript.md",
        "2025FY_transcript.md",
        "2017Q1_2017-01-31_transcript.md",
        "FY2017Q1_2017-01-31_transcript_L1.md",
    ):
        assert util.MAIN_TRANSCRIPT_RE.match(name), name
    for name in (
        "2026Q3_transcript_src2.md",
        "2026H1_summary.md",
        "2026Q3_transcript.md.bak",
        "2017Q1_2017-01-31_transcript_src2.md",
    ):
        assert not util.MAIN_TRANSCRIPT_RE.match(name), name


def test_transcript_util_frontmatter_block_and_twelve_lines():
    """Gemini H8 ②：纯标准库正则兼容 --- Frontmatter；扫描放宽到前 12 行；严禁 import yaml。"""
    util = load("_transcript_util")
    assert util.HEADER_MAX_LINES == 12
    src = (SCRIPTS / "_transcript_util.py").read_text(encoding="utf-8")
    assert not re.search(r"^\s*(?:import|from)\s+yaml\b", src, re.M)   # 严禁 import yaml
    fm = "\n".join(["---", "title: 2026Q3 业绩会", "来源: Yahoo Finance", "URL: https://example.com/call",
                      "拉取日: 2026-11-30", "层级: L1.5", "---", "", "Q&A"])
    assert util.header_missing_fields(fm) == []
    assert util.parse_header(fm) == ("L1.5", [])
    assert util.header_missing_fields(fm.replace("URL: https://example.com/call\n", "")) == ["URL"]
    # 围栏行不进头部：四项写在围栏外（正文里）不算
    body_only = "\n".join(["---", "---", "", "来源: x", "URL: https://e.x", "拉取日: 2026-11-30", "层级: L3"])
    assert util.header_missing_fields(body_only) == ["来源", "URL", "拉取日", "层级"]
    # 无围栏老格式不变：标题行后到首个空行
    plain = "# 电话会转写\n来源: Yahoo Finance\nURL: https://example.com/call\n拉取日: 2026-11-30\n层级: L3\n\n正文"
    assert util.parse_header(plain) == ("L3", [])


# ================================================================ check_transcripts
# ---- 复用 _transcript_util 后的期间扫描 ----

def test_check_transcripts_scans_quarter_half_and_annual(tmp_path):
    mod = load("check_transcripts")
    root = tmp_path / "transcripts"
    cdir = root / "00700"
    write_transcript(cdir, "2026Q3_transcript.md")
    write_transcript(cdir, "2026H1_transcript.md")
    write_transcript(cdir, "2025FY_transcript.md", missing=("URL",))
    rows, noncompliant, incomplete = mod.scan(root)
    periods = {r["period"] for r in rows}
    assert {"2026Q3", "2026H1", "2025FY"} <= periods
    assert not noncompliant
    assert any(i["period"] == "2025FY" and "URL" in i["missing"] for i in incomplete)


def test_check_transcripts_unparseable_filename(tmp_path):
    mod = load("check_transcripts")
    root = tmp_path / "transcripts"
    cdir = root / "00700"
    write_transcript(cdir, "随便一份_transcript.md")
    rows, noncompliant, _ = mod.scan(root)
    assert not rows
    assert noncompliant


def test_check_transcripts_require_reports_missing(tmp_path):
    mod = load("check_transcripts")
    root = tmp_path / "transcripts"
    cdir = root / "00700"
    write_transcript(cdir, "2026Q3_transcript.md")
    rows, _, _ = mod.scan(root)
    companies = mod.resolve_companies(root, "00700")
    missing = mod.check_require(rows, companies, ["2026Q3", "2026H1"])
    assert ("00700", "2026H1") in missing
    assert ("00700", "2026Q3") not in missing


def test_check_transcripts_dir_from_env(tmp_path, monkeypatch):
    """转写根目录不写死：TRANSCRIPTS_DIR > IR_MATERIALS；都未配置返回 None。"""
    mod = load("check_transcripts")
    monkeypatch.delenv("TRANSCRIPTS_DIR", raising=False)
    monkeypatch.delenv("IR_MATERIALS", raising=False)
    assert mod.default_transcripts_dir() is None
    monkeypatch.setenv("IR_MATERIALS", str(tmp_path / "archive"))
    assert mod.default_transcripts_dir() == tmp_path / "archive"
    monkeypatch.setenv("TRANSCRIPTS_DIR", str(tmp_path / "tx"))
    assert mod.default_transcripts_dir() == tmp_path / "tx"


def test_check_transcripts_requires_configured_dir(tmp_path):
    """无 --transcripts-dir 且无配置变量：exit 2 并点名配置口，不猜默认路径。"""
    env = {k: v for k, v in os.environ.items() if k not in ("TRANSCRIPTS_DIR", "IR_MATERIALS")}
    proc = subprocess.run([sys.executable, str(SCRIPTS / "check_transcripts.py")],
                          capture_output=True, text=True, env=env)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "--transcripts-dir" in proc.stderr and "TRANSCRIPTS_DIR" in proc.stderr


def test_check_transcripts_uses_configured_dir(tmp_path):
    """配置了 TRANSCRIPTS_DIR 就直接扫该目录（本地与云端同一开关）。"""
    root = tmp_path / "txenv" / "00700"
    write_transcript(root, "2026Q3_transcript.md")
    env = {k: v for k, v in os.environ.items() if k != "IR_MATERIALS"}
    env["TRANSCRIPTS_DIR"] = str(tmp_path / "txenv")
    proc = subprocess.run([sys.executable, str(SCRIPTS / "check_transcripts.py"), "--json"],
                          capture_output=True, text=True, env=env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "2026Q3" in proc.stdout and "00700" in proc.stdout


# ================================================================ calc_verify
# ---- 纯函数：除零与 truthiness ----

def test_safe_div_handles_zero_and_none():
    mod = load("calc_verify")
    assert mod.safe_div(1, 0) is None
    assert mod.safe_div(1, None) is None
    assert mod.safe_div(None, 2) is None
    assert mod.safe_div(10, 4) == 2.5


def test_gross_margin_keeps_cost_zero():
    mod = load("calc_verify")
    # cost == 0 不能被 truthiness 误跳过
    assert mod.calc_gross_margin(100, 0) == 100.0
    assert mod.calc_gross_margin(0, 50) is None
    assert mod.calc_gross_margin(None, 50) is None


def test_fcf_handles_negative_capex():
    mod = load("calc_verify")
    assert mod.calc_fcf(100, 40) == 60
    assert mod.calc_fcf(100, -40) == 60
    assert mod.calc_fcf(None, 40) is None


# ---- 分部：加总核验 + 剔除明星子项 ----

def test_segment_metrics_exact_values():
    mod = load("calc_verify")
    m = mod.calc_segment_metrics("A:300,400;B:200,210;C:300,290", 1000, 800)
    assert m["total_inc"] == 200
    assert m["sum_prev"] == 800
    assert m["sum_curr"] == 900
    assert m["sum_diff"] == -100
    assert m["sum_dev_pct"] == pytest.approx(-10.0)
    assert m["star_name"] == "A"
    assert m["star_inc"] == 100
    assert m["star_contrib_pct"] == pytest.approx(50.0)
    # (200 - 100) / (800 - 300) = 20%
    assert m["remaining_growth"] == pytest.approx(20.0)
    assert m["segments"][0]["yoy"] == pytest.approx(33.3333, rel=1e-4)


def test_segment_metrics_zero_denominators_do_not_crash():
    mod = load("calc_verify")
    m = mod.calc_segment_metrics("A:100,110;B:0,0", 100, 100)
    assert m["segments"][1]["yoy"] is None          # b == 0
    assert m["total_inc"] == 0
    assert m["segments"][0]["contrib"] is None       # total_inc == 0
    assert m["remaining_growth"] is None             # rev_prev - star_prev == 0


def test_segment_metrics_sum_deviation_threshold():
    mod = load("calc_verify")
    m = mod.calc_segment_metrics("A:100,100", 100, 90)
    assert m["sum_diff"] == 0
    assert m["sum_dev_pct"] == pytest.approx(0.0)


# ---- 数据包：单季倒算 ----

def _bundle(income=None, cashflow=None, balance=None):
    """用标准名构造最小数据包（单位：元）。income/cashflow = {期间: {标准名: 值}}。"""
    fields = {}
    for stmt, rows, cum in (("income", income, True), ("cashflow", cashflow, True), ("balance", balance, False)):
        for period, kv in (rows or {}).items():
            for name, v in kv.items():
                f = fields.setdefault(name, {"unit": "CNY", "cumulative": cum, "values": {}})
                f["values"][period] = {"value": v, "source": {"tier": "L2", "provider": "test"}}
    return {"schema_version": "1.0",
            "meta": {"company": "t", "code": "sh000001", "market": "cn", "currency": "CNY",
                     "data_through": "2026Q3", "as_of": "2026-12-01"},
            "fields": fields, "issues": []}


EXTRACT = _bundle(  # 名字沿用，内容已是数据包
    income={"2026Q1": {"total_revenue": 100.0, "operating_cost": 60.0, "parent_net_profit": 10.0},
            "2026H1": {"total_revenue": 250.0, "operating_cost": 150.0, "parent_net_profit": 30.0},
            "2026Q3": {"total_revenue": 420.0, "operating_cost": 250.0, "parent_net_profit": 55.0}},
    cashflow={"2026Q1": {"operating_cash_flow": 20.0, "capital_expenditure": -10.0},
              "2026H1": {"operating_cash_flow": 55.0, "capital_expenditure": -25.0},
              "2026Q3": {"operating_cash_flow": 100.0, "capital_expenditure": -40.0}},
)


def test_single_quarter_q3_derivation():
    mod = load("calc_verify")
    sq = mod.calc_single_quarter(EXTRACT)
    # 输出键统一是财年形式（契约 §3 C14：2026Q3 → FY2026Q3）
    assert sq["FY2026Q1"]["total_revenue"] == 100.0
    assert sq["FY2026Q2"]["total_revenue"] == 150.0      # H1 − Q1
    q3 = sq["FY2026Q3"]
    assert q3["total_revenue"] == 170.0                 # 420 - 250
    assert q3["operating_cost"] == 100.0                # 250 - 150
    assert q3["parent_net_profit"] == 25.0              # 55 - 30
    assert q3["operating_cash_flow"] == 45.0            # 100 - 55
    assert q3["capital_expenditure"] == -15.0           # -40 - (-25)
    assert q3["free_cash_flow"] == 30.0                 # 45 - abs(-15)
    assert q3["gross_margin"] == pytest.approx(41.1765, rel=1e-4)


def test_single_quarter_accepts_q2_and_fy_keys_and_units():
    mod = load("calc_verify")
    b = _bundle(income={"2026Q1": {"total_revenue": 1e8}, "2026Q2": {"total_revenue": 3e8}, "2026Q3": {"total_revenue": 6e8},
                        "2026FY": {"total_revenue": 10e8}})
    for f in b["fields"].values():                      # 换成百万元单位，验证自动换算
        f["unit"] = "CNY_mn"
        for v in f["values"].values(): v["value"] /= 1e6
    sq = mod.calc_single_quarter(b)
    assert sq["FY2026Q2"]["total_revenue"] == pytest.approx(2e8)
    assert sq["FY2026Q3"]["total_revenue"] == pytest.approx(3e8)
    assert sq["FY2026Q4"]["total_revenue"] == pytest.approx(4e8)   # FY − Q3


def test_single_quarter_missing_fields_do_not_crash():
    mod = load("calc_verify")
    data = _bundle(income={"2026H1": {"total_revenue": 250.0, "operating_cost": None, "parent_net_profit": 30.0},
                           "2026Q3": {"total_revenue": 420.0, "operating_cost": None, "parent_net_profit": 55.0}},
                  cashflow={"2026H1": {}, "2026Q3": {}})
    q3 = mod.calc_single_quarter(data)["FY2026Q3"]
    assert q3["total_revenue"] == 170.0
    assert q3["operating_cost"] is None
    assert q3["gross_margin"] is None
    assert q3["operating_cash_flow"] is None
    assert q3["free_cash_flow"] is None


# ---- CapEx 双口径：现金口径优先 / 回退计提口径要带标签 / 都缺 → N/A（不许当 0） ----

def _fcf_line(out, period="2026Q3"):
    return next(l for l in out.splitlines() if "fcf=" in l and period in l)


def test_fcf_prefers_cash_capex_and_carries_no_accrual_tag(capsys):
    mod = load("calc_verify")
    b = _bundle(cashflow={"2026H1": {"operating_cash_flow": 60e8, "capital_expenditure": 20e8,
                                     "capital_expenditure_accrual": 50e8},
                          "2026Q3": {"operating_cash_flow": 100e8, "capital_expenditure": 40e8,
                                     "capital_expenditure_accrual": 90e8}})
    q3 = mod.calc_single_quarter(b)["FY2026Q3"]
    assert q3["capex_basis"] == "cash"
    assert q3["capital_expenditure"] == pytest.approx(20e8)      # 现金口径单季，不用计提的 40 亿
    assert q3["free_cash_flow"] == pytest.approx(20e8)           # 40 − 20
    mod._print_bundle(b)
    line = _fcf_line(capsys.readouterr().out)
    assert mod.ACCRUAL_TAG not in line                            # 有现金口径就绝不能挂计提标签
    assert "capex=20.00" in line and "fcf=20.00" in line


def test_fcf_falls_back_to_accrual_only_with_tag(capsys):
    mod = load("calc_verify")
    b = _bundle(cashflow={"2026H1": {"operating_cash_flow": 60e8, "capital_expenditure_accrual": 45e8},
                          "2026Q3": {"operating_cash_flow": 100e8, "capital_expenditure_accrual": 95e8}})
    q3 = mod.calc_single_quarter(b)["FY2026Q3"]
    assert q3["capex_basis"] == "accrual"
    assert q3["free_cash_flow"] == pytest.approx(-10e8)          # 40 − 50，负值也是实算结果
    mod._print_bundle(b)
    line = _fcf_line(capsys.readouterr().out)
    assert "capex=50.00(计提口径)" in line                          # 回退必须可见，不许静默替换
    assert "fcf=-10.00(计提口径)" in line


def test_fcf_missing_both_capex_is_na_not_zero(capsys):
    mod = load("calc_verify")
    b = _bundle(cashflow={"2026H1": {"operating_cash_flow": 60e8},
                          "2026Q3": {"operating_cash_flow": 100e8}})
    q3 = mod.calc_single_quarter(b)["FY2026Q3"]
    assert q3["capital_expenditure"] is None
    assert q3["free_cash_flow"] is None                            # None，不是 0、不是负数
    mod._print_bundle(b)
    line = _fcf_line(capsys.readouterr().out)
    assert "fcf=N/A" in line
    assert "fcf=0" not in line


def test_fcf_cross_period_basis_falls_back_to_common_accrual(capsys):
    """本期只有现金口径、基期只有计提口径 → 两期同用计提口径做差，不许静默丢成 N/A。"""
    mod = load("calc_verify")
    b = _bundle(cashflow={"2026H1": {"operating_cash_flow": 60e8, "capital_expenditure_accrual": 45e8},
                          "2026Q3": {"operating_cash_flow": 100e8, "capital_expenditure": 40e8,
                                     "capital_expenditure_accrual": 95e8}})
    q3 = mod.calc_single_quarter(b)["FY2026Q3"]
    assert q3["capex_basis"] == "accrual"                        # 两期唯一共有口径
    assert q3["capital_expenditure"] == pytest.approx(50e8)       # 95 − 45，不是 40 − 45
    assert q3["fcf_basis"] == "accrual"
    assert q3["free_cash_flow"] == pytest.approx(-10e8)          # 40 − 50
    mod._print_bundle(b)
    line = _fcf_line(capsys.readouterr().out)
    assert "capex=50.00(计提口径)" in line
    assert "fcf=-10.00(计提口径)" in line


def test_fcf_common_accrual_symmetric_direction(capsys):
    """对称方向：基期两口径都有、本期只有计提口径 → 同样降到计提口径做差。"""
    mod = load("calc_verify")
    b = _bundle(cashflow={"2026H1": {"operating_cash_flow": 60e8, "capital_expenditure": 20e8,
                                     "capital_expenditure_accrual": 45e8},
                          "2026Q3": {"operating_cash_flow": 100e8, "capital_expenditure_accrual": 95e8}})
    q3 = mod.calc_single_quarter(b)["FY2026Q3"]
    assert q3["capex_basis"] == "accrual"
    assert q3["capital_expenditure"] == pytest.approx(50e8)
    mod._print_bundle(b)
    line = _fcf_line(capsys.readouterr().out)
    assert "capex=50.00(计提口径)" in line


def test_fcf_no_common_basis_is_na_not_cross_subtracted(capsys):
    """反向对照：本期只有计提、基期只有现金 → 无共有口径，绝不跨口径相减。"""
    mod = load("calc_verify")
    b = _bundle(cashflow={"2026H1": {"operating_cash_flow": 60e8, "capital_expenditure": 20e8},
                          "2026Q3": {"operating_cash_flow": 100e8, "capital_expenditure_accrual": 95e8}})
    q3 = mod.calc_single_quarter(b)["FY2026Q3"]
    assert q3["capex_basis"] is None
    assert q3["capital_expenditure"] is None
    assert q3["free_cash_flow"] is None
    mod._print_bundle(b)
    line = _fcf_line(capsys.readouterr().out)
    assert "capex=N/A" in line
    assert "fcf=N/A" in line
    assert "capex=-75.00" not in line and "capex=75.00" not in line   # 95 − 20 不得出现


# ---- 单季现金流倒算补链（任务卡 t_d4e84fa2）：OCF / CapEx / 融资净现金流三项 + 缺基期文案 ----

NOTE_6M = "缺 6M 累计，无法倒算单季；需补半年报"

# 苹果 FY2026Q3 10-Q 口径：现金流量表只给 9M（116,996 / 6,799 / 94,575 百万美元），
# 6M 累计取自 FY2026Q2 10-Q（82,627 / 4,344 / 61,935 百万美元）——单季 Q3 = 9M − 6M。
# 这里按「基本单位＝元」放大 1e6 倍入库，断言里的亿元数才和真实输出同量级。
_MN = 1e6
_APPLE_CASH_9M6M = {
    "FY2026H1": {"operating_cash_flow": 82627 * _MN, "capital_expenditure": 4344 * _MN,
                 "financing_cash_flow": 61935 * _MN},
    "FY2026Q3": {"operating_cash_flow": 116996 * _MN, "capital_expenditure": 6799 * _MN,
                 "financing_cash_flow": 94575 * _MN},
}


def test_single_quarter_derives_all_three_cash_flow_items():
    mod = load("calc_verify")
    q3 = mod.calc_single_quarter(_bundle(cashflow=_APPLE_CASH_9M6M))["FY2026Q3"]
    assert q3["operating_cash_flow"] == pytest.approx(34369 * _MN)   # 116,996 − 82,627
    assert q3["capital_expenditure"] == pytest.approx(2455 * _MN)    # 6,799 − 4,344
    assert q3["financing_cash_flow"] == pytest.approx(32640 * _MN)   # 94,575 − 61,935
    assert q3["free_cash_flow"] == pytest.approx(31914 * _MN)        # OCF − |CapEx|
    assert q3["na_reasons"] == {}


def test_single_quarter_missing_base_names_period_and_report(capsys):
    """缺基期 → 单季 N/A 但文案必须点名「缺 6M 累计 … 需补半年报」，不许只写 N/A。"""
    mod = load("calc_verify")
    b = _bundle(cashflow={"FY2026Q3": _APPLE_CASH_9M6M["FY2026Q3"]})     # 只有 9M，没有 6M
    q3 = mod.calc_single_quarter(b)["FY2026Q3"]
    assert q3["operating_cash_flow"] is None
    assert q3["capital_expenditure"] is None
    assert q3["free_cash_flow"] is None
    assert q3["na_reasons"]["operating_cash_flow"] == NOTE_6M
    assert q3["na_reasons"]["capital_expenditure"] == NOTE_6M
    assert q3["na_reasons"]["financing_cash_flow"] == NOTE_6M
    assert q3["na_reasons"]["free_cash_flow"] == NOTE_6M            # FCF 缺的成因透传源头
    mod._print_bundle(b)
    line = next(l for l in capsys.readouterr().out.splitlines() if "FY2026Q3:" in l and "ocf=" in l)
    assert f"ocf=N/A（{NOTE_6M}）" in line
    assert f"capex=N/A（{NOTE_6M}）" in line
    assert f"fcf=N/A（{NOTE_6M}）" in line
    assert "ocf=N/A " not in line                                   # 不许退回裸 N/A


def test_single_quarter_missing_base_note_follows_order():
    """缺基期文案按累计序位给：Q2 → Q1/一季报，Q3 → 6M/半年报，Q4 → 9M/三季报。"""
    mod = load("calc_verify")
    assert mod.sq_missing_base_note(2) == "缺 Q1 累计，无法倒算单季；需补一季报"
    assert mod.sq_missing_base_note(3) == NOTE_6M
    assert mod.sq_missing_base_note(4) == "缺 9M 累计，无法倒算单季；需补三季报"
    assert mod.sq_missing_base_note(1) is None                      # Q1 直接用累计，无基期可缺


def test_single_quarter_financing_printed_only_on_request(capsys):
    """融资净现金流只倒算、默认不打（既往报告行不许变），需求单要时 --show-financing / show_financing=True。"""
    mod = load("calc_verify")
    b = _bundle(cashflow=_APPLE_CASH_9M6M)
    mod._print_bundle(b)
    assert "fin=" not in capsys.readouterr().out
    mod._print_bundle(b, show_financing=True)
    line = next(l for l in capsys.readouterr().out.splitlines() if "FY2026Q3:" in l and "fin=" in l)
    assert "fin=326.40" in line                                     # 32,640 元 → 326.40 亿（单季段 2 位，D2）


def test_single_quarter_cash_flow_derivation_identical_for_raw_and_bundle():
    """raw 与 bundle 两个入口走同一套倒算：同一组 9M/6M 数，单季行逐字相同。"""
    mod = load("calc_verify")
    raw = _raw_minimal()
    for period, nums in _APPLE_CASH_9M6M.items():
        body = raw["periods"].setdefault(period, {"period_end": _MIN_END[period]})
        for name, val in nums.items():
            body[name] = {
                "v": val, "unit": "CNY",
                "locator": {"tier": "line", "file": "2026_q3.txt", "line": 10, "quote": "原文片段"},
            }
    bundle = _bundle(cashflow=_APPLE_CASH_9M6M)
    from_raw = mod.calc_single_quarter(mod.raw_to_bundle(raw))["FY2026Q3"]
    from_bundle = mod.calc_single_quarter(bundle)["FY2026Q3"]
    for name in mod.CASH_FLOW_SQ_FIELDS + ("free_cash_flow",):
        assert from_raw[name] == pytest.approx(from_bundle[name]), name
    assert from_raw["na_reasons"] == from_bundle["na_reasons"]


# ---- 数据包：近 3 期序列 ----

def test_series_summary_last_three_with_qoq():
    mod = load("calc_verify")
    data = _bundle(
        income={"2025FY": {"total_revenue": 100.0, "operating_cost": 60.0},
                "2026Q1": {"total_revenue": 110.0, "operating_cost": 66.0},
                "2026H1": {"total_revenue": 121.0, "operating_cost": 72.6},
                "2026Q3": {"total_revenue": 133.1, "operating_cost": 79.86}},
        balance={"2025FY": {"accounts_receivable": 100.0, "inventory": 50.0, "contract_liab": 10.0},
                 "2026Q1": {"accounts_receivable": 110.0, "inventory": 55.0, "contract_liab": 11.0},
                 "2026H1": {"accounts_receivable": 121.0, "inventory": 60.5, "contract_liab": 12.1},
                 "2026Q3": {"accounts_receivable": 133.1, "inventory": 66.55, "contract_liab": 13.31}},
    )
    rows = mod.bundle_series_summary(data, n=3)
    assert [r["period"] for r in rows] == ["FY2026Q1", "FY2026H1", "FY2026Q3"]
    assert rows[-1]["accounts_receivable"] == pytest.approx(133.1)
    assert rows[-1]["gross_margin"] == pytest.approx(40.0)
    assert rows[-1]["chg"]["accounts_receivable"] == pytest.approx(10.0)
    assert rows[-1]["chg"]["inventory"] == pytest.approx(10.0)


# ---- CLI：除零不崩 + 数据包输出 ----

def test_cli_zero_denominators_do_not_crash(tmp_path):
    mod = load("calc_verify")
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "calc_verify.py"),
         "--rev", "100", "--cost", "0", "--np", "0", "--np-prev", "10",
         "--rev-prev", "0", "--seg", "A:0,10;B:10,10",
         "--ocf", "5", "--capex", "0"],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "Traceback" not in proc.stderr
    assert "N/A（分母为0）" in proc.stdout
    assert "毛利率" in proc.stdout
    # np=0 不因 truthiness 被跳过
    assert "归母YoY" in proc.stdout


def test_cli_bundle_single_quarter_and_series(tmp_path):
    js = tmp_path / "bundle.json"
    js.write_text(json.dumps(EXTRACT), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "calc_verify.py"), str(js)],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "单季倒算" in proc.stdout
    assert "2026Q3" in proc.stdout
    assert "近 3 期序列" in proc.stdout


# ================================================================ 固定 HTML 转换脚本与 HTML 模板移除回归守门

def test_build_report_html_removed_from_repo():
    """固定 Markdown→HTML 转换脚本 tools/build_report_html.py 与历史 scripts/build_report_html.py 均已移除。"""
    assert not (SCRIPTS / "build_report_html.py").exists()
    assert not (ROOT / "tools" / "build_report_html.py").exists()
    assert not (ROOT / "tools").exists()


def test_html_templates_removed_from_all_skills():
    """各业务 skill templates/ 下不再保留归档 HTML 模板文件。"""
    html_in_templates = [
        p.relative_to(ROOT).as_posix()
        for p in sorted((ROOT / "skills").glob("*/templates/**/*.html"))
    ]
    assert html_in_templates == [], f"发现残留 HTML 模板：{html_in_templates}"
    assert not (ROOT / "skills" / "3r-framework" / "templates" / "archive").exists()
    assert not (ROOT / "skills" / "risk-scan" / "templates" / "archive").exists()


def test_local_orchestration_no_md2html_or_build_report_html():
    """earnings-teardown local-orchestration 不再绑定 build_report_html / md2html，改由 Agent 按审美自由生成 HTML。"""
    text = (SKILL_DIR / "references" / "local-orchestration.md").read_text(encoding="utf-8")
    assert "build_report_html" not in text
    assert "md2html" not in text
    assert "审美" in text


def test_report_narrative_keeps_md_truth_without_fixed_html_converter():
    """report-narrative 保留 Markdown 为分析/验收/归档真源，不再硬绑固定 HTML 转换器或禁止自主生成 HTML。"""
    text = (SKILL_DIR / "references" / "report-narrative.md").read_text(encoding="utf-8")
    assert "禁子代理直产 HTML" not in text
    assert "子代理禁直产 HTML" not in text
    assert "md2html" not in text
    assert "build_report_html" not in text
    assert "真源" in text
    assert "审美" in text


def test_markdown_report_template_preserved_and_clean():
    """Markdown 报告骨架 templates/report-template.md 完整保留在最小可移植清单内，且不含 HTML/CSS 壳。"""
    tpl = SKILL_DIR / "templates" / "report-template.md"
    assert tpl.is_file()
    text = tpl.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" not in text
    assert "<style>" not in text
    assert "templates/report-template.md" in manifest_lines()


def test_lint_report_rejects_raw_html_as_markdown_source(tmp_path):
    """lint_report.py 仍以 Markdown 报告为验收真源，直接传入裸 HTML 文档必须失败（exit != 0）。"""
    bad_html = tmp_path / "raw_html_report.md"
    bad_html.write_text(
        "<!DOCTYPE html><html><head><title>Test</title></head>"
        "<body><h1>腾讯控股 2026Q3</h1><p>纯 HTML 报告</p></body></html>\n",
        encoding="utf-8",
    )
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "lint_report.py"), "--md", str(bad_html)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0, f"裸 HTML 不应通过 Markdown lint：{proc.stdout}\n{proc.stderr}"


def test_docker_files_do_not_mount_removed_tools_dir():
    """Docker 编排与 CI 工作流不再挂载已删除的 tools 目录。"""
    for rel in ("docker-compose.yml", "invest-docker", ".github/workflows/docker.yml"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        for forbidden in ("./tools", "$REPO_ROOT/tools", "$PWD/tools", "/app/tools"):
            assert forbidden not in text, f"{rel} 仍残留 {forbidden}"


def test_readme_and_agents_reflect_html_converter_removal():
    """README 与 AGENTS 同步反映固定 HTML 转换脚本已移除，改为 Agent 按自身审美自由生成。"""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "tools/build_report_html.py" not in readme
    assert "md2html" not in readme
    assert "审美" in readme
    assert "审美" in agents


def test_invest_shared_docs_no_md2html_or_build_report_html():
    """invest-shared/archiving.md 与 charting.md 不再引用 md2html 或 build_report_html。"""
    for rel in ("archiving.md", "charting.md"):
        text = (ROOT / "skills" / "invest-shared" / rel).read_text(encoding="utf-8")
        assert "md2html" not in text, f"{rel} 仍引用 md2html"
        assert "build_report_html" not in text, f"{rel} 仍引用 build_report_html"


def test_sibling_skills_docs_allow_agent_html_without_fixed_converter():
    """3r-framework 与 risk-scan 文档不再绑定 build_report_html / md2html / 禁直接产 HTML。"""
    targets = (
        ROOT / "skills" / "3r-framework" / "references" / "local-orchestration.md",
        ROOT / "skills" / "3r-framework" / "references" / "report-narrative.md",
        ROOT / "skills" / "risk-scan" / "references" / "local-orchestration.md",
        ROOT / "skills" / "risk-scan" / "references" / "output-format.md",
    )
    for path in targets:
        text = path.read_text(encoding="utf-8")
        for forbidden in ("build_report_html", "md2html", "禁直接产 HTML", "禁直产 HTML"):
            assert forbidden not in text, f"{path.relative_to(ROOT)} 仍含 {forbidden}"
        assert "审美" in text, f"{path.relative_to(ROOT)} 缺少 Agent 自主审美呈现说明"


def test_check_env_passes_after_tools_removal():
    """移除 tools/ 后全仓静态环境白名单检查保持 0 违规。"""
    check_env = ROOT / "skills" / "invest-shared" / "scripts" / "check_env.py"
    proc = subprocess.run(
        [sys.executable, str(check_env), str(ROOT)],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"check_env 失败：{proc.stdout}\n{proc.stderr}"
    assert "0 violations" in proc.stdout


def test_et_honors_invest_shared_home_and_missing_exits_2(tmp_path):
    """earnings-teardown 的 validate_market / calc_verify 支持 INVEST_SHARED_HOME，缺失报错 exit 2。"""
    bad_dir = tmp_path / "missing_shared"
    bad_dir.mkdir()
    env = dict(os.environ, INVEST_SHARED_HOME=str(bad_dir))
    sample = SKILL_DIR / "examples" / "sample-bundle.json"

    proc_vm = subprocess.run(
        [sys.executable, str(SCRIPTS / "validate_market.py"), str(sample)],
        capture_output=True, text=True, env=env,
    )
    assert proc_vm.returncode == 2
    assert "INVEST_SHARED_HOME" in proc_vm.stderr

    proc_cv = subprocess.run(
        [sys.executable, str(SCRIPTS / "calc_verify.py"), str(sample), "--period", "2026Q3"],
        capture_output=True, text=True, env=env,
    )
    assert proc_cv.returncode == 2
    assert "INVEST_SHARED_HOME" in proc_cv.stderr

    # 指向真实 invest-shared 根目录时应正常执行
    ok_env = dict(os.environ, INVEST_SHARED_HOME=str(SKILL_DIR.parent / "invest-shared"))
    proc_ok = subprocess.run(
        [sys.executable, str(SCRIPTS / "validate_market.py"), str(sample)],
        capture_output=True, text=True, env=ok_env,
    )
    assert proc_ok.returncode == 0, proc_ok.stdout + proc_ok.stderr


# ================================================================ check_paths
# ---- collect_paths + 当前 SKILL.md ----

def test_collect_paths_extracts_and_skips_placeholders():
    mod = load("check_paths")
    text = ("见 ../invest-shared/triage-checklist.md、scripts/calc_verify.py、"
            "templates/<公司>.md 与 tests/x.py")
    paths = mod.collect_paths(text)
    assert "../invest-shared/triage-checklist.md" in paths
    assert "scripts/calc_verify.py" in paths
    assert "tests/x.py" in paths
    assert not any("<" in p or ">" in p for p in paths)


def test_current_skill_md_has_zero_missing_paths():
    mod = load("check_paths")
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    missing = [p for p in mod.collect_paths(text) if not mod.resolve_base(p).exists()]
    assert missing == []
    assert "references/local-orchestration.md" in mod.collect_paths(text)  # 本机编排指针可被扫到


def test_no_hardcoded_home_paths_in_docs_or_scripts():
    """数据依赖路径一律可配置：文档 / 脚本不写死本机绝对路径（`~/`、`/Users/`）。"""
    home_re = re.compile(r"(?:^|[\s(（`\"'=])(?:~/|/Users/)")
    targets = [SKILL_DIR / "SKILL.md", SKILL_DIR / "data-requirements.md"]
    targets += sorted((SKILL_DIR / "references").glob("*.md"))
    targets += sorted(SCRIPTS.glob("*.py"))
    hits = []
    for f in targets:
        if not f.exists() or f.name == "CHANGELOG.md":
            continue
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if home_re.search(line):
                hits.append(f"{f.relative_to(SKILL_DIR)}:{i}: {line.strip()[:120]}")
    assert hits == [], "\n".join(hits)


# ================================================================ calc_verify --period
# ---- 直接读包取数（零手抄）：extract_period_inputs + CLI ----

SAMPLE_BUNDLE = SKILL_DIR / "examples" / "sample-bundle.json"
VALIDATE = ROOT / "skills" / "invest-shared" / "scripts" / "validate_bundle.py"


def _sample():
    return json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))


def _mn_yi(bundle, field, period):  # 示例包金额单位 CNY_mn → 亿
    """取某字段某期值（亿元）。期间键两种写法都认：示例包已迁成财年键（C14）。"""
    values = bundle["fields"][field]["values"]
    key = period if period in values else (resolve_period(values, period) or period)
    return values[key]["value"] / 100


def test_extract_period_inputs_reads_current_and_yoy_base_from_bundle():
    mod = load("calc_verify")
    b = _sample()
    x = mod.extract_period_inputs(b, "2026Q3")
    assert x["rev_field"] == "operating_revenue"                                     # cn → 营业收入（不含财务子公司利息）
    assert x["rev"] == pytest.approx(_mn_yi(b, "operating_revenue", "2026Q3"))       # 优先 operating_revenue
    assert x["rev"] != pytest.approx(_mn_yi(b, "total_revenue", "2026Q3"))           # 两口径不同值（样本包差 31 百万）
    assert x["rev_prev"] == pytest.approx(_mn_yi(b, "operating_revenue", "2025Q3"))
    assert x["cost"] == pytest.approx(_mn_yi(b, "operating_cost", "2026Q3"))
    assert x["np"] == pytest.approx(_mn_yi(b, "parent_net_profit", "2026Q3"))
    assert x["np_prev"] == pytest.approx(_mn_yi(b, "parent_net_profit", "2025Q3"))
    assert x["ocf"] == pytest.approx(_mn_yi(b, "operating_cash_flow", "2026Q3"))
    assert x["capex"] == pytest.approx(_mn_yi(b, "capital_expenditure", "2026Q3"))
    assert x["eps"] == b["fields"]["basic_eps"]["values"]["FY2026Q3"]["value"]      # 元/股，不换算
    assert x["shares"] == pytest.approx(12.0)                                        # shares_mn 1200 → 亿股
    assert x["tax_surcharge"] == pytest.approx(_mn_yi(b, "tax_surcharge", "2026Q3"))
    assert x["sell_exp"] == pytest.approx(_mn_yi(b, "sell_expense", "2026Q3"))
    assert x["admin_exp"] == pytest.approx(_mn_yi(b, "admin_expense", "2026Q3"))
    assert x["rd"] == pytest.approx(_mn_yi(b, "rd_expense", "2026Q3"))
    assert x["int_exp"] == pytest.approx(_mn_yi(b, "interest_expense", "2026Q3"))   # 样本包已补该字段                                                      # 缺字段 → None（不再回退 0.0）


def test_extract_period_inputs_defaults_to_data_through_and_same_order_keys():
    mod = load("calc_verify")
    b = _sample()
    assert mod.extract_period_inputs(b) == mod.extract_period_inputs(b, "2026Q3")
    # 同比基期键兼容：包里只给 FY2025Q2（与 FY2025H1 同序位）也能取到 FY2026H1 的基期
    tv = b["fields"]["total_revenue"]["values"]
    tv["FY2025Q2"] = tv.pop("FY2025H1")
    del b["fields"]["operating_revenue"]["values"]["FY2026H1"]          # 本期 operating_revenue 缺 → 回落 total_revenue
    x = mod.extract_period_inputs(b, "2026H1")
    assert x["rev_field"] == "total_revenue"
    assert x["rev"] == pytest.approx(_mn_yi(b, "total_revenue", "FY2026H1"))   # 两期同口径，不偷换 operating_revenue
    assert x["rev_prev"] == pytest.approx(_mn_yi(b, "total_revenue", "FY2025Q2"))
    # 反过来：cn 规则下 operating_revenue 有值就优先（哪怕 total_revenue 也在）
    assert mod.extract_period_inputs(b, "2026Q1")["rev_field"] == "operating_revenue"
    # 空包全 None（布尔型派生标记除外：shares_wa_derived 为 False）
    empty = mod.extract_period_inputs({"meta": {}, "fields": {}}, "2026Q3")
    assert set(v for k, v in empty.items() if k not in ("shares_wa_derived",)) == {None}
    assert empty["shares_wa_derived"] is False


def test_cli_period_reads_sample_bundle_and_explicit_rev_wins():
    mod = load("calc_verify")
    x = mod.extract_period_inputs(_sample(), "2026Q3")

    def run(*extra):
        return subprocess.run(
            [sys.executable, str(SCRIPTS / "calc_verify.py"), str(SAMPLE_BUNDLE), "--period", "2026Q3", *extra],
            capture_output=True, text=True)

    proc = run()
    assert proc.returncode == 0, proc.stderr
    assert f"毛利率: ({x['rev']}-{x['cost']})/{x['rev']} = {mod.calc_gross_margin(x['rev'], x['cost']):.2f}%" in proc.stdout
    assert "收入口径: operating_revenue" in proc.stdout                              # cn → 营业收入优先
    for label in ("营收YoY", "归母YoY", "FCF", "股数勾稽", "净现比", "核心利润", "核心利润获现率"):
        assert any(l.startswith(label) for l in proc.stdout.splitlines()), label
    # 样本包已含 interest_expense（2026-12-04 补齐，cn 需求单列为 degraded）→ 核心利润与获现率都要算出来
    head = proc.stdout.split("== 序列速览")[0]
    for line in head.splitlines():
        assert not (line.startswith(("核心利润", "核心利润获现率")) and "N/A" in line), line
    core_line = next(l for l in proc.stdout.splitlines() if l.startswith("核心利润"))
    assert "N/A" not in core_line and "利息" in core_line
    assert "✓容差内" in proc.stdout                                   # 股数勾稽过（样本包加权平均是披露值，非派生）
    proc = run("--rev", "100")                                       # 显式 --rev 优先于包内值，其余仍从包取
    assert f"毛利率: (100.0-{x['cost']})/100.0 = " in proc.stdout
    assert f"营收YoY: (100.0-{x['rev_prev']})/{x['rev_prev']} = " in proc.stdout
    assert f"归母YoY: ({x['np']}-{x['np_prev']})/{x['np_prev']} = " in proc.stdout


# ================================================================ 股数两口径（C4）
# ---- 勾稽优先 weighted_avg_shares（EPS 分母）；缺失回退 total_shares（期末口径）；都缺 → N/A，不当 0 ----

def _dump_bundle(b, tmp_path):
    p = tmp_path / "bundle.json"
    p.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    return p


def _run_calc(path):
    return subprocess.run([sys.executable, str(SCRIPTS / "calc_verify.py"), str(path), "--period", "2026Q3"],
                          capture_output=True, text=True)


def _recon_line(stdout):
    return next(l for l in stdout.splitlines() if l.startswith("股数勾稽"))


def test_shares_check_prefers_weighted_avg_when_only_weighted_present(tmp_path):
    mod = load("calc_verify")
    b = _sample()
    del b["fields"]["total_shares"]                       # 包内只有加权平均股数
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert proc.returncode == 0, proc.stderr
    x = mod.extract_period_inputs(b, "2026Q3")
    assert x["shares"] is None and x["shares_wa"] == pytest.approx(11.96)
    assert x["shares_basis"] == "weighted_avg"
    line = _recon_line(proc.stdout)
    assert "shares=weighted_avg" in line and "加权平均11.96亿股" in line
    assert "✓容差内" in proc.stdout
    assert "期末股本(total_shares)" not in proc.stdout     # 期末口径缺 → 不打该行


def test_shares_check_falls_back_to_total_shares_when_weighted_missing(tmp_path):
    mod = load("calc_verify")
    b = _sample()
    del b["fields"]["weighted_avg_shares"]                # 包内只有期末已发行股本
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert proc.returncode == 0, proc.stderr
    x = mod.extract_period_inputs(b, "2026Q3")
    assert x["shares_wa"] is None and x["shares"] == pytest.approx(12.0)
    assert x["shares_basis"] == "period_end"
    line = _recon_line(proc.stdout)
    assert "shares=period_end" in line and "期末已发行12.0亿股" in line
    assert "勾稽回退 total_shares" in proc.stdout
    assert "✓容差内" in proc.stdout


def test_shares_check_is_na_not_zero_when_both_missing(tmp_path):
    b = _sample()
    del b["fields"]["total_shares"]
    del b["fields"]["weighted_avg_shares"]                # 两口径都缺
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert proc.returncode == 0, proc.stderr              # 不报错崩掉
    line = _recon_line(proc.stdout)
    assert "shares=N/A" in line and "不做判定" in line and "不当 0" in line
    assert "偏差" not in line                              # 不拿 0 当分母去算偏差
    assert "0.000亿股 vs" not in proc.stdout


def test_shares_check_cli_only_keeps_period_end_behaviour():
    # 旧用法（不传包、手给标量）不能因为新口径而静默变 N/A：--shares 按期末已发行口径勾稽
    proc = subprocess.run([sys.executable, str(SCRIPTS / "calc_verify.py"),
                           "--np", "100", "--eps", "10", "--shares", "10"],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    line = _recon_line(proc.stdout)
    assert "shares=period_end" in line and "偏差+0.00%" in line


# ================================================================ examples/sample-bundle.json
# ---- 校验闭环：合规包 exit 0；删一个必需字段 → exit 1；累计序列单调 ----

def _validate(path):
    return subprocess.run(
        [sys.executable, str(VALIDATE), str(path), "--requirements", str(SKILL_DIR / "data-requirements.md")],
        capture_output=True, text=True)


def _requirements():
    text = (SKILL_DIR / "data-requirements.md").read_text(encoding="utf-8")
    return json.loads(re.search(r"```json\s*\n(.*?)```", text, re.S).group(1))


def test_sample_bundle_passes_requirements():
    proc = _validate(SAMPLE_BUNDLE)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "0 ERROR, 0 WARN, 0 缺口" in proc.stdout
    b = _sample()
    assert b["issues"] == []
    required = _requirements()["required"]
    assert len(required) == 40                                     # 34 通用 + contract_liab/deferred_revenue 合成一条 any_of 组 + capital_expenditure_accrual（港股）+ weighted_avg_shares
                                                                   # + interest_expense 升 degraded（2026-12-04 三市场实跑）
                                                                   # C9：total_revenue 由 1 条拆成 cn/hk-us 两条（+1）、新增 sga_expense（+1）→ 37→39
    applicable = set()
    for item in required:
        if item.get("markets") and b["meta"]["market"] not in item["markets"]:
            continue
        if "any_of" in item:                                       # 二选一组：本包有任一成员即算备齐
            assert set(item["any_of"]) & set(b["fields"]), item
            continue
        applicable.add(item["field"])
    assert applicable <= set(b["fields"])                           # 本市场必需字段齐全（A 股不要求递延收入）
    tiers = {v["source"]["tier"] for f in b["fields"].values() for v in f["values"].values()}
    assert tiers == {"L1", "L2"}                                     # L1 原文定位 + L2 结构化源混合
    assert all(v["source"].get("file") and v["source"].get("line")
               for f in b["fields"].values() for v in f["values"].values() if v["source"]["tier"] == "L1")


def test_sample_bundle_cumulative_series_are_monotonic():
    mod = load("calc_verify")
    b = _sample()
    outflow = {"investing_cash_flow", "financing_cash_flow"}      # 净流出项累计只减不增
    for name, f in b["fields"].items():
        if not f["cumulative"]:
            continue
        by_year = {}
        for p, v in mod.series(b, name):
            y, order = mod.parse_period(p)
            by_year.setdefault(y, []).append((order, v))
        for y, seq in by_year.items():
            seq.sort()
            diffs = [cur - prev for (_, prev), (_, cur) in zip(seq, seq[1:])]
            assert all(d <= 0 for d in diffs) if name in outflow else all(d >= 0 for d in diffs), (name, y)


def test_sample_bundle_without_one_required_field_fails(tmp_path):
    b = _sample()
    del b["fields"]["operating_cost"]
    p = tmp_path / "bundle.json"
    p.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    proc = _validate(p)
    assert proc.returncode == 1
    assert "[ERROR] 缺 operating_cost（字段缺失）但 issues 未登记" in proc.stdout


# ================================================================ accept_report H8 升级（Gemini 三条）
# ---- 扁平布局 / --- Frontmatter / 默认 <报告同目录>/transcripts / --skip-h8；公司子目录布局仍兼容 ----

def test_h8_flat_layout_transcripts_next_to_report_passes(tmp_path):
    write_transcript(tmp_path / "transcripts", "2026Q3_transcript.md")
    results = run_check(make_report(calls=["[call 2026Q3 00:12]"], company=None), tmp_path)
    assert status(results, "H8") == "PASS", desc(results, "H8")
    assert "transcripts 主稿头部四项齐全（2026Q3_transcript.md）" in desc(results, "H8")


def test_h8_flat_layout_takes_priority_over_company_subdir(tmp_path):
    # 扁平目录已有转写文件时以它为准：即使正文引用公司子目录、且子目录里主稿头字段不全，也不回退
    write_transcript(tmp_path / "transcripts" / "00700", "2026Q3_transcript.md", missing=("URL",))
    write_transcript(tmp_path / "transcripts", "2026Q3_transcript.md")
    results = run_check(make_report(calls=["[call 2026Q3 00:12]"]), tmp_path)
    assert status(results, "H8") == "PASS", desc(results, "H8")


def test_h8_frontmatter_header_passes_and_missing_url_fails(tmp_path):
    write_frontmatter_transcript(tmp_path / "transcripts", "2026Q3_transcript.md")
    results = run_check(make_report(calls=["[call 2026Q3 00:12]"], company=None), tmp_path)
    assert status(results, "H8") == "PASS", desc(results, "H8")
    write_frontmatter_transcript(tmp_path / "transcripts", "2026Q3_transcript.md", missing=("URL",))
    results = run_check(make_report(calls=["[call 2026Q3 00:12]"], company=None), tmp_path)
    assert status(results, "H8") == "FAIL"
    assert "缺 URL" in desc(results, "H8")


def test_h8_default_transcripts_dir_is_report_sibling(tmp_path):
    write_transcript(tmp_path / "transcripts", "2026Q3_transcript.md")
    mod = load("accept_report")
    md = tmp_path / "测试_2026Q3_拆解.md"
    md_text = make_report(calls=["[call 2026Q3 00:12]"], company=None)
    md.write_text(md_text, encoding="utf-8")
    results = mod.check_report(md_text, True, md_path=md)          # 不传 transcripts_dir
    assert status(results, "H8") == "PASS", desc(results, "H8")
    md2 = tmp_path / "sub" / "测试_2026Q3_拆解.md"                   # 默认目录不存在 → FAIL 并指出默认位置
    md2.parent.mkdir()
    md2.write_text(md_text, encoding="utf-8")
    results = mod.check_report(md_text, True, md_path=md2)
    assert status(results, "H8") == "FAIL"
    assert str(md2.resolve().parent / "transcripts") in desc(results, "H8")


def test_h8_company_subdir_layout_still_passes(tmp_path):
    write_transcript(tmp_path / "transcripts" / "00700", "2026Q3_transcript.md")
    results = run_check(make_report(calls=["[call 2026Q3 00:12]"]), tmp_path)
    assert status(results, "H8") == "PASS", desc(results, "H8")
    assert "00700 主稿头部四项齐全（2026Q3_transcript.md）" in desc(results, "H8")


def test_skip_h8_is_skip_with_manual_override_never_pass(tmp_path):
    results = run_check(make_report(calls=["[call 2026Q3 00:12]"], company=None), tmp_path, skip_h8=True)
    assert status(results, "H8") == "SKIP"                        # 不跳过本应 FAIL（无转写目录）
    assert desc(results, "H8").startswith("(manual override)")
    results = run_check(make_report(), tmp_path, skip_h8=True)      # 无 [call 时同样标 SKIP，不是 PASS
    assert status(results, "H8") == "SKIP" and "manual override" in desc(results, "H8")
    md = tmp_path / "测试_2026Q3_拆解.md"
    md.write_text(make_report(calls=["[call 2026Q3 00:12]"], company=None), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "accept_report.py"), "--md", str(md), "--skip-fieldwork", "--skip-h8"],
        capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "SKIP  H8 (manual override)" in proc.stdout
    assert "PASS  H8" not in proc.stdout
    # 不加 --skip-h8 时同一份报告 H8 必须 FAIL（默认强制）
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "accept_report.py"), "--md", str(md), "--skip-fieldwork"],
        capture_output=True, text=True)
    assert proc.returncode == 1 and "FAIL  H8" in proc.stdout


# ================================================================ C8：口径派生与缺省
# ---- 收入口径按市场选（cn→operating_revenue / hk、us→total_revenue）；缺项不按 0；
#      派生股数不做自证勾稽；预收候选组 contract_liab→deferred_revenue ----

def _bundle_io():
    p = ROOT / "skills" / "invest-shared" / "scripts"
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
    import bundle_io
    return bundle_io


def test_revenue_for_ratios_three_market_branches():
    bio = _bundle_io()
    b = _bundle(income={"2026Q3": {"total_revenue": 133.2e9, "operating_revenue": 131.0e9}})
    v, f = bio.revenue_for_ratios(b, "2026Q3")
    assert (v, f) == (pytest.approx(131.0e9), "operating_revenue")      # cn → 营业收入优先
    b["meta"]["market"] = "us"
    v, f = bio.revenue_for_ratios(b, "2026Q3")
    assert (v, f) == (pytest.approx(133.2e9), "total_revenue")          # us → 营业总收入优先
    b["meta"]["market"] = "hk"
    assert bio.revenue_for_ratios(b, "2026Q3")[1] == "total_revenue"    # hk 同 us
    del b["fields"]["total_revenue"]
    assert bio.revenue_for_ratios(b, "2026Q3")[1] == "operating_revenue"  # 缺则回落
    del b["fields"]["operating_revenue"]
    assert bio.revenue_for_ratios(b, "2026Q3") == (None, None)          # 都缺 → 报缺，不按 0
    # 同序位键列表：2026H1 缺、2026Q2 有值也能取到
    b = _bundle(income={"2026Q2": {"operating_revenue": 50.0e8}})
    assert bio.revenue_for_ratios(b, ["2026H1", "2026Q2"]) == (pytest.approx(50.0e8), "operating_revenue")


def test_cli_gross_margin_uses_operating_revenue_for_cn(tmp_path):
    b = _bundle(income={"2026Q3": {"total_revenue": 1332.84e8, "operating_revenue": 1309.71e8,
                                   "operating_cost": 136.46e8},
                        "2025Q3": {"total_revenue": 1309.04e8, "operating_revenue": 1284.54e8}})
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert proc.returncode == 0, proc.stderr
    assert "收入口径: operating_revenue（cn：营业收入优先" in proc.stdout
    assert "毛利率: (1309.71-136.46)/1309.71 = 89.58%" in proc.stdout     # 用营业收入，不是营业总收入
    assert "89.76%" not in proc.stdout                                   # 拿 total_revenue 当分母的旧错不能再出现


def test_core_profit_na_when_expense_missing(tmp_path):
    b = _bundle(income={"2026Q3": {"operating_revenue": 100.0e8, "operating_cost": 60.0e8,
                                   "tax_surcharge": 1.0e8, "sell_expense": 2.0e8, "rd_expense": 3.0e8}})
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert "核心利润: N/A（缺 管理费用、利息费用，不按 0 计" in proc.stdout
    assert "利息费用取利润表「其中：利息费用」行" in proc.stdout      # 缺项要点名去哪取
    assert "核心利润获现率: N/A（核心利润 N/A，不参与任何比值）" in proc.stdout
    assert "1224" not in proc.stdout and "= 34.00 亿" not in proc.stdout   # 不得拿经营利润冒充核心利润


def test_core_profit_hk_rd_inside_admin_not_double_counted(tmp_path):
    """港股研发并入一般及行政（腾讯形状）：rd 留空不停机，不重复扣减，输出标注来源。"""
    b = _bundle(income={"2026Q3": {"total_revenue": 100.0e8, "operating_cost": 60.0e8,
                                   "sell_expense": 2.0e8, "admin_expense": 5.0e8,
                                   "interest_expense": 1.0e8}})
    b["meta"]["market"] = "hk"
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert proc.returncode == 0, proc.stderr
    line = next(l for l in proc.stdout.splitlines() if l.startswith("核心利润"))
    assert "= 32.00 亿" in line and "研发" not in line          # 管理费已含研发，不再扣一次
    assert "注：研发未单列（已含于一般及行政开支），未重复扣减" in proc.stdout


def test_core_profit_hk_rd_disclosed_is_still_deducted(tmp_path):
    """港股原文单列研发（未并入管理费）时照常扣，且不出现「已含」标注。"""
    b = _bundle(income={"2026Q3": {"total_revenue": 100.0e8, "operating_cost": 60.0e8,
                                   "sell_expense": 2.0e8, "admin_expense": 5.0e8,
                                   "rd_expense": 3.0e8, "interest_expense": 1.0e8}})
    b["meta"]["market"] = "hk"
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert "核心利润: 100.0-60.0-销售2.0-管理5.0-研发3.0-利息1.0 = 29.00 亿" in proc.stdout
    assert "已含于一般及行政开支" not in proc.stdout


def test_non_cny_bundle_labels_currency_in_money_output(tmp_path):
    """非人民币包：金额后缀必须量纲+币种连写（亿 USD），不能只写「亿」。"""
    b = _bundle(income={"2026Q3": {"total_revenue": 100.0e8, "operating_cost": 60.0e8,
                                   "sga_expense": 10.0e8, "rd_expense": 5.0e8}},
                cashflow={"2026Q3": {"operating_cash_flow": 40.0e8, "capital_expenditure": 8.0e8}})
    b["meta"].update({"market": "us", "currency": "USD"})
    for f in b["fields"].values():
        if f.get("unit") == "CNY":
            f["unit"] = "USD"
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert proc.returncode == 0, proc.stderr
    assert "核心利润: 100.0-60.0-SG&A10.0-研发5.0 = 25.00 亿 USD" in proc.stdout
    assert "FCF: 40.0-|8.0| = 32.00 亿 USD" in proc.stdout


def test_core_profit_counts_explicit_zero_expense_with_source(tmp_path):
    b = _bundle(income={"2026Q3": {"operating_revenue": 100.0e8, "operating_cost": 60.0e8,
                                   "tax_surcharge": 1.0e8, "sell_expense": 2.0e8, "admin_expense": 0.0,
                                   "rd_expense": 3.0e8, "interest_expense": 0.0}})
    proc = _run_calc(_dump_bundle(b, tmp_path))       # 0.0 带 source = 公司确认无此科目 → 照常计入
    assert "核心利润: 100.0-60.0-税附1.0-销售2.0-管理0.0-研发3.0-利息0.0 = 34.00 亿" in proc.stdout


# ---- C12：核心利润费用侧接 sga_expense（美股合并 SG&A） ----

def test_core_profit_us_uses_sga_and_skips_lines_us_lacks(tmp_path):
    """美股：费用侧用 sga_expense；税金及附加 / 利息费用是「科目不存在」不是缺项（不算 N/A）。"""
    b = _bundle(income={"2026Q3": {"operating_revenue": 100.0e8, "operating_cost": 60.0e8,
                                   "sga_expense": 10.0e8, "rd_expense": 5.0e8}})
    b["meta"]["market"] = "us"
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert proc.returncode == 0, proc.stderr
    assert "核心利润: 100.0-60.0-SG&A10.0-研发5.0 = 25.00 亿" in proc.stdout
    assert "N/A" not in next(l for l in proc.stdout.splitlines() if l.startswith("核心利润"))
    assert "管理费用" not in proc.stdout                       # 美股没有管理费用这一行


def test_core_profit_us_missing_sga_reports_merged_sga_not_admin(tmp_path):
    b = _bundle(income={"2026Q3": {"operating_revenue": 100.0e8, "operating_cost": 60.0e8,
                                   "rd_expense": 5.0e8}})
    b["meta"]["market"] = "us"
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert "核心利润: N/A（缺 合并 SG&A（sga_expense），不按 0 计）" in proc.stdout
    assert "管理费用" not in proc.stdout


def test_core_profit_double_filled_warns_and_uses_sga_only(tmp_path):
    """sga 与 sell/admin 同时有值：只扣 sga（不双扣），并向 stderr 打警告。"""
    b = _bundle(income={"2026Q3": {"operating_revenue": 100.0e8, "operating_cost": 60.0e8,
                                   "sga_expense": 10.0e8, "sell_expense": 30.0e8, "admin_expense": 20.0e8,
                                   "rd_expense": 5.0e8}})
    b["meta"]["market"] = "us"
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert proc.returncode == 0, proc.stderr
    assert "核心利润: 100.0-60.0-SG&A10.0-研发5.0 = 25.00 亿" in proc.stdout   # 不是 -20
    assert "只用 sga_expense" in proc.stderr and "双扣" in proc.stderr


def test_core_profit_cn_keeps_sell_admin_path(tmp_path):
    """A 股：没有 sga_expense 时仍走 销售费用 + 管理费用，公式逐字不变。"""
    b = _bundle(income={"2026Q3": {"operating_revenue": 100.0e8, "operating_cost": 60.0e8,
                                   "tax_surcharge": 1.0e8, "sell_expense": 2.0e8, "admin_expense": 3.0e8,
                                   "rd_expense": 4.0e8, "interest_expense": 5.0e8}})
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert "核心利润: 100.0-60.0-税附1.0-销售2.0-管理3.0-研发4.0-利息5.0 = 25.00 亿" in proc.stdout


def test_series_summary_change_reason_distinguishes_missing_from_zero():
    """环比 N/A 的成因要分开：本期无值 / 上期无值 / 分母为 0（旧版一律说「分母为0」）。"""
    mod = load("calc_verify")
    data = _bundle(
        income={"2024FY": {"total_revenue": 100.0, "operating_cost": 60.0},
                "2025H1": {"total_revenue": 110.0, "operating_cost": 66.0},
                "2026Q3": {"total_revenue": 120.0, "operating_cost": 72.0}},
        balance={"2025H1": {"accounts_receivable": 10.0, "inventory": 0.0, "contract_liab": 5.0},
                 "2026Q3": {"accounts_receivable": 12.0, "inventory": 2.0}},
    )
    rows = mod.bundle_series_summary(data, n=3)
    by_period = {r["period"]: r for r in rows}
    assert by_period["FY2025H1"]["chg_na"]["accounts_receivable"] == "上期无值"      # 2024FY 无应收
    assert by_period["FY2026Q3"]["chg_na"]["inventory"] == "分母为0"                 # 上期存货真是 0
    assert by_period["FY2026Q3"]["chg_na"]["contract_liab"] == "本期无值"            # 本期没有合同负债
    assert by_period["FY2026Q3"]["chg"]["accounts_receivable"] == pytest.approx(20.0)


def test_shares_reconcile_skips_when_weighted_avg_is_derived(tmp_path):
    b = _bundle(income={"2026Q3": {"parent_net_profit": 100.0e8, "basic_eps": 1.0,
                                   "weighted_avg_shares": 100.0e8}})
    b["fields"]["weighted_avg_shares"]["derived"] = True
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert "股数勾稽(shares=weighted_avg): SKIP（加权平均股数由 EPS 反推，自证无效）" in proc.stdout
    assert "✓容差内" not in proc.stdout                              # 自证式「偏差 0.00%」不许再出现
    b2 = _bundle(income={"2026Q3": {"parent_net_profit": 100.0e8, "basic_eps": 1.0,
                                    "weighted_avg_shares": 100.0e8}})
    b2["fields"]["weighted_avg_shares"]["values"]["2026Q3"]["note"] = "推算：归母净利(元) ÷ 基本每股收益(元/股)"
    proc = _run_calc(_dump_bundle(b2, tmp_path))
    assert "SKIP（加权平均股数由 EPS 反推，自证无效）" in proc.stdout   # 老包 note 兜底也能识别


def test_summary_uses_deferred_revenue_when_contract_liab_absent(tmp_path):
    b = _bundle(income={"2026Q3": {"operating_revenue": 100.0e8, "operating_cost": 60.0e8}},
                balance={"2026Q3": {"accounts_receivable": 10.0e8, "inventory": 5.0e8,
                                    "deferred_revenue": 40.0e8}})
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert "预收=40.0(deferred_revenue)" in proc.stdout
    assert "-- 预收序列(亿，字段=deferred_revenue) --" in proc.stdout
    b2 = _bundle(income={"2026Q3": {"operating_revenue": 100.0e8, "operating_cost": 60.0e8}},
                 balance={"2026Q3": {"contract_liab": 30.0e8, "deferred_revenue": 40.0e8}})
    assert "预收=30.0(contract_liab)" in _run_calc(_dump_bundle(b2, tmp_path)).stdout   # 合同负债优先


# ================================================================ raw_inputs 双轨输入（阶段1a）
# ---- 同一期同一公司：raw 与 bundle 共用一套公式，输出逐字一致；缺 blocking → exit 1 ----

_MIN_END = {"FY2025Q3": "2025-09-30", "FY2026Q1": "2026-03-31",
            "FY2026H1": "2026-06-30", "FY2026Q3": "2026-09-30"}
_MIN_INCOME = ("operating_revenue", "operating_cost", "parent_net_profit", "tax_surcharge",
               "sell_expense", "admin_expense", "rd_expense", "interest_expense", "basic_eps")
_MIN_CASH = ("operating_cash_flow", "capital_expenditure")
_MIN_BALANCE = ("total_shares", "weighted_avg_shares", "total_assets", "parent_equity",
                "accounts_receivable", "inventory", "contract_liab")
_MIN_NUMS = {
    "FY2025Q3": {"operating_revenue": 1000.0e8, "operating_cost": 100.0e8, "parent_net_profit": 500.0e8,
                 "tax_surcharge": 150.0e8, "sell_expense": 50.0e8, "admin_expense": 40.0e8,
                 "rd_expense": 10.0e8, "interest_expense": 5.0e8},
    "FY2026Q1": {"operating_revenue": 600.0e8, "operating_cost": 60.0e8, "parent_net_profit": 300.0e8,
                 "operating_cash_flow": 350.0e8, "capital_expenditure": -20.0e8},
    "FY2026H1": {"operating_revenue": 1100.0e8, "operating_cost": 110.0e8, "parent_net_profit": 550.0e8,
                 "operating_cash_flow": 700.0e8, "capital_expenditure": -45.0e8,
                 "accounts_receivable": 110.0e8, "inventory": 290.0e8, "contract_liab": 390.0e8},
    "FY2026Q3": {"operating_revenue": 1600.0e8, "operating_cost": 160.0e8, "parent_net_profit": 800.0e8,
                 "tax_surcharge": 200.0e8, "sell_expense": 60.0e8, "admin_expense": 45.0e8,
                 "rd_expense": 12.0e8, "interest_expense": 6.0e8, "basic_eps": 8.0,
                 "operating_cash_flow": 1000.0e8, "capital_expenditure": -55.0e8,
                 "total_shares": 100.0e8, "weighted_avg_shares": 100.0e8,
                 "total_assets": 5000.0e8, "parent_equity": 3000.0e8,
                 "accounts_receivable": 120.0e8, "inventory": 300.0e8, "contract_liab": 400.0e8},
}


def _raw_minimal():
    """最小 raw_inputs 样本（CNY 基本单位，line 锚）；blocking 八项齐。"""
    periods = {}
    for period, nums in _MIN_NUMS.items():
        body: dict = {"period_end": _MIN_END[period]}
        for name, val in nums.items():
            body[name] = {"v": val, "unit": "shares" if name.endswith("_shares") else "CNY_ps" if name == "basic_eps" else "CNY",
                          "locator": {"tier": "line", "file": "2026_q3.txt", "line": 10, "quote": "原文片段"}}
        periods[period] = body
    return {"meta": {"company": "示例公司", "code": "sh000001", "market": "cn", "currency": "CNY",
                     "data_through": "FY2026Q3",
                     "capabilities": {"python": True, "web": False, "line_numbers": True}},
            "periods": periods}


def _raw_hk_quarter(shares="omit"):
    """港股季报样本：market=hk / HKD 单位，FY2026Q3 的 total_shares 可 omitted / null / 保留。"""
    raw = _raw_minimal()
    raw["meta"]["market"] = "hk"
    raw["meta"]["currency"] = "HKD"
    for body in raw["periods"].values():
        for entry in body.values():
            if isinstance(entry, dict) and isinstance(entry.get("unit"), str):
                entry["unit"] = entry["unit"].replace("CNY", "HKD")
    if shares == "omit":
        raw["periods"]["FY2026Q3"].pop("total_shares")
    elif shares == "null":
        raw["periods"]["FY2026Q3"]["total_shares"] = {"v": None, "unit": "shares"}
    return raw


def _bundle_minimal():
    """与 _raw_minimal 数值等价的 bundle（分组只为给 cumulative 正确取值）。"""
    income, cashflow, balance = {}, {}, {}
    for period, nums in _MIN_NUMS.items():
        income[period] = {k: v for k, v in nums.items() if k in _MIN_INCOME}
        cashflow[period] = {k: v for k, v in nums.items() if k in _MIN_CASH}
        balance[period] = {k: v for k, v in nums.items() if k in _MIN_BALANCE}
    return _bundle(income=income, cashflow=cashflow, balance=balance)


def _dump_raw(raw, tmp_path, name="raw_inputs.json"):
    p = tmp_path / name
    p.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return p


def _run_json(path, *extra):
    return subprocess.run([sys.executable, str(SCRIPTS / "calc_verify.py"), str(path), *extra],
                          capture_output=True, text=True)


def _metrics_block(stdout):
    """拆解核验之后的所有输出（核验/排雷/序列/单季/近 3 期），用来做逐字对照。"""
    return stdout.split("== 拆解核验 ==", 1)[1]


def test_input_kind_detects_forms_and_rejects_ambiguous():
    mod = load("calc_verify")
    assert mod.input_kind(_sample()) == "bundle"
    assert mod.input_kind(_raw_minimal()) == "raw"
    both = _raw_minimal()
    both["fields"] = {}
    with pytest.raises(ValueError):
        mod.input_kind(both)
    with pytest.raises(ValueError):
        mod.input_kind({"meta": {}})


def test_cli_rejects_ambiguous_or_unrecognized_input(tmp_path):
    both = _raw_minimal()
    both["fields"] = {}
    proc = _run_json(_dump_raw(both, tmp_path, "both.json"))
    assert proc.returncode == 1 and "输入形态错误" in proc.stderr
    p = tmp_path / "none.json"
    p.write_text("{}", encoding="utf-8")
    proc = _run_json(p)
    assert proc.returncode == 1 and "无法识别形态" in proc.stderr


def test_raw_minimal_passes_validation_and_blocking():
    mod = load("calc_verify")
    raw = _raw_minimal()
    assert mod.validate_raw_inputs(raw) == []
    assert mod.missing_blocking_fields(raw, "FY2026Q3") == []
    assert mod.missing_blocking_fields(raw) == []                 # 缺省用 meta.data_through


def test_raw_cli_metrics_block_identical_to_bundle(tmp_path):
    """双轨同数：raw 与等价 bundle 的整段核验输出逐字相等（容差 0＝字符串比较）。"""
    raw_path = _dump_raw(_raw_minimal(), tmp_path)
    bundle_path = _dump_bundle(_bundle_minimal(), tmp_path)
    rb = _run_json(bundle_path, "--period", "FY2026Q3")
    rr = _run_json(raw_path, "--period", "FY2026Q3")
    assert rb.returncode == 0, rb.stderr
    assert rr.returncode == 0, rr.stderr
    assert "== 原始输入取数 ==" in rr.stdout and "raw_inputs" in rr.stdout
    assert _metrics_block(rr.stdout) == _metrics_block(rb.stdout)
    assert "毛利率: (1600.0-160.0)/1600.0 = 90.00%" in rr.stdout
    assert "核心利润: 1600.0-160.0-税附200.0-销售60.0-管理45.0-研发12.0-利息6.0 = 1117.00 亿" in rr.stdout
    assert "核心利润获现率: 1000.0/1117.00 = 0.90" in rr.stdout


def test_raw_cli_single_quarter_and_fcf_match_bundle(tmp_path):
    raw_path = _dump_raw(_raw_minimal(), tmp_path)
    out = _run_json(raw_path, "--period", "FY2026Q3").stdout
    assert "FY2026Q3: rev=500.00(operating_revenue) cost=50.00 毛利率=90.00% np=250.00 ocf=300.00 capex=-10.00 fcf=290.00" in out
    assert "FCF: 1000.0-|-55.0| = 945.00 亿" in out


def test_raw_missing_blocking_exits_1_and_lists_each_field(tmp_path):
    raw = _raw_minimal()
    body = raw["periods"]["FY2026Q3"]
    for name in ("operating_cost", "parent_equity", "period_end"):
        body.pop(name)
    proc = _run_json(_dump_raw(raw, tmp_path), "--period", "FY2026Q3")
    assert proc.returncode == 1
    assert "拒绝计算" in proc.stderr and "blocking" in proc.stderr
    for name in ("operating_cost", "parent_equity", "period_end"):
        assert name in proc.stderr, name
    assert "毛利率" not in proc.stdout                     # 缺 blocking → 一个数都不算


def test_raw_null_blocking_value_counts_as_missing(tmp_path):
    raw = _raw_minimal()
    raw["periods"]["FY2026Q3"]["total_shares"] = {"v": None, "unit": "shares"}   # null 不要求 locator
    proc = _run_json(_dump_raw(raw, tmp_path), "--period", "FY2026Q3")
    assert proc.returncode == 1 and "total_shares" in proc.stderr
    assert "毛利率" not in proc.stdout


def test_raw_period_not_present_exits_1(tmp_path):
    proc = _run_json(_dump_raw(_raw_minimal(), tmp_path), "--period", "FY2024Q3")
    assert proc.returncode == 1
    assert "periods 里没有这个期间" in proc.stderr


def test_raw_hk_quarter_missing_total_shares_exempted(tmp_path):
    """港股季报（Q3）只披露加权平均股数 → total_shares 不阻断，降级出核心指标。"""
    mod = load("calc_verify")
    for how in ("omit", "null"):
        raw = _raw_hk_quarter(how)
        assert mod.missing_blocking_fields(raw, "FY2026Q3") == [], how
        proc = _run_json(_dump_raw(raw, tmp_path, f"hk_{how}.json"), "--period", "FY2026Q3")
        assert proc.returncode == 0, (how, proc.stderr)
        assert "毛利率: (1600.0-160.0)/1600.0 = 90.00%" in proc.stdout, how
        assert "total_shares" in proc.stdout and "市值" in proc.stdout and "PB" in proc.stdout, how


def test_raw_hk_quarter_missing_both_shares_still_blocked(tmp_path):
    raw = _raw_hk_quarter("omit")
    raw["periods"]["FY2026Q3"].pop("weighted_avg_shares")
    assert "total_shares" in load("calc_verify").missing_blocking_fields(raw, "FY2026Q3")
    proc = _run_json(_dump_raw(raw, tmp_path), "--period", "FY2026Q3")
    assert proc.returncode == 1 and "total_shares" in proc.stderr
    assert "毛利率" not in proc.stdout


def test_raw_hk_h1_missing_total_shares_still_blocked(tmp_path):
    """H1（半年报）不在豁免范围：即使有加权平均股数也阻断。"""
    raw = _raw_hk_quarter("omit")
    raw["periods"]["FY2026H1"]["weighted_avg_shares"] = {
        "v": 100.0e8, "unit": "shares",
        "locator": {"tier": "line", "file": "2026_h1.txt", "line": 10, "quote": "加权平均股数"}}
    assert "total_shares" in load("calc_verify").missing_blocking_fields(raw, "FY2026H1")
    proc = _run_json(_dump_raw(raw, tmp_path), "--period", "FY2026H1")
    assert proc.returncode == 1 and "total_shares" in proc.stderr
    assert "毛利率" not in proc.stdout


def test_raw_cn_quarter_missing_total_shares_still_blocked(tmp_path):
    """非港股（cn）不享受豁免：有加权平均股数也阻断。"""
    raw = _raw_minimal()
    raw["periods"]["FY2026Q3"].pop("total_shares")
    assert "total_shares" in load("calc_verify").missing_blocking_fields(raw, "FY2026Q3")
    proc = _run_json(_dump_raw(raw, tmp_path), "--period", "FY2026Q3")
    assert proc.returncode == 1 and "total_shares" in proc.stderr
    assert "毛利率" not in proc.stdout


def test_raw_hk_quarter_total_revenue_only_passes_gate(tmp_path):
    """港股只披露「收入」一行（腾讯 2026Q3 实盘形状）：收入行认 total_revenue，不因缺 operating_revenue 阻断。"""
    raw = _raw_hk_quarter("omit")
    body = raw["periods"]["FY2026Q3"]
    body["total_revenue"] = body.pop("operating_revenue")
    assert load("calc_verify").missing_blocking_fields(raw, "FY2026Q3") == []
    proc = _run_json(_dump_raw(raw, tmp_path), "--period", "FY2026Q3")
    assert proc.returncode == 0, proc.stderr
    assert "收入口径: total_revenue（hk：营业总收入优先）" in proc.stdout
    assert "毛利率: (1600.0-160.0)/1600.0 = 90.00%" in proc.stdout


def test_raw_hk_quarter_operating_revenue_only_falls_back(tmp_path):
    """港股只备 operating_revenue：不阻断，但提示行要写明回落（不能冒充营业总收入口径）。"""
    raw = _raw_hk_quarter("omit")
    raw["periods"]["FY2026Q3"].pop("total_revenue", None)
    assert load("calc_verify").missing_blocking_fields(raw, "FY2026Q3") == []
    proc = _run_json(_dump_raw(raw, tmp_path), "--period", "FY2026Q3")
    assert proc.returncode == 0, proc.stderr
    assert "回落营业收入" in proc.stdout


def test_raw_cn_quarter_total_revenue_only_is_blocked(tmp_path):
    """A 股不能拿营业总收入顶营业收入（差财务子公司利息，D1 判例）→ 仍按 operating_revenue 阻断。"""
    raw = _raw_minimal()
    body = raw["periods"]["FY2026Q3"]
    body["total_revenue"] = body.pop("operating_revenue")
    assert "operating_revenue" in load("calc_verify").missing_blocking_fields(raw, "FY2026Q3")
    proc = _run_json(_dump_raw(raw, tmp_path), "--period", "FY2026Q3")
    assert proc.returncode == 1 and "operating_revenue" in proc.stderr
    assert "毛利率" not in proc.stdout


def test_raw_no_market_defaults_to_cn_strict(tmp_path):
    """缺 meta.market 时按 cn 从严：只有 total_revenue 的包要阻断。"""
    raw = _raw_minimal()
    raw["meta"].pop("market")
    body = raw["periods"]["FY2026Q3"]
    body["total_revenue"] = body.pop("operating_revenue")
    assert "operating_revenue" in load("calc_verify").missing_blocking_fields(raw, "FY2026Q3")


def test_raw_locator_line_tier_requires_file_line_quote():
    mod = load("calc_verify")
    raw = _raw_minimal()
    loc = raw["periods"]["FY2026Q3"]["operating_revenue"]["locator"]
    loc.pop("line")
    errs = mod.validate_raw_inputs(raw)
    assert any("operating_revenue" in e and "line" in e for e in errs)
    loc["line"] = 0
    assert any("正整数 line" in e for e in mod.validate_raw_inputs(raw))
    loc.update({"line": 3, "file": "", "quote": ""})
    errs = mod.validate_raw_inputs(raw)
    assert any("必须给 file" in e for e in errs)
    assert any("必须给 quote" in e for e in errs)


def test_raw_locator_section_tier_accepts_no_line_and_requires_six_chars():
    mod = load("calc_verify")
    raw = _raw_minimal()
    cell = raw["periods"]["FY2026Q3"]["operating_revenue"]
    cell["locator"] = {"tier": "section", "section": "合并利润表", "quote": "营业收入 130,971"}
    assert mod.validate_raw_inputs(raw) == []                       # 无 line 也接受
    cell["locator"]["quote"] = "营业收"
    assert any("≥6 字" in e for e in mod.validate_raw_inputs(raw))
    cell["locator"].pop("section")
    assert any("必须给 section" in e for e in mod.validate_raw_inputs(raw))


def test_raw_cli_accepts_section_locators_end_to_end(tmp_path):
    raw = _raw_minimal()
    for body in raw["periods"].values():
        for name, entry in body.items():
            if name != "period_end":
                entry["locator"] = {"tier": "section", "section": "合并报表", "quote": "原文片段六字以上"}
    proc = _run_json(_dump_raw(raw, tmp_path), "--period", "FY2026Q3")
    assert proc.returncode == 0, proc.stderr
    assert "毛利率: (1600.0-160.0)/1600.0 = 90.00%" in proc.stdout


def test_raw_section_locator_maps_to_source_anchor_section():
    mod = load("calc_verify")
    raw = _raw_minimal()
    raw["periods"]["FY2026Q3"]["operating_revenue"]["locator"] = {
        "tier": "section", "section": "合并利润表", "quote": "营业收入 130,971"}
    src = mod.raw_to_bundle(raw)["fields"]["operating_revenue"]["values"]["FY2026Q3"]["source"]
    assert src["tier"] == "L1" and src["anchor"] == "section" and src["section"] == "合并利润表"
    assert "line" not in src


def test_raw_units_convert_to_same_yi_as_bundle():
    """raw 用 CNY_mn / shares 写，换算后与 CNY 基本单位写的 bundle 取数逐项相等。"""
    mod = load("calc_verify")
    raw = _raw_minimal()
    for body in raw["periods"].values():
        for name, entry in body.items():
            if name in ("period_end", "basic_eps", "total_shares", "weighted_avg_shares"):
                continue
            entry["unit"] = "CNY_mn"
            entry["v"] = entry["v"] / 1e6
    got = mod.extract_period_inputs(mod.raw_to_bundle(raw), "FY2026Q3")
    assert got == mod.extract_period_inputs(_bundle_minimal(), "FY2026Q3")


def test_raw_to_bundle_normalizes_mixed_units_across_periods():
    """同一字段跨期间混用 CNY_mn 与 CNY_k 时，raw_to_bundle 必须按单位系数换算对齐，不得静默差 1000 倍。"""
    mod = load("calc_verify")
    raw = _raw_minimal()
    # raw_minimal 默认均为 CNY：把 FY2025Q3 保持 CNY_mn，把 FY2026Q3 改成 CNY_k
    q3_base = raw["periods"]["FY2025Q3"]["operating_revenue"]
    q3_cur = raw["periods"]["FY2026Q3"]["operating_revenue"]
    base_yuan = q3_base["v"]
    cur_yuan = q3_cur["v"]
    q3_base["unit"] = "CNY_mn"
    q3_base["v"] = base_yuan / 1e6
    q3_cur["unit"] = "CNY_k"
    q3_cur["v"] = cur_yuan / 1e3

    bundle = mod.raw_to_bundle(raw)
    got = mod.extract_period_inputs(bundle, "FY2026Q3")
    assert got["rev"] == pytest.approx(cur_yuan / 1e8, rel=1e-6)
    assert got["rev_prev"] == pytest.approx(base_yuan / 1e8, rel=1e-6)


def test_raw_rejects_unknown_field_and_bad_unit():
    mod = load("calc_verify")
    raw = _raw_minimal()
    raw["periods"]["FY2026Q3"]["TotalOperatingRevenue"] = {
        "v": 1.0, "unit": "CNY", "locator": {"tier": "line", "file": "x.txt", "line": 1, "quote": "x"}}
    assert any("TotalOperatingRevenue" in e for e in mod.validate_raw_inputs(raw))
    raw = _raw_minimal()
    raw["periods"]["FY2026Q3"]["operating_cost"]["unit"] = "USD_mn"
    assert any("USD_mn" in e for e in mod.validate_raw_inputs(raw))


def test_raw_nonstandard_period_key_rejected():
    mod = load("calc_verify")
    raw = _raw_minimal()
    raw["periods"]["2026-Q3"] = {"operating_revenue": {"v": 1.0, "unit": "CNY",
                                                       "locator": {"tier": "line", "file": "x", "line": 1, "quote": "x"}}}
    assert any("期间键" in e for e in mod.validate_raw_inputs(raw))


def test_raw_derived_marker_skips_self_proving_shares_reconcile(tmp_path):
    raw = _raw_minimal()
    raw["periods"]["FY2026Q3"]["weighted_avg_shares"]["derived"] = True
    out = _run_json(_dump_raw(raw, tmp_path), "--period", "FY2026Q3").stdout
    assert "SKIP（加权平均股数由 EPS 反推，自证无效）" in out
    assert "✓容差内" not in out


def test_raw_segments_arg_pairs_by_name_skips_sub_items_and_missing_base():
    mod = load("calc_verify")
    raw = _raw_minimal()
    raw["segments"] = {
        "FY2025Q3": [{"name": "A", "revenue": {"v": 600.0e8, "unit": "CNY"}},
                     {"name": "B", "revenue": {"v": 400.0e8, "unit": "CNY"}},
                     {"name": "B-子", "revenue": {"v": 100.0e8, "unit": "CNY"}, "is_sub": True}],
        "FY2026Q3": [{"name": "A", "revenue": {"v": 700.0e8, "unit": "CNY"}},
                     {"name": "B", "revenue": {"v": 500.0e8, "unit": "CNY"}},
                     {"name": "C", "revenue": {"v": 30.0e8, "unit": "CNY"}}],
    }
    assert mod.raw_segments_arg(raw, "FY2026Q3") == "A:600.0,700.0;B:400.0,500.0"
    assert mod.raw_segments_arg(raw, "FY2026Q1") is None          # 没有上期分部 → 不造


def test_raw_segment_structure_errors_are_reported():
    mod = load("calc_verify")
    raw = _raw_minimal()
    raw["segments"] = {"FY2026Q3": [{"name": "", "revenue": {"v": 1.0, "unit": "CNY"}}]}
    errs = mod.validate_raw_inputs(raw)
    assert any("segments[FY2026Q3][0].name 缺失" in e for e in errs)
    assert any("revenue.locator" in e for e in errs)


def test_raw_cli_with_segments_prints_segment_block(tmp_path):
    raw = _raw_minimal()
    def seg(name, cur, prev):
        return {"name": name, "revenue": {"v": cur, "unit": "CNY", "locator": {"tier": "line", "file": "x.txt", "line": 5, "quote": "分部收入"}}}
    raw["segments"] = {"FY2025Q3": [seg("A", 600.0e8, 600.0e8), seg("B", 400.0e8, 400.0e8)],
                       "FY2026Q3": [seg("A", 700.0e8, 700.0e8), seg("B", 500.0e8, 500.0e8)]}
    proc = _run_json(_dump_raw(raw, tmp_path), "--period", "FY2026Q3")
    assert proc.returncode == 0, proc.stderr
    assert "分部 YoY + 增量贡献率" in proc.stdout and "A: 600.0 → 700.0" in proc.stdout


def test_calc_verify_blocking_fields_match_requirements():
    """blocking 表与需求单同源：需求单 §零 里 severity=blocking 的字段集合必须与代码常量一致。"""
    mod = load("calc_verify")
    declared = {item["field"] for item in _requirements()["required"]
                if "field" in item and item.get("severity", "blocking") == "blocking"}
    assert declared == set(mod.BLOCKING_FIELDS)
    assert len(mod.BLOCKING_FIELDS) == 7          # 第 8 项 period_end 是期内保留键，不是标准字段


def test_calc_verify_formula_functions_not_duplicated():
    """硬断言：公式函数在 scripts/*.py 里各只有一份定义，raw 模块只做形状转换不复制公式，且 calc_verify 统一暴露。"""
    mod = load("calc_verify")
    all_src = "\n".join(p.read_text(encoding="utf-8") for p in sorted(SCRIPTS.glob("*.py")))
    raw_src = (SCRIPTS / "_raw_inputs.py").read_text(encoding="utf-8")
    for name in ("calc_gross_margin", "calc_fcf", "calc_segment_metrics", "calc_single_quarter",
                 "calc_core_profit", "extract_period_inputs", "bundle_series_summary"):
        assert all_src.count(f"def {name}(") == 1, name
        assert f"def {name}(" not in raw_src, f"_raw_inputs.py 不得复制公式 {name}"
        assert callable(getattr(mod, name)), f"calc_verify 必须暴露 {name}"
    assert all_src.count("def raw_to_bundle(") == 1
    assert callable(getattr(mod, "raw_to_bundle"))


# ================================================================ 五条会计恒等式硬闸（阶段2）
# ---- 任一 FAIL → exit 1 且点名编号（不出报告）；缺数据 → SKIP（打印原因）；--no-strict → 首行 WARNING ----

def _identity_lines(stdout):
    return [l for l in stdout.splitlines() if re.match(r"^(PASS|SKIP|FAIL) \d ", l)]


def _identity_status(stdout):
    return {int(line.split()[1]): line.split()[0] for line in _identity_lines(stdout)}


def _identity_bundle():
    """五条全 PASS 的最小包：毛利/归属/股数/FCF 都对得上，segments 加总等于总营收。"""
    b = _bundle(
        income={"2026Q3": {"operating_revenue": 100.0e8, "total_revenue": 100.0e8,
                           "operating_cost": 60.0e8, "gross_profit": 40.0e8,
                           "net_profit": 21.0e8, "parent_net_profit": 20.0e8,
                           "minority_interest_income": 1.0e8,
                           "basic_eps": 2.0, "weighted_avg_shares": 10.0e8}},
        cashflow={"2026Q3": {"operating_cash_flow": 30.0e8, "capital_expenditure": 5.0e8,
                             "free_cash_flow": 25.0e8}},
    )
    b["segments"] = {"2026Q3": [
        {"name": "A", "revenue": {"v": 60.0e8, "unit": "CNY"}},
        {"name": "B", "revenue": {"v": 40.0e8, "unit": "CNY"}},
        {"name": "A-子项", "is_sub": True, "revenue": {"v": 5.0e8, "unit": "CNY"}},   # 子项不计入加总
    ]}
    return b


def test_identities_all_pass_and_section_is_appended_last(tmp_path):
    proc = _run_calc(_dump_bundle(_identity_bundle(), tmp_path))
    assert proc.returncode == 0, proc.stderr
    assert _identity_status(proc.stdout) == {1: "PASS", 2: "PASS", 3: "PASS", 4: "PASS", 5: "PASS"}
    # 新段只追加在全部既有输出之后（原有打印一行不动）
    assert proc.stdout.index("== 序列速览") < proc.stdout.index("== 会计恒等式（硬闸） ==")
    assert proc.stdout.count("== 会计恒等式（硬闸） ==") == 1


@pytest.mark.parametrize("field, period_value, want_no", [
    ("gross_profit", 30.0e8, 1),                   # 毛利：100−60=40 ≠ 30
    ("minority_interest_income", 3.0e8, 2),        # 归属：20+3=23 ≠ 21
    ("weighted_avg_shares", 12.0e8, 3),            # 股数：20/2=10 ≠ 12
])
def test_identity_fail_exits_1_and_names_number(tmp_path, field, period_value, want_no):
    b = _identity_bundle()
    b["fields"][field]["values"]["2026Q3"]["value"] = period_value
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert proc.returncode == 1
    fails = [l for l in _identity_lines(proc.stdout) if l.startswith("FAIL")]
    assert [l.split()[1] for l in fails] == [str(want_no)]
    assert "== 拆解核验 ==" not in proc.stdout         # FAIL 时不出一行报告
    assert "恒等式失败 1 条" in proc.stderr


def test_identity_4_segments_sum_beyond_three_percent_fails(tmp_path):
    b = _identity_bundle()
    b["segments"]["2026Q3"][0]["revenue"]["v"] = 50.0e8      # 50+40=90 vs 100 → 偏差 10% > 3%
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert proc.returncode == 1
    assert [l.split()[1] for l in _identity_lines(proc.stdout) if l.startswith("FAIL")] == ["4"]


def test_identity_4_within_three_percent_passes(tmp_path):
    b = _identity_bundle()
    b["segments"]["2026Q3"][0]["revenue"]["v"] = 58.0e8      # 58+40=98 vs 100 → 2% ≤ 3%
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert proc.returncode == 0, proc.stderr
    assert _identity_status(proc.stdout)[4] == "PASS"


def test_identity_5_uses_independent_fcf_anchor_and_catches_tampered_ocf(tmp_path):
    b = _identity_bundle()
    b["fields"]["operating_cash_flow"]["values"]["2026Q3"]["value"] = 40.0e8   # 40−|5|=35 ≠ 披露 25
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert proc.returncode == 1
    fail = next(l for l in _identity_lines(proc.stdout) if l.startswith("FAIL 5"))
    assert "左值=3500000000.00" in fail and "右值=2500000000.00" in fail


def test_identity_5_skips_when_cash_capex_missing_never_uses_accrual(tmp_path):
    """现金口径 capex 缺、只有计提口径 + 有 FCF 披露值 → SKIP（不许拿计提口径顶替）。"""
    b = _identity_bundle()
    b["fields"]["capital_expenditure"]["values"]["2026Q3"]["value"] = None
    b["fields"].setdefault("capital_expenditure_accrual", {"unit": "CNY", "cumulative": True, "values": {}})
    b["fields"]["capital_expenditure_accrual"]["values"]["2026Q3"] = {"value": 9.0e8}
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert proc.returncode == 0, proc.stderr
    line = next(l for l in _identity_lines(proc.stdout) if l.startswith("SKIP 5"))
    assert "不拿计提口径顶替" in line


def test_identities_skip_lines_name_reason_when_inputs_missing(tmp_path):
    b = _bundle(income={"2026Q3": {"operating_revenue": 100.0e8, "operating_cost": 60.0e8}})
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert proc.returncode == 0, proc.stderr
    assert _identity_status(proc.stdout) == {1: "SKIP", 2: "SKIP", 3: "SKIP", 4: "SKIP", 5: "SKIP"}
    for line in _identity_lines(proc.stdout):
        assert len(line.split()) > 3, line      # `SKIP <编号> <原因>`：原因不许空


def test_identity_3_skips_when_weighted_shares_are_derived(tmp_path):
    b = _identity_bundle()
    b["fields"]["weighted_avg_shares"]["derived"] = True        # 由归母÷EPS 反推 → 自证无效
    proc = _run_calc(_dump_bundle(b, tmp_path))
    assert proc.returncode == 0, proc.stderr
    assert any(l.startswith("SKIP 3") and "自证无效" in l for l in _identity_lines(proc.stdout))


def test_identity_4_reads_segments_from_raw_inputs(tmp_path):
    raw = _raw_minimal()
    raw["periods"]["FY2026Q3"]["total_revenue"] = {
        "v": 1600.0e8, "unit": "CNY",
        "locator": {"tier": "line", "file": "2026_q3.txt", "line": 20, "quote": "营业总收入"}}
    raw["segments"] = {"FY2026Q3": [
        {"name": "A", "revenue": {"v": 600.0e8, "unit": "CNY",
                                  "locator": {"tier": "line", "file": "x.txt", "line": 5, "quote": "分部收入"}}},
        {"name": "B", "revenue": {"v": 400.0e8, "unit": "CNY",
                                  "locator": {"tier": "line", "file": "x.txt", "line": 6, "quote": "分部收入"}}}]}
    proc = _run_json(_dump_raw(raw, tmp_path), "--period", "FY2026Q3")
    assert proc.returncode == 1
    assert [l.split()[1] for l in _identity_lines(proc.stdout) if l.startswith("FAIL")] == ["4"]


def test_identities_no_strict_warns_on_first_line_and_exits_0(tmp_path):
    b = _identity_bundle()
    b["fields"]["gross_profit"]["values"]["2026Q3"]["value"] = 30.0e8    # 严格模式必 FAIL
    proc = _run_json(_dump_bundle(b, tmp_path), "--period", "2026Q3", "--no-strict")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines()[0] == "WARNING: 恒等式未校验"
    assert "== 会计恒等式" not in proc.stdout          # 跳过判定，也就不打判定段


def test_identities_not_run_for_pure_cli_arguments():
    """没有数据包/raw 输入时没有可比对的原始披露 → 不打恒等式段，也不因此 exit 1。"""
    proc = subprocess.run([sys.executable, str(SCRIPTS / "calc_verify.py"),
                           "--rev", "100", "--cost", "60", "--np", "20", "--eps", "2", "--shares", "10"],
                          capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert "== 会计恒等式" not in proc.stdout


# ================================================================ 阶段4：断言共用层
# ---- 断言定义只此一份；accept_report（本机）与 lint_report（跨环境）同源同结论 ----

def _parse_accept(stdout):
    got = {}
    for line in stdout.splitlines():
        parts = line.split(None, 2)
        if len(parts) >= 2 and parts[0] in ("PASS", "FAIL", "SKIP", "WARN"):
            got[parts[1]] = (parts[0], parts[2] if len(parts) > 2 else "")
    return got


def _run_lint(md_path, *extra):
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "lint_report.py"), "--md", str(md_path), *extra],
        capture_output=True, text=True)


def _run_accept(md_path, *extra):
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "accept_report.py"), "--md", str(md_path), *extra],
        capture_output=True, text=True)


def test_check_h7_defined_in_exactly_one_script():
    """断言定义只此一份：全仓 `def check_h7` 只许出现在 report_assertions.py。"""
    hits = [p.name for p in sorted(SCRIPTS.glob("*.py"))
            if "def check_h7" in p.read_text(encoding="utf-8")]
    assert hits == ["report_assertions.py"]


def test_report_assertions_returns_code_first(tmp_path):
    mod = load("report_assertions")
    md = tmp_path / "测试_2026Q3_拆解.md"
    results = mod.check(make_report(), True, md_path=md)
    assert [c for c, _, _ in results] == ["H1", "H3", "H4", "H5", "H7", "H8", "Q1", "Q2", "Q3", "W1", "W2", "F2", "F3"]
    assert {st for _, st, _ in results} <= {"PASS", "FAIL", "SKIP", "WARN"}


def test_accept_report_check_report_keeps_status_first(tmp_path):
    """旧调用方拿到的仍是 (状态, 编号, 说明)，不因抽出共用层而换序。"""
    mod = load("accept_report")
    results = mod.check_report(make_report(), True, md_path=tmp_path / "测试_2026Q3_拆解.md")
    assert results[0][:2] == ("PASS", "H1")


def test_lint_and_accept_agree_on_core_and_substance_gates(tmp_path):
    """同一份草稿：除 H8 外两个执行器逐条同结论；H8 本机 PASS、lint 默认 cloud 模式 SKIP。

    F3 两端都要求正证据，只是默认取证形态不同：accept_report / lint --mode local 认 `.py` 自算留痕；
    lint --mode cloud 认手算台账或 calc_verify.py 命令+算式，同样 PASS。
    """
    write_transcript(tmp_path / "transcripts" / "00700", "2026Q3_transcript.md")
    md = tmp_path / "测试_2026Q3_拆解.md"
    md.write_text(make_report(calls=["[call 2026Q3 00:12]"]), encoding="utf-8")
    (tmp_path / "CHARTS-X.md").write_text("- 图一\n", encoding="utf-8")
    acc = _run_accept(md)
    lint = _run_lint(md, "--json")
    assert acc.returncode == 0, acc.stdout + acc.stderr
    assert lint.returncode == 0, lint.stdout + lint.stderr
    a = _parse_accept(acc.stdout)
    n = {r["code"]: (r["status"], r["desc"]) for r in json.loads(lint.stdout)}
    assert a["H8"][0] == "PASS"                       # 本机有转写 → PASS
    assert n["H8"][0] == "SKIP"                       # lint 默认 cloud 模式不探本机路径 → SKIP
    for code in ("H1", "H3", "H4", "H5", "H7", "Q1", "Q2", "Q3", "W1", "W2", "F2"):
        assert a[code] == n[code], code
    assert a["F3"][0] == "PASS" and n["F3"][0] == "PASS", (a["F3"], n["F3"])


def test_lint_h8_is_skip_in_cloud_and_checked_in_local_mode(tmp_path):
    """lint --mode cloud 不探本机转写目录（H8 SKIP）；--mode local 校验转写留档（PASS/FAIL）并要求 .py。"""
    write_transcript(tmp_path / "transcripts", "2026Q3_transcript.md")
    md = tmp_path / "测试_2026Q3_拆解.md"
    md.write_text(make_report(calls=["[call 2026Q3 00:12]"], company=None), encoding="utf-8")
    assert _parse_accept(_run_accept(md).stdout)["H8"][0] == "PASS"
    lint_cloud = _run_lint(md, "--mode", "cloud", "--json")
    assert lint_cloud.returncode == 0, lint_cloud.stdout + lint_cloud.stderr
    h8_cloud = next(r for r in json.loads(lint_cloud.stdout) if r["code"] == "H8")
    assert h8_cloud["status"] == "SKIP" and "跨环境" in h8_cloud["desc"]

    lint_local = _run_lint(md, "--mode", "local", "--transcripts-dir", str(tmp_path / "transcripts"), "--json")
    assert lint_local.returncode == 0, lint_local.stdout + lint_local.stderr
    rows_local = {r["code"]: r["status"] for r in json.loads(lint_local.stdout)}
    assert rows_local["H8"] == "PASS" and rows_local["F3"] == "PASS"


def test_lint_fails_on_missing_falsify_section_and_names_h7(tmp_path):
    """缺证伪表：两个执行器都 FAIL、都点名 H7、退出码都 1。"""
    text = make_report().replace("### 5.1 判断—证伪对照表", "### 判断清单（无表）")
    md = tmp_path / "测试_2026Q3_拆解.md"
    md.write_text(text, encoding="utf-8")
    acc = _run_accept(md)
    lint = _run_lint(md, "--json")
    assert acc.returncode == 1 and lint.returncode == 1
    a = _parse_accept(acc.stdout)
    n = {r["code"]: (r["status"], r["desc"]) for r in json.loads(lint.stdout)}
    assert a["H7"][0] == "FAIL" and "证伪对照表" in a["H7"][1]
    assert n["H7"] == a["H7"]


def test_lint_has_no_accept_file_option_and_cloud_ignores_transcripts_dir(tmp_path):
    """lint 不写 ACCEPT 文件、拒绝 --out；--mode cloud 即使传了 --transcripts-dir 也仍 H8 SKIP。"""
    md = tmp_path / "测试_2026Q3_拆解.md"
    md.write_text(make_report(calls=["[call 2026Q3 00:12]"], company=None), encoding="utf-8")
    assert _run_lint(md).returncode == 0
    assert not list(tmp_path.glob("ACCEPT*"))
    assert _run_lint(md, "--out", str(tmp_path / "ACCEPT.md")).returncode == 2
    assert not (tmp_path / "ACCEPT.md").exists()
    cloud_with_dir = _run_lint(md, "--mode", "cloud", "--transcripts-dir", str(tmp_path / "nope"), "--json")
    assert cloud_with_dir.returncode == 0
    assert next(r for r in json.loads(cloud_with_dir.stdout) if r["code"] == "H8")["status"] == "SKIP"


def test_accept_report_out_and_metrics_json_unchanged(tmp_path):
    """薄壳仍负责 ACCEPT 落盘与侧车 JSON，字段与改造前一致。"""
    md = tmp_path / "测试_2026Q3_拆解.md"
    md.write_text(make_report(), encoding="utf-8")
    accept = tmp_path / "ACCEPT.md"
    sidecar = tmp_path / "m.json"
    proc = _run_accept(md, "--out", str(accept), "--metrics-json", str(sidecar))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    body = accept.read_text(encoding="utf-8")
    assert body.startswith("ACCEPT 验收记录\n") and "SUMMARY: PASS=" in body
    payload = json.loads(sidecar.read_text(encoding="utf-8"))
    assert payload["l0_fail"] == 0 and payload["exit"] == 0
    assert set(payload) == {"report", "l0_pass", "l0_fail", "exit", "skill_version", "timestamp"}


# ================================================================ 阶段5：最小可移植子集清单 + 按需配图 F2
# ---- cloud-manifest.txt 清单；无配图清单（未传 --charts）不阻断，F2 判 SKIP ----

MANIFEST = SKILL_DIR / "cloud-manifest.txt"
# 本机专属与历史归档：本机编排、本机 ACCEPT 落盘器、历史判例、HTML 渲染——最小可移植子集一律不带
MANIFEST_EXCLUDED = (
    "references/local-orchestration.md",
    "references/archive/cases-1031.md",
    "references/archive/cases-1126.md",
    "scripts/accept_report.py",
    "scripts/build_report_html.py",
)
# 清单立身之本：少一项最小可移植子集就跑不动 lint / calc_verify / validate_market
MANIFEST_REQUIRED = {
    "SKILL.md",
    "data-requirements.md",
    "markets/cn/requirements.md",
    "markets/hk/requirements.md",
    "markets/us/requirements.md",
    "templates/report-template.md",
    "references/raw_inputs.md",
    "references/rules-numeric.md",
    "references/rules-methodology.md",
    "references/report-narrative.md",
    "adapters/us-megacap.md",
    "adapters/financial-subsidiary.md",
    "adapters/cyclical-and-liquor.md",
    "adapters/deep-interactive.md",
    "adapters/incremental-check.md",
    "adapters/retail-chain-media.md",
    "scripts/_transcript_util.py",
    "scripts/calc_verify.py",
    "scripts/market_specs.py",
    "scripts/validate_market.py",
    "scripts/report_assertions.py",
    "scripts/lint_report.py",
    "examples/sample-bundle.json",
    "examples/cloud-report-sample.md",
}


def manifest_lines():
    """清单有效行（一行一个相对路径；空行不算）。"""
    return [l.strip() for l in MANIFEST.read_text(encoding="utf-8").splitlines() if l.strip()]


def copy_manifest_tree(dst):
    """只把 manifest 里点名的文件按原相对路径拷进 dst（模拟云端拿到的那一份）。"""
    for rel in manifest_lines():
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SKILL_DIR / rel, target)
    return dst


def test_cloud_manifest_every_line_exists():
    """清单自校验①：每行都是 skill 目录下真实存在的文件，且无重复行。"""
    lines = manifest_lines()
    assert lines
    assert len(lines) == len(set(lines)), "清单有重复行"
    missing = [rel for rel in lines if not (SKILL_DIR / rel).is_file()]
    assert missing == []


def test_cloud_manifest_covers_required_entries():
    """清单自校验②：云端跑通的必需项一个不少（含 import 依赖与模板）。"""
    assert MANIFEST_REQUIRED <= set(manifest_lines())


def test_cloud_manifest_excludes_local_only_entries():
    """清单自校验③：本机专属文件既不在路径里，也不以 basename/通配形式混入。"""
    text = MANIFEST.read_text(encoding="utf-8")
    lines = set(manifest_lines())
    for rel in MANIFEST_EXCLUDED:
        assert rel not in lines
        assert Path(rel).name not in text
    assert "*" not in text  # 清单是逐文件点名的，不许用通配扩大边界


def copy_shared_core(dst):
    """把 invest-shared 核心共享层拷入 dst（模拟云端与业务 skill 同级的共享基础层）。"""
    src = SKILL_DIR.parent / "invest-shared"
    (dst / "scripts").mkdir(parents=True, exist_ok=True)
    shutil.copy2(src / "standard-fields.json", dst / "standard-fields.json")
    for py in sorted((src / "scripts").glob("*.py")):
        shutil.copy2(py, dst / "scripts" / py.name)
    return dst


def test_cloud_manifest_subset_runs_lint_in_empty_dir(tmp_path):
    """云端模拟：只拷清单文件 + invest-shared 核心层进空目录，lint、validate_market 与 calc_verify 均能跑通；本机 accept_report 不在里面。"""
    copy_shared_core(tmp_path / "invest-shared")
    cloud = copy_manifest_tree(tmp_path / "cloud")
    assert (cloud / "scripts" / "calc_verify.py").is_file()
    assert not (cloud / "scripts" / "accept_report.py").exists()
    calc_proc = subprocess.run(
        [sys.executable, "scripts/calc_verify.py", "examples/sample-bundle.json", "--period", "2026Q3"],
        cwd=str(cloud), capture_output=True, text=True)
    assert calc_proc.returncode == 0, calc_proc.stdout + calc_proc.stderr
    assert "== 拆解核验 ==" in calc_proc.stdout
    md = cloud / "测试_2026Q3_拆解.md"
    md.write_text(make_report(), encoding="utf-8")
    proc = subprocess.run([sys.executable, "scripts/lint_report.py", "--md", md.name],
                          cwd=str(cloud), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    rows = {line.split()[1]: line for line in proc.stdout.splitlines()
            if line.split() and line.split()[0] in ("PASS", "FAIL", "SKIP")}
    assert rows["F2"].startswith("SKIP  F2 ") and "无配图清单" in rows["F2"]
    assert "LINT: PASS=" in proc.stdout and "exit=0" in proc.stdout
    vm_proc = subprocess.run([sys.executable, "scripts/validate_market.py", "examples/sample-bundle.json"],
                             cwd=str(cloud), capture_output=True, text=True)
    assert vm_proc.returncode == 0, vm_proc.stdout + vm_proc.stderr
    assert "0 ERROR, 0 WARN, 0 缺口" in vm_proc.stdout


def test_lint_f2_without_charts_is_skip_not_fail(tmp_path):
    """lint 侧：未传 --charts 且同目录无 CHARTS-*.md → F2 SKIP，退出码仍 0。"""
    md = tmp_path / "测试_2026Q3_拆解.md"
    md.write_text(make_report(), encoding="utf-8")
    plain = _run_lint(md)
    assert plain.returncode == 0, plain.stdout + plain.stderr
    assert "SKIP  F2 无配图清单" in plain.stdout
    assert "LINT: " in plain.stdout and "FAIL=0" in plain.stdout
    js = _run_lint(md, "--json")
    assert js.returncode == 0
    f2 = next(r for r in json.loads(js.stdout) if r["code"] == "F2")
    assert f2["status"] == "SKIP" and "无配图清单" in f2["desc"]


def test_lint_f2_explicit_missing_charts_still_fails(tmp_path):
    """`--charts` 显式指了却读不到 → 仍判 FAIL、退出码 1。"""
    md = tmp_path / "测试_2026Q3_拆解.md"
    md.write_text(make_report(), encoding="utf-8")
    proc = _run_lint(md, "--charts", str(tmp_path / "nope.md"), "--json")
    assert proc.returncode == 1, proc.stdout
    f2 = next(r for r in json.loads(proc.stdout) if r["code"] == "F2")
    assert f2["status"] == "FAIL"


def test_accept_report_f2_skips_when_omitted_and_fails_when_explicit_missing(tmp_path):
    """0 配图不再强迫建空 CHARTS-*.md：未传 --charts 时 accept_report 与 lint_report 均 SKIP F2；显式传错路径才 FAIL。"""
    md = tmp_path / "测试_2026Q3_拆解.md"
    md.write_text(make_report(), encoding="utf-8")
    acc = _run_accept(md)
    assert acc.returncode == 0, acc.stdout
    assert _parse_accept(acc.stdout)["F2"][0] == "SKIP"
    assert _parse_accept(_run_lint(md).stdout)["F2"][0] == "SKIP"
    acc_bad = _run_accept(md, "--charts", str(tmp_path / "nope.md"))
    assert acc_bad.returncode == 1, acc_bad.stdout
    assert _parse_accept(acc_bad.stdout)["F2"][0] == "FAIL"


# ================================================================ D1：依赖不全给人话，不抛裸 traceback
# ---- 只拷 earnings-teardown、没有兄弟 invest-shared → calc_verify 打一行 ERROR 并 exit 2 ----

def test_calc_verify_without_invest_shared_exits_2_with_readable_error(tmp_path):
    lone = tmp_path / "skills" / "earnings-teardown"
    shutil.copytree(SCRIPTS, lone / "scripts",
                    ignore=shutil.ignore_patterns("__pycache__"))
    assert not (tmp_path / "skills" / "invest-shared").exists()      # 兄弟目录确实缺
    proc = subprocess.run([sys.executable, str(lone / "scripts" / "calc_verify.py")],
                          capture_output=True, text=True)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    out = proc.stdout + proc.stderr
    assert "缺 invest-shared" in out
    assert "Traceback" not in out and "ModuleNotFoundError" not in out


# ================================================================ D5：calc_verify 入口拦 cumulative 语义
# ---- 最小集三项（balance/market 项）标 cumulative=True → exit 1、点名字段、不出报告段 ----

@pytest.mark.parametrize("field", ["total_assets", "parent_equity", "total_shares"])
def test_calc_verify_rejects_cumulative_true_on_balance_market_fields(tmp_path, field):
    b = _bundle_minimal()
    b["fields"][field]["cumulative"] = True
    p = tmp_path / "bad_cum.json"
    p.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    proc = _run_json(p)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert f"ERROR fields.{field}: cumulative=True" in proc.stderr
    assert "== 拆解核验 ==" not in proc.stdout            # 不出报告段


def test_calc_verify_cumulative_gate_reuses_validate_bundle_judgement(tmp_path):
    """判据只一份：calc_verify 的报错文案与 invest-shared validate_bundle 的逐字相同。"""
    b = _bundle_minimal()
    b["fields"]["total_assets"]["cumulative"] = True
    cv = load("calc_verify")
    errs = cv.cumulative_errors(b)
    assert errs == ["fields.total_assets: cumulative=True，balance 项必须为 False"]
    assert not cv.cumulative_errors(_bundle_minimal())   # 正常包零报错


# ================================================================ D4′：F3 正证据制（跨环境）+ 结构性反造假
# ---- h8_mode="skip"（云端无 Python）：手算台账正证据 → PASS；空节 / 空话 / 脚本声称 均 FAIL 计退出码 ----

def _sec10_body(*body_lines):
    """把 make_report() 的「## 六、」资料链接节正文整体换成 body_lines（标题保留）。"""
    lines = make_report().splitlines()
    i = next(k for k, l in enumerate(lines) if l.startswith("## 六、"))
    j = next((k for k in range(i + 1, len(lines)) if lines[k].startswith("## ")), len(lines))
    return "\n".join(lines[:i + 1] + [""] + list(body_lines) + [""] + lines[j:])


def _sec10_removed():
    """整节删掉（连「## 六、」标题都不写）。"""
    lines = make_report().splitlines()
    i = next(k for k, l in enumerate(lines) if l.startswith("## 六、"))
    j = next((k for k in range(i + 1, len(lines)) if lines[k].startswith("## ")), len(lines))
    return "\n".join(lines[:i] + lines[j:])


def _lint_rows(proc):
    return {parts[1]: (parts[0], parts[2] if len(parts) > 2 else "")
            for parts in (l.split(None, 2) for l in proc.stdout.splitlines())
            if len(parts) >= 2 and parts[0] in ("PASS", "FAIL", "SKIP", "WARN")}


def _write_and_lint(tmp_path, text):
    md = tmp_path / "测试_2026Q3_拆解.md"
    md.write_text(text, encoding="utf-8")
    return _run_lint(md)


def test_lint_f3_passes_with_manual_ledger_in_cross_env(tmp_path):
    """云端无 Python：手算台账（rules 引用 / bc 记录 / 「手算台账」）就是正证据 → PASS，退出码 0。"""
    proc = _write_and_lint(tmp_path, _sec10_body(
        "- 手算台账：`references/rules-numeric.md` §4（核心利润）。",
        "- 算术复核：`calc_B.bc`（bc -l 输出 `calc_B.out`）。"))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PASS  F3" in proc.stdout
    assert "FAIL=0" in proc.stdout


def test_lint_f3_fails_when_section_empty(tmp_path):
    """「## 十、」节为空（标题在、内容零字）= 空节 ≠ 有台账 → FAIL，退出码 1。"""
    proc = _write_and_lint(tmp_path, _sec10_body())
    assert proc.returncode == 1, proc.stdout
    assert _lint_rows(proc)["F3"][0] == "FAIL"
    assert "缺自算留痕/手算台账" in _lint_rows(proc)["F3"][1]


def test_lint_f3_fails_when_section_missing(tmp_path):
    """连「## 十、」节都没有 → FAIL（不再 SKIP），退出码 1。"""
    proc = _write_and_lint(tmp_path, _sec10_removed())
    assert proc.returncode == 1, proc.stdout
    assert _lint_rows(proc)["F3"][0] == "FAIL"
    assert "FAIL=1" in proc.stdout


def test_lint_f3_rejects_blank_claims_without_ledger(tmp_path):
    """「本稿无脚本参与」「以人工计算为准」不指向任何 rules/台账 → 不算正证据 → FAIL。"""
    proc = _write_and_lint(tmp_path, _sec10_body(
        "- 本稿无脚本参与，全部手算。", "- 以人工计算为准。"))
    assert proc.returncode == 1, proc.stdout
    assert _lint_rows(proc)["F3"][0] == "FAIL"
    assert "不算正证据" in _lint_rows(proc)["F3"][1]


def test_lint_f3_fails_on_script_claim_and_names_it(tmp_path):
    """结构性反造假：只声称「calc_verify.py 已执行」而无命令与可复核算式 → FAIL 并点名该脚本。"""
    proc = _write_and_lint(tmp_path, _sec10_body(
        "- 自算核验：`scripts/calc_verify.py` 已执行，全部数字一致。"))
    assert proc.returncode == 1, proc.stdout
    row = _lint_rows(proc)["F3"]
    assert row[0] == "FAIL" and "calc_verify.py" in row[1]
    assert "不算正证据" in row[1]


def test_lint_f3_fails_on_any_py_name_not_just_calc_verify(tmp_path):
    """判据是结构性的：任何 `*.py` 名都算脚本引用（不限于 calc_verify/accept_report 两个原形）。"""
    proc = _write_and_lint(tmp_path, _sec10_body(
        "- 自算留痕：`600519_calc.py` 已跑完，输出见日志。"))
    assert proc.returncode == 1, proc.stdout
    row = _lint_rows(proc)["F3"]
    assert row[0] == "FAIL" and "600519_calc.py" in row[1]


def test_lint_f3_ledger_wins_over_incidental_script_pointer(tmp_path):
    """真实 B 路稿形状：台账齐备 + 留一行「对应脚本实现」说明 → 仍 PASS（正证据优先，不误伤真稿）。"""
    proc = _write_and_lint(tmp_path, _sec10_body(
        "- 手算台账：`references/rules-numeric.md` §2/§3；bc 记录见 `calc_B.bc`。",
        "- 对应脚本实现：`scripts/calc_verify.py`（B 路未携带、未执行）。"))
    assert proc.returncode == 0, proc.stdout
    assert _lint_rows(proc)["F3"][0] == "PASS"


def test_accept_report_f3_stays_strict_in_local_mode(tmp_path):
    """本机执行器（有 Python）判据一字未改：第十节没有 .py 仍 FAIL，有 .py 才 PASS。"""
    md = tmp_path / "测试_2026Q3_拆解.md"
    md.write_text(_sec10_body("- 手算台账：`references/rules-numeric.md` §7。"), encoding="utf-8")
    acc = _run_accept(md)
    assert acc.returncode == 1, acc.stdout
    assert _parse_accept(acc.stdout)["F3"][0] == "FAIL"
    md.write_text(make_report(), encoding="utf-8")
    acc2 = _run_accept(md)
    assert _parse_accept(acc2.stdout)["F3"][0] == "PASS"


def test_lint_f3_passes_with_cloud_calc_verify_cmd_and_formula(tmp_path):
    """云端双正证据②：给出 calc_verify.py 可执行命令 + 可复核算式 → PASS，退出码 0。"""
    proc = _write_and_lint(tmp_path, _sec10_body(
        "- 自算命令：`python3 scripts/calc_verify.py raw_inputs.json --period FY2026Q3`",
        "- 关键算式：毛利率 = (100.00 - 62.00) / 100.00 = 38.00%"))
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert _lint_rows(proc)["F3"][0] == "PASS"


def test_lint_f3_fails_on_bare_calc_verify_cmd_without_formula(tmp_path):
    """仅写 calc_verify.py 命令但无算式（哪怕出现 YYYY-MM-DD 日期）→ FAIL 并点名 calc_verify.py。"""
    proc = _write_and_lint(tmp_path, _sec10_body(
        "- 自算命令：`python3 scripts/calc_verify.py bundle.json`（数据截至 2026-09-30）"))
    assert proc.returncode == 1, proc.stdout
    row = _lint_rows(proc)["F3"]
    assert row[0] == "FAIL" and "calc_verify.py" in row[1]


def test_lint_f3_rejects_local_only_script_in_cloud(tmp_path):
    """云端引用未上云脚本（如 accept_report.py）且无手算台账 → FAIL 并点名该脚本。"""
    proc = _write_and_lint(tmp_path, _sec10_body(
        "- 自算验收：`python3 scripts/accept_report.py --md draft.md`（100.00 - 62.00 = 38.00）"))
    assert proc.returncode == 1, proc.stdout
    row = _lint_rows(proc)["F3"]
    assert row[0] == "FAIL" and "accept_report.py" in row[1]


def test_f3_supports_14_section_template_and_rejects_sec10_silence_only(tmp_path):
    """向后兼容旧 14 节骨架：## 八/十/十三 两端均 PASS；缺 ## 十三、只剩 ## 十、沉默登记时两端均 FAIL。"""
    head = make_report().split("## 五、")[0]
    body_14 = "\n".join([
        head.rstrip(),
        "",
        "## 八、判断与证伪条件",
        "### 8.3 判断—证伪对照表",
        "| 判断 | 证伪条件 | 观察时点 |",
        "|---|---|---|",
        "| 判断1 | 毛利率低于 35.0% | 2026 年报 |",
        "| 判断2 | 销量低于 -5.0% | 2026 年报 |",
        "| 判断3 | 合同负债低于 1.00 亿 | 2027Q1 季报 |",
        "",
        "## 十、沉默登记",
        "- 问了没答：无（本期无未响应追问；2026-09-30）",
        "",
        "## 十一、本次回答了哪些重要问题",
        "1. 疑问甲：已回答。",
        "",
        "## 十二、没答完的问题与建议",
        "| 问题 | 原因 | 建议 |",
        "|---|---|---|",
        "| 无 | 季报未拆明细 | 下期看年报 |",
        "",
        "## 十三、资料链接与自算留痕",
        "- 命令：`python3 scripts/calc_verify.py raw_inputs.json --period FY2026Q3`",
        "- 算式：毛利率 = (100.00 - 62.00) / 100.00 = 38.00%",
        "",
        "## 十四、免责声明",
        "仅供分析。",
    ])
    md = tmp_path / "测试_2026Q3_拆解.md"
    md.write_text(body_14, encoding="utf-8")
    lint_ok = _run_lint(md)
    assert lint_ok.returncode == 0, lint_ok.stdout + lint_ok.stderr
    assert _lint_rows(lint_ok)["F3"][0] == "PASS"
    acc_ok = _run_accept(md)
    assert acc_ok.returncode == 0, acc_ok.stdout + acc_ok.stderr
    assert _parse_accept(acc_ok.stdout)["F3"][0] == "PASS"

    no_sec13 = body_14.split("## 十三、")[0]
    md.write_text(no_sec13, encoding="utf-8")
    lint_bad = _run_lint(md)
    assert lint_bad.returncode == 1, lint_bad.stdout
    assert _lint_rows(lint_bad)["F3"][0] == "FAIL"
    acc_bad = _run_accept(md)
    assert acc_bad.returncode == 1, acc_bad.stdout
    assert _parse_accept(acc_bad.stdout)["F3"][0] == "FAIL"


def test_report_template_aligned_with_assertions():
    """templates/report-template.md 与 v4 四段骨架及实质门对齐，不含隐藏勘查注释或过时节号。"""
    tpl = (SKILL_DIR / "templates" / "report-template.md").read_text(encoding="utf-8")
    for expected in (
        "## 核心结论",
        "## 一、核心议题拆解",
        "## 二、基本盘与财务状况核查",
        "### 3.1 判断—证伪对照表",
        "**管理层沉默登记",
        "### 3.2 完整财务与对标底表",
        "### 3.3 数据引用索引与验算记录",
    ):
        assert expected in tpl, f"report-template.md 缺少 {expected}"
    for stale in (
        "SKILL.md §7.10",
        "SKILL.md §六",
        "### 勘查记录·",
        "### 5.1",
        "### 5.2",
        "## 六、资料链接",
    ):
        assert stale not in tpl, f"report-template.md 残留过时引用或隐藏勘查块 {stale}"


# ================================================================ T3：ir-materials 嵌套布局 + `_L1` 主稿
# ---- check_transcripts 兼容 <root>/<company>/transcripts/*.md，并只扫 *.md ----

def test_check_transcripts_nested_transcripts_subdir_and_l1(tmp_path):
    """ir-materials 布局 <root>/hk00700/transcripts/2026Q3_transcript_L1.md 必须被扫到。"""
    mod = load("check_transcripts")
    root = tmp_path / "ir-materials"
    write_transcript(root / "hk00700" / "transcripts", "2026Q3_transcript_L1.md")
    rows, noncompliant, incomplete = mod.scan(root)
    assert [(r["company"], r["period"], r["file"]) for r in rows] == [
        ("hk00700", "2026Q3", "2026Q3_transcript_L1.md")]
    assert not noncompliant and not incomplete
    companies = mod.resolve_companies(root, "00700")
    assert companies                                             # 接受 00700 / hk00700 简写
    assert [r["company"] for r in mod.scan(root, "hk00700")[0]] == ["hk00700"]
    assert mod.check_require(rows, companies, ["2026Q3"]) == set()
    assert mod.check_require(rows, companies, ["2026H1"]) == {("hk00700", "2026H1")}


def test_check_transcripts_cli_accepts_root_company_or_transcripts_dir(tmp_path):
    """--transcripts-dir 可指向 <root> / <root>/<company> / <root>/<company>/transcripts。"""
    root = tmp_path / "ir-materials"
    write_transcript(root / "hk00700" / "transcripts", "2026Q3_transcript_L1.md")
    for tdir in (root, root / "hk00700", root / "hk00700" / "transcripts"):
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "check_transcripts.py"), "--transcripts-dir", str(tdir),
             "--company", "hk00700", "--require", "2026Q3"],
            capture_output=True, text=True)
        assert proc.returncode == 0, f"{tdir}\n{proc.stdout}{proc.stderr}"
        assert "hk00700 | 2026Q3 | 2026Q3_transcript_L1.md" in proc.stdout, proc.stdout
        assert "全部齐全" in proc.stdout


def test_check_transcripts_ignores_non_md_and_unrelated_subdirs(tmp_path):
    """只扫 *_transcript*.md：manifest.json / 笔记 / .zvec-grep 子目录不进来，也不算不合规。"""
    mod = load("check_transcripts")
    tdir = tmp_path / "ir-materials" / "hk00700" / "transcripts"
    write_transcript(tdir, "2026Q3_transcript_L1.md")
    (tdir / "_roic_manifest.json").write_text("{}", encoding="utf-8")
    (tdir / "2026Q3_summary.md").write_text("# 摘要", encoding="utf-8")
    (tdir / ".zvec-grep").mkdir()
    (tdir / ".zvec-grep" / "2025Q1_transcript.md").write_text("旧转写", encoding="utf-8")
    rows, noncompliant, _ = mod.scan(tmp_path / "ir-materials")
    assert [r["file"] for r in rows] == ["2026Q3_transcript_L1.md"]
    assert not noncompliant


# ---- `_L1` 属主稿；辅助源仍不能顶替 ----

def test_transcript_util_l1_is_main_and_aux_stays_aux():
    util = load("_transcript_util")
    assert util.MAIN_TRANSCRIPT_RE.match("2026Q3_transcript_L1.md")
    assert util.MAIN_TRANSCRIPT_RE.match("2026h1_transcript_L1.md")
    for name in ("2026Q3_transcript_src2.md", "2026Q3_transcript_src3.md",
                 "2026Q3_transcript_summary.md", "2026Q3_transcript_zh.md",
                 "2026Q3_transcript_ir.md", "2026Q3_transcript_L1.md.bak", "2026Q3_L1.md"):
        assert not util.MAIN_TRANSCRIPT_RE.match(name), name


def test_h8_l1_transcript_alone_is_valid_main(tmp_path):
    """只有 `{期间}_transcript_L1.md`（头部四项齐全）→ H8 PASS，说明里点名该文件。"""
    write_transcript(tmp_path / "transcripts" / "00700", "2026Q3_transcript_L1.md")
    results = run_check(make_report(calls=["[call 2026Q3 00:12]"]), tmp_path)
    assert status(results, "H8") == "PASS", desc(results, "H8")
    assert "2026Q3_transcript_L1.md" in desc(results, "H8")


def test_h8_l1_preferred_over_plain_main_when_both_present(tmp_path):
    """同一期间 `_L1` 与无后缀并存：采用 `_L1`（无后缀那份头字段不全也不影响 PASS）。"""
    tdir = tmp_path / "transcripts" / "00700"
    write_transcript(tdir, "2026Q3_transcript.md", missing=("URL",))
    write_transcript(tdir, "2026Q3_transcript_L1.md")
    results = run_check(make_report(calls=["[call 2026Q3 00:12]"]), tmp_path)
    assert status(results, "H8") == "PASS", desc(results, "H8")
    assert "2026Q3_transcript_L1.md" in desc(results, "H8")


def test_h8_l1_missing_url_fails_and_names_url(tmp_path):
    """被选中的 `_L1` 主稿同样要过头部四项：缺 URL → FAIL 且点名 URL。"""
    write_transcript(tmp_path / "transcripts" / "00700", "2026Q3_transcript_L1.md", missing=("URL",))
    results = run_check(make_report(calls=["[call 2026Q3 00:12]"]), tmp_path)
    assert status(results, "H8") == "FAIL"
    assert "2026Q3_transcript_L1.md" in desc(results, "H8")
    assert "缺 URL" in desc(results, "H8")


def test_h8_auxiliary_sources_still_cannot_replace_main_with_l1_rules(tmp_path):
    """`_L1` 纳入主稿后，`_src2` / `_summary` / `_zh` 依旧只是辅助源。"""
    tdir = tmp_path / "transcripts" / "00700"
    for name in ("2026Q3_transcript_src2.md", "2026Q3_summary.md", "2026Q3_transcript_zh.md"):
        write_transcript(tdir, name)
    results = run_check(make_report(calls=["[call 2026Q3 00:12]"]), tmp_path)
    assert status(results, "H8") == "FAIL"
    assert "缺主稿" in desc(results, "H8")


def test_h8_ir_materials_nested_transcripts_subdir_passes(tmp_path):
    """ir-materials 布局 `<root>/<company>/transcripts/*.md`：公司目录自身无转写文件时必须回落子目录。"""
    write_transcript(tmp_path / "transcripts" / "sh600519" / "transcripts", "2026Q3_transcript.md")
    md = make_report(calls=["[call 2026Q3 00:12]"])
    md += "\n- 原文：ir-materials/sh600519/transcripts/2026Q3_transcript.md\n"
    results = run_check(md, tmp_path)
    assert status(results, "H8") == "PASS", desc(results, "H8")
    assert "2026Q3_transcript.md" in desc(results, "H8")


def test_h8_flat_company_dir_wins_over_nested_transcripts_subdir(tmp_path):
    """公司目录自带转写文件时以它为准，不回落到它的 transcripts/（嵌套那份头字段不全也不影响 PASS）。"""
    write_transcript(tmp_path / "transcripts" / "sh600519", "2026Q3_transcript.md")
    write_transcript(tmp_path / "transcripts" / "sh600519" / "transcripts", "2026Q3_transcript.md",
                     missing=("URL",))
    results = run_check(make_report(calls=["[call 2026Q3 00:12]"], company="sh600519"), tmp_path)
    assert status(results, "H8") == "PASS", desc(results, "H8")


# ---- SKILL.md：5 处重复的本机专属提示收口为流程前置一条运行环境分支 ----

def test_skill_md_flow_has_one_environment_branch_note():
    """执行流程只在块前声明一次运行环境分支（local-orchestration vs cloud-manifest），不再引用已删 local-ops。"""
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert "local-ops.md" not in text
    flow = text.split("## 执行流程", 1)[1].split("## 行业与场景触发插件", 1)[0]
    assert flow.count("运行环境分支") == 1
    assert "references/local-orchestration.md" in flow
    assert "cloud-manifest.txt" in flow


# ================================================================ 三市场（CN / HK / US）独立满血方案

VALIDATE_MARKET = SCRIPTS / "validate_market.py"


def _market_req(market):
    path = SKILL_DIR / "markets" / market / "requirements.md"
    text = path.read_text(encoding="utf-8")
    return json.loads(re.search(r"```json\s*\n(.*?)```", text, re.S).group(1))


def _run_validate_market(bundle_path, *extra):
    return subprocess.run(
        [sys.executable, str(VALIDATE_MARKET), str(bundle_path), *extra],
        capture_output=True, text=True,
    )


def _metrics_body(stdout):
    """截取 `== 拆解核验 ==` 之后的核验输出（不含入口标题行），用于双路逐字等价对比。"""
    marker = "== 拆解核验 =="
    assert marker in stdout, stdout
    return stdout[stdout.index(marker):]


def _make_market_bundle(market):
    """按三市场真实财报形态构造满血合规 bundle（过 validate_market.py 0 ERROR / 0 WARN / 0 缺口）。"""
    if market == "hk":
        # 12 期（FY2024Q1..FY2026FY，3 年完整季度累计）
        periods = [
            ("FY2024Q1", "2024-03-31"), ("FY2024H1", "2024-06-30"),
            ("FY2024Q3", "2024-09-30"), ("FY2024",   "2024-12-31"),
            ("FY2025Q1", "2025-03-31"), ("FY2025H1", "2025-06-30"),
            ("FY2025Q3", "2025-09-30"), ("FY2025",   "2025-12-31"),
            ("FY2026Q1", "2026-03-31"), ("FY2026H1", "2026-06-30"),
            ("FY2026Q3", "2026-09-30"), ("FY2026",   "2026-12-31"),
        ]
        meta = {
            "company": "示例港股", "code": "00700.HK", "market": "hk",
            "currency": "CNY", "quote_currency": "HKD",
            "data_through": "FY2026", "as_of": "2026-12-04",
        }
        ccy = "CNY"
    elif market == "us":
        # 12 期非 12 月财年（Apple 风格 fiscal_year_end = 09-27）
        periods = [
            ("FY2024Q1", "2023-12-27"), ("FY2024H1", "2024-03-27"),
            ("FY2024Q3", "2024-06-27"), ("FY2024",   "2024-09-27"),
            ("FY2025Q1", "2024-12-27"), ("FY2025H1", "2025-03-27"),
            ("FY2025Q3", "2025-06-27"), ("FY2025",   "2025-09-27"),
            ("FY2026Q1", "2025-12-27"), ("FY2026H1", "2026-03-27"),
            ("FY2026Q3", "2026-06-27"), ("FY2026",   "2026-09-27"),
        ]
        meta = {
            "company": "SampleUS", "code": "AAPL", "market": "us",
            "currency": "USD", "fiscal_year_end": "09-27", "fiscal_calendar": "52_53_week",
            "data_through": "FY2026", "as_of": "2026-12-04",
        }
        ccy = "USD"
    else:
        raise ValueError(market)

    req = _market_req(market)["required"]
    std = json.loads((SKILL_DIR.parent / "invest-shared" / "standard-fields.json").read_text(encoding="utf-8"))["fields"]
    fields = {}
    for item in req:
        fname = item["any_of"][0] if "any_of" in item else item["field"]
        stmt = std[fname]["statement"]
        cum = stmt in ("income", "cashflow")
        if fname in ("basic_eps", "diluted_eps"):
            unit = f"{ccy}_ps"
        elif fname in ("total_shares", "weighted_avg_shares"):
            unit = "shares"
        elif fname == "close":
            unit = "HKD" if market == "hk" else ccy
        else:
            unit = ccy
        vals = {}
        for idx, (pk, pe) in enumerate(periods):
            order = (idx % 4) + 1
            yr_mul = 1.0 + 0.05 * (idx // 4)
            if fname == "total_revenue":
                v = 1000e8 * order * yr_mul
            elif fname == "operating_cost":
                v = 450e8 * order * yr_mul
            elif fname == "parent_net_profit":
                v = 200e8 * order * yr_mul
            elif fname == "net_profit":
                v = 205e8 * order * yr_mul
            elif fname == "minority_interest_income":
                v = 5e8 * order * yr_mul
            elif fname in ("basic_eps", "diluted_eps"):
                v = round((200e8 * order * yr_mul) / 100e8, 4)
            elif fname in ("total_shares", "weighted_avg_shares"):
                v = 100e8
            elif fname == "operating_cash_flow":
                v = 240e8 * order * yr_mul
            elif fname in ("capital_expenditure", "capital_expenditure_accrual"):
                v = 40e8 * order * yr_mul
            elif fname == "close":
                v = 380.0 if market == "hk" else 220.0
            elif fname == "total_assets":
                v = 5000e8 * yr_mul
            elif fname == "parent_equity":
                v = 2500e8 * yr_mul
            elif fname == "total_equity":
                v = 2600e8 * yr_mul
            elif fname == "minority_interest_equity":
                v = 100e8 * yr_mul
            elif fname == "total_liabilities":
                v = 2400e8 * yr_mul
            else:
                v = 50e8 * (order if cum else 1) * yr_mul
            vals[pk] = {"value": v, "period_end": pe, "source": {"tier": "L2", "provider": "test"}}
        field_obj = {"unit": unit, "cumulative": cum, "values": vals}
        if fname == "deferred_revenue":
            field_obj["basis"] = "current"
        fields[fname] = field_obj
    return {"schema_version": "1.0", "meta": meta, "fields": fields, "issues": []}


def _raw_us_10q(period="FY2026Q3", include_fye=True):
    """美股 10-Q/10-K 原文直提（非 12 月财年 09-27 + sga_expense + deferred_revenue）。"""
    loc = lambda sec, q: {"tier": "section", "section": sec, "quote": q}
    pe_map = {
        "FY2026Q1": "2025-12-27", "FY2026H1": "2026-03-27",
        "FY2026Q3": "2026-06-27", "FY2026":   "2026-09-27",
        "FY2025Q3": "2025-06-27", "FY2025":   "2025-09-27",
    }
    meta = {
        "company": "SampleUS", "code": "AAPL", "market": "us",
        "currency": "USD", "data_through": period,
    }
    if include_fye:
        meta["fiscal_year_end"] = "09-27"
    cur_body = {
        "period_end": pe_map[period],
        "total_revenue":       {"v": 3000.0e8, "unit": "USD", "locator": loc("Income Statement", "Total net sales 300,000")},
        "operating_cost":      {"v": 1600.0e8, "unit": "USD", "locator": loc("Income Statement", "Cost of sales 160,000")},
        "sga_expense":         {"v": 200.0e8,  "unit": "USD", "locator": loc("Income Statement", "Selling general admin 20,000")},
        "rd_expense":          {"v": 250.0e8,  "unit": "USD", "locator": loc("Income Statement", "Research and dev 25,000")},
        "parent_net_profit":   {"v": 750.0e8,  "unit": "USD", "locator": loc("Income Statement", "Net income 75,000")},
        "basic_eps":           {"v": 5.0,      "unit": "USD_ps", "locator": loc("Income Statement", "Basic EPS 5.00 per share")},
        "operating_cash_flow": {"v": 900.0e8,  "unit": "USD", "locator": loc("Cash Flows", "Operating activities 90,000")},
        "capital_expenditure": {"v": 100.0e8,  "unit": "USD", "locator": loc("Cash Flows", "Purchases of PP&E 10,000")},
        "total_assets":        {"v": 3500.0e8, "unit": "USD", "locator": loc("Balance Sheet", "Total assets 350,000")},
        "parent_equity":       {"v": 700.0e8,  "unit": "USD", "locator": loc("Balance Sheet", "Total equity 70,000")},
        "deferred_revenue":    {"v": 80.0e8,   "unit": "USD", "locator": loc("Balance Sheet", "Deferred revenue 8,000")},
        "total_shares":        {"v": 150.0e8,  "unit": "shares", "locator": loc("Cover Page", "Shares outstanding 15B")},
        "weighted_avg_shares": {"v": 150.0e8,  "unit": "shares", "locator": loc("Income Statement", "Weighted average 15B")},
    }
    prev_period = "FY2025Q3" if period == "FY2026Q3" else "FY2025"
    prev_body = {
        "period_end": pe_map[prev_period],
        "total_revenue":     {"v": 2800.0e8, "unit": "USD", "locator": loc("Income Statement", "Prior net sales 280,000")},
        "parent_net_profit": {"v": 700.0e8,  "unit": "USD", "locator": loc("Income Statement", "Prior net income 70,000")},
    }
    return {"meta": meta, "periods": {prev_period: prev_body, period: cur_body}}


def _raw_hk_income_only_quarter(period="FY2026Q3"):
    """港股 Q1/Q3 真实季报形态：仅利润表 + 加权平均股数（无资产负债表、无 OCF、无期末股本）。"""
    loc = lambda q: {"tier": "section", "section": "簡明綜合收益表", "quote": q}
    pe = "2026-03-31" if period.endswith("Q1") else "2026-09-30"
    return {
        "meta": {"company": "示例港股", "code": "00700.HK", "market": "hk",
                 "currency": "CNY", "data_through": period},
        "periods": {
            period: {
                "period_end": pe,
                "total_revenue":       {"v": 1600.0e8, "unit": "CNY", "locator": loc("收入 160,000 百萬元")},
                "operating_cost":      {"v": 720.0e8,  "unit": "CNY", "locator": loc("收入成本 72,000 百萬元")},
                "sell_expense":        {"v": 80.0e8,   "unit": "CNY", "locator": loc("銷售及市場推廣開支 8,000")},
                "admin_expense":       {"v": 120.0e8,  "unit": "CNY", "locator": loc("一般及行政開支 12,000")},
                "rd_expense":          {"v": 100.0e8,  "unit": "CNY", "locator": loc("研發開支約為 10,000")},
                "interest_expense":    {"v": 20.0e8,   "unit": "CNY", "locator": loc("財務成本 2,000 百萬元")},
                "parent_net_profit":   {"v": 450.0e8,  "unit": "CNY", "locator": loc("本公司權益持有人應佔盈利")},
                "basic_eps":           {"v": 5.0,      "unit": "CNY_ps", "locator": loc("每股基本盈利 5.00 元")},
                "weighted_avg_shares": {"v": 90.0e8,   "unit": "shares", "locator": loc("加權平均普通股 9,000 百萬")},
            }
        },
    }


def _raw_hk_full_h1():
    """港股中报（H1）满血 8 项原文直提。"""
    loc = lambda sec, q: {"tier": "section", "section": sec, "quote": q}
    return {
        "meta": {"company": "示例港股", "code": "00700.HK", "market": "hk",
                 "currency": "CNY", "data_through": "FY2026H1"},
        "periods": {
            "FY2026H1": {
                "period_end": "2026-06-30",
                "total_revenue":       {"v": 3200.0e8, "unit": "CNY", "locator": loc("收益表", "收入 320,000 百萬元")},
                "operating_cost":      {"v": 1440.0e8, "unit": "CNY", "locator": loc("收益表", "收入成本 144,000 百萬元")},
                "sell_expense":        {"v": 160.0e8,  "unit": "CNY", "locator": loc("收益表", "銷售開支 16,000 百萬元")},
                "admin_expense":       {"v": 240.0e8,  "unit": "CNY", "locator": loc("收益表", "行政開支 24,000 百萬元")},
                "rd_expense":          {"v": 200.0e8,  "unit": "CNY", "locator": loc("附註", "研發開支 20,000 百萬元")},
                "interest_expense":    {"v": 40.0e8,   "unit": "CNY", "locator": loc("收益表", "利息開支 4,000 百萬元")},
                "parent_net_profit":   {"v": 900.0e8,  "unit": "CNY", "locator": loc("收益表", "權益持有人應佔盈利")},
                "basic_eps":           {"v": 10.0,     "unit": "CNY_ps", "locator": loc("收益表", "每股基本盈利 10.00 元")},
                "operating_cash_flow": {"v": 1100.0e8, "unit": "CNY", "locator": loc("現金流量表", "經營活動所得現金淨額")},
                "capital_expenditure": {"v": 200.0e8,  "unit": "CNY", "locator": loc("現金流量表", "購置物業及無形資產")},
                "total_assets":        {"v": 16000.0e8, "unit": "CNY", "locator": loc("資產負債表", "資產總值 1,600,000")},
                "parent_equity":       {"v": 9000.0e8, "unit": "CNY", "locator": loc("資產負債表", "本公司權益持有人應佔權益")},
                "total_shares":        {"v": 90.0e8,   "unit": "shares", "locator": loc("股本附註", "已發行股份 9,000 百萬股")},
                "weighted_avg_shares": {"v": 90.0e8,   "unit": "shares", "locator": loc("每股盈利", "加權平均股數 9,000 百萬")},
            }
        },
    }


# ---- 1. market_specs 接口测试 ----

def test_market_specs_interface_and_boundaries():
    ms = load("market_specs")
    assert ms.get_market_spec("cn")["revenue_fields"] == ("operating_revenue",)
    assert ms.get_market_spec("hk")["revenue_fields"] == ("total_revenue", "operating_revenue")
    assert ms.get_market_spec("us")["revenue_fields"] == ("total_revenue", "operating_revenue")
    assert ms.get_market_spec("us")["require_fiscal_year_end"] is True
    assert ms.get_market_spec("cn")["require_fiscal_year_end"] is False

    # blocking_fields_for：CN/US 8 项；HK H1/FY 8 项，HK Q1/Q3 5 项
    assert len(ms.blocking_fields_for("cn", "FY2026Q3")) == 8
    assert len(ms.blocking_fields_for("us", "FY2026Q3")) == 8
    assert len(ms.blocking_fields_for("hk", "FY2026H1")) == 8
    assert len(ms.blocking_fields_for("hk", "FY2026")) == 8
    hk_q3 = ms.blocking_fields_for("hk", "FY2026Q3")
    assert set(hk_q3) == {"total_revenue", "operating_cost", "parent_net_profit", "weighted_avg_shares", "period_end"}

    for m in ("cn", "hk", "us"):
        assert ms.requirements_path_for(m).is_file()
    with pytest.raises(ValueError):
        ms.get_market_spec("jp")


# ---- 2. 三市场独立需求单纯净性 + validate_market.py 路由测试 ----

def test_three_market_requirements_free_of_cross_market_noise():
    cn_fields = {item["field"] for item in _market_req("cn")["required"] if "field" in item}
    hk_fields = {item["field"] for item in _market_req("hk")["required"] if "field" in item}
    us_fields = {item["field"] for item in _market_req("us")["required"] if "field" in item}

    assert "sga_expense" not in cn_fields and "capital_expenditure_accrual" not in cn_fields
    assert "operating_revenue" in cn_fields and "tax_surcharge" in cn_fields and "cash_from_sales" in cn_fields

    assert "sga_expense" not in hk_fields and "tax_surcharge" not in hk_fields
    assert "operating_revenue" not in hk_fields and "cash_from_sales" not in hk_fields
    assert "capital_expenditure_accrual" in hk_fields and "total_revenue" in hk_fields

    for forbidden in ("operating_revenue", "sell_expense", "admin_expense", "finance_expense",
                      "tax_surcharge", "cash_from_sales", "contract_assets", "capital_expenditure_accrual"):
        assert forbidden not in us_fields, forbidden
    assert "sga_expense" in us_fields and "deferred_revenue" in us_fields


def test_validate_market_routes_all_three_markets_pass_and_fail(tmp_path):
    # CN：sample-bundle.json 通过，删 operating_revenue 必红
    p_cn = _run_validate_market(SAMPLE_BUNDLE)
    assert p_cn.returncode == 0, p_cn.stdout + p_cn.stderr
    assert "0 ERROR, 0 WARN, 0 缺口" in p_cn.stdout

    bad_cn = _sample()
    bad_cn["fields"].pop("operating_revenue")
    bad_cn_path = tmp_path / "bad_cn.json"
    bad_cn_path.write_text(json.dumps(bad_cn), encoding="utf-8")
    p_bad_cn = _run_validate_market(bad_cn_path)
    assert p_bad_cn.returncode == 1
    assert "operating_revenue" in p_bad_cn.stdout + p_bad_cn.stderr

    # HK：满血通过，删 total_revenue 必红
    hk_b = _make_market_bundle("hk")
    hk_path = tmp_path / "hk.json"
    hk_path.write_text(json.dumps(hk_b), encoding="utf-8")
    p_hk = _run_validate_market(hk_path)
    assert p_hk.returncode == 0, p_hk.stdout + p_hk.stderr
    assert "0 ERROR, 0 WARN, 0 缺口" in p_hk.stdout

    hk_b["fields"].pop("total_revenue")
    bad_hk_path = tmp_path / "bad_hk.json"
    bad_hk_path.write_text(json.dumps(hk_b), encoding="utf-8")
    assert _run_validate_market(bad_hk_path).returncode == 1

    # US：满血通过，删 fiscal_year_end 必红
    us_b = _make_market_bundle("us")
    us_path = tmp_path / "us.json"
    us_path.write_text(json.dumps(us_b), encoding="utf-8")
    p_us = _run_validate_market(us_path)
    assert p_us.returncode == 0, p_us.stdout + p_us.stderr
    assert "0 ERROR, 0 WARN, 0 缺口" in p_us.stdout

    us_b["meta"].pop("fiscal_year_end")
    bad_us_path = tmp_path / "bad_us.json"
    bad_us_path.write_text(json.dumps(us_b), encoding="utf-8")
    p_bad_us = _run_validate_market(bad_us_path)
    assert p_bad_us.returncode == 1
    assert "fiscal_year_end" in p_bad_us.stdout + p_bad_us.stderr


def test_validate_market_rejects_missing_or_unknown_market(tmp_path):
    for bad_market in (None, "", "jp"):
        b = _sample()
        if bad_market is None:
            b["meta"].pop("market")
        else:
            b["meta"]["market"] = bad_market
        p = tmp_path / f"bad_m_{bad_market}.json"
        p.write_text(json.dumps(b), encoding="utf-8")
        proc = _run_validate_market(p)
        assert proc.returncode == 1
        assert "market" in proc.stderr.lower() or "市场" in proc.stderr


# ---- 3. A 股 8 项 blocking 逐一必拦 ----

@pytest.mark.parametrize("drop_field", [
    "operating_revenue", "operating_cost", "parent_net_profit",
    "operating_cash_flow", "total_assets", "parent_equity", "total_shares", "period_end",
])
def test_raw_cn_each_of_8_blocking_fields_must_block(tmp_path, drop_field):
    raw = _raw_minimal()
    raw["periods"]["FY2026Q3"].pop(drop_field)
    proc = _run_json(_dump_raw(raw, tmp_path, f"cn_drop_{drop_field}.json"), "--period", "FY2026Q3")
    assert proc.returncode == 1
    assert drop_field in proc.stderr
    assert "毛利率" not in proc.stdout


# ---- 4. 港股（hk）季报 vs 中报/年报边界 + 核心利润四项 ----

def test_raw_hk_quarter_income_only_passes_and_reports_undisclosed(tmp_path):
    """港股 Q3 自愿季报：无资产负债表、无 OCF、无期末股本 → 照常算毛利/核心利润/股数勾稽，并明示未披露项。"""
    raw = _raw_hk_income_only_quarter("FY2026Q3")
    mod = load("calc_verify")
    assert mod.missing_blocking_fields(raw, "FY2026Q3") == []
    proc = _run_json(_dump_raw(raw, tmp_path, "hk_q3_income_only.json"), "--period", "FY2026Q3")
    assert proc.returncode == 0, proc.stderr
    assert "毛利率: (1600.0-720.0)/1600.0 = 55.00%" in proc.stdout
    # 港股核心利润四项（无 tax_surcharge），不因缺税金及附加判 N/A
    assert "核心利润: 1600.0-720.0-销售80.0-管理120.0-研发100.0-利息20.0 = 560.00 亿" in proc.stdout
    assert "股数勾稽(shares=weighted_avg)" in proc.stdout and "✓容差内" in proc.stdout
    assert "港股季报未披露项" in proc.stdout
    for item in ("operating_cash_flow", "total_assets", "parent_equity", "total_shares"):
        assert item in proc.stdout


@pytest.mark.parametrize("drop_field", ["total_revenue", "operating_cost", "parent_net_profit", "weighted_avg_shares", "period_end"])
def test_raw_hk_quarter_missing_core_5_still_blocked(tmp_path, drop_field):
    raw = _raw_hk_income_only_quarter("FY2026Q3")
    raw["periods"]["FY2026Q3"].pop(drop_field)
    proc = _run_json(_dump_raw(raw, tmp_path, f"hk_q3_drop_{drop_field}.json"), "--period", "FY2026Q3")
    assert proc.returncode == 1
    assert "毛利率" not in proc.stdout


@pytest.mark.parametrize("drop_field", ["total_shares", "total_assets", "operating_cash_flow"])
def test_raw_hk_h1_full_8_blocks_missing_bs_cf_shares(tmp_path, drop_field):
    """港股 H1 中报法定完整三表：缺 total_shares / total_assets / operating_cash_flow 任一必拦。"""
    raw = _raw_hk_full_h1()
    raw["periods"]["FY2026H1"].pop(drop_field)
    proc = _run_json(_dump_raw(raw, tmp_path, f"hk_h1_drop_{drop_field}.json"), "--period", "FY2026H1")
    assert proc.returncode == 1
    assert drop_field in proc.stderr
    assert "毛利率" not in proc.stdout


def test_hk_h1_capex_does_not_fallback_to_accrual(tmp_path):
    """港股中报（H1）仅认现金口径 CapEx，不得拿计提口径顶替。"""
    raw = _raw_hk_full_h1()
    body = raw["periods"]["FY2026H1"]
    body["capital_expenditure_accrual"] = body.pop("capital_expenditure")
    proc = _run_json(_dump_raw(raw, tmp_path, "hk_h1_accrual.json"), "--period", "FY2026H1")
    assert proc.returncode == 0, proc.stderr
    assert "FCF(计提口径)" not in proc.stdout
    assert "FCF: N/A" in proc.stdout


# ---- 5. 美股（us）10-Q/10-K 满血 + fiscal_year_end + SG&A 互斥 + 8 项必拦 ----

def test_raw_us_10q_full_passes(tmp_path):
    raw = _raw_us_10q("FY2026Q3", include_fye=True)
    proc = _run_json(_dump_raw(raw, tmp_path, "us_q3.json"), "--period", "FY2026Q3")
    assert proc.returncode == 0, proc.stderr
    assert "毛利率: (3000.0-1600.0)/3000.0 = 46.67%" in proc.stdout
    assert "核心利润: 3000.0-1600.0-SG&A200.0-研发250.0 = 950.00 亿" in proc.stdout
    assert "预收序列(亿，字段=deferred_revenue)" in proc.stdout


def test_raw_us_missing_fiscal_year_end_blocked(tmp_path):
    raw = _raw_us_10q("FY2026Q3", include_fye=False)
    proc = _run_json(_dump_raw(raw, tmp_path, "us_no_fye.json"), "--period", "FY2026Q3")
    assert proc.returncode == 1
    assert "fiscal_year_end" in proc.stderr
    assert "毛利率" not in proc.stdout


def test_raw_us_sga_and_sell_expense_double_filled_blocked(tmp_path):
    raw = _raw_us_10q("FY2026Q3", include_fye=True)
    raw["periods"]["FY2026Q3"]["sell_expense"] = {
        "v": 50.0e8, "unit": "USD",
        "locator": {"tier": "section", "section": "Income Statement", "quote": "Selling expense 5,000"},
    }
    proc = _run_json(_dump_raw(raw, tmp_path, "us_sga_double.json"), "--period", "FY2026Q3")
    assert proc.returncode == 1
    assert "sga_expense" in proc.stderr
    assert "毛利率" not in proc.stdout


@pytest.mark.parametrize("drop_field", [
    "total_revenue", "operating_cost", "parent_net_profit",
    "operating_cash_flow", "total_assets", "parent_equity", "total_shares", "period_end",
])
def test_raw_us_each_of_8_blocking_fields_must_block(tmp_path, drop_field):
    raw = _raw_us_10q("FY2026Q3", include_fye=True)
    raw["periods"]["FY2026Q3"].pop(drop_field)
    proc = _run_json(_dump_raw(raw, tmp_path, f"us_drop_{drop_field}.json"), "--period", "FY2026Q3")
    assert proc.returncode == 1
    assert drop_field in proc.stderr
    assert "毛利率" not in proc.stdout


# ---- 6. 三市场双路等价性（bundle vs raw_inputs 核验段逐字一致） ----

@pytest.mark.parametrize("market,period,builder", [
    ("cn", "FY2026Q3", _raw_minimal),
    ("hk", "FY2026H1", _raw_hk_full_h1),
    ("us", "FY2026Q3", lambda: _raw_us_10q("FY2026Q3", include_fye=True)),
])
def test_three_markets_raw_and_bundle_metrics_identical(tmp_path, market, period, builder):
    mod = load("calc_verify")
    raw = builder()
    bundle = mod.raw_to_bundle(raw)
    raw_p = _dump_raw(raw, tmp_path, f"eq_{market}_raw.json")
    bun_p = tmp_path / f"eq_{market}_bundle.json"
    bun_p.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")

    p_raw = _run_json(raw_p, "--period", period)
    p_bun = _run_json(bun_p, "--period", period)
    assert p_raw.returncode == 0, p_raw.stderr
    assert p_bun.returncode == 0, p_bun.stderr
    assert _metrics_body(p_raw.stdout) == _metrics_body(p_bun.stdout)


def test_hk_single_quarter_h1_and_fy_forbid_accrual_capex_fallback():
    """港股 H1/FY 属法定完整三表，calc_single_quarter 也不得回退 capital_expenditure_accrual。"""
    mod = load("calc_verify")
    b = _bundle(
        cashflow={
            "2026Q1": {"operating_cash_flow": 50e8, "capital_expenditure_accrual": 10e8},
            "2026H1": {"operating_cash_flow": 110e8, "capital_expenditure_accrual": 25e8},
            "2026Q3": {"operating_cash_flow": 160e8, "capital_expenditure_accrual": 40e8},
            "2026FY": {"operating_cash_flow": 220e8, "capital_expenditure_accrual": 60e8},
        },
    )
    b["meta"]["market"] = "hk"
    sq = mod.calc_single_quarter(b)
    assert sq["FY2026Q2"]["capital_expenditure"] is None
    assert sq["FY2026Q2"]["capex_basis"] is None
    assert sq["FY2026Q4"]["capital_expenditure"] is None
    assert sq["FY2026Q4"]["capex_basis"] is None
    # Q1 与 Q3（Q3 仅作自愿季报周期允许回退）保持允许
    assert sq["FY2026Q1"]["capex_basis"] == "accrual"
    assert sq["FY2026Q3"]["capex_basis"] == "accrual"


def test_transcript_util_accepts_fy_prefix_periods_and_filenames():
    util = load("_transcript_util")
    assert util.norm_period("FY2025") == "2025FY"
    assert util.norm_period("fy2025q3") == "2025Q3"
    assert util.norm_period("FY2025H1") == "2025H1"
    assert util.norm_period("FY2025_transcript.md") == "2025FY"
    assert util.norm_period("FY2025Q3_transcript_L1.md") == "2025Q3"
    assert util.norm_period("FY2025FY") is None
    assert util.norm_period("FY2025Q5") is None
    assert util.find_periods("对比 FY2025Q3 与 FY2024_transcript.md / 2024FY") == ["2025Q3", "2024FY", "2024FY"]
    for name in ("FY2025_transcript.md", "FY2025Q3_transcript_L1.md", "fy2026h1_transcript.md"):
        assert util.MAIN_TRANSCRIPT_RE.match(name), name
    for bad in ("FY2025FY_transcript.md", "FY2025Q3_transcript_src2.md"):
        assert not util.MAIN_TRANSCRIPT_RE.match(bad), bad


def test_skill_version_three_places_match():
    text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    fm = text.split("---", 2)[1]
    ver_match = re.search(r"^version:\s*(\d+\.\d+\.\d+)$", fm, re.M)
    assert ver_match, "SKILL.md frontmatter 缺少合法 SemVer version"
    ver = ver_match.group(1)
    assert f"# 财报拆解（earnings-teardown）v{ver}" in text
    assert f"frontmatter `version`（v{ver}）" in text
    changelog = (SKILL_DIR / "references" / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"v{ver}" in changelog


# ================================================================ 质量穿透（比率桥 / 归属 / 资产端）

def test_calc_margin_bridge_cn_complete_and_yoy_delta():
    mod = load("calc_verify")
    b = _bundle(
        income={
            "2025Q3": {
                "operating_revenue": 100.0e8, "operating_cost": 40.0e8,
                "tax_surcharge": 2.0e8, "sell_expense": 10.0e8, "admin_expense": 5.0e8,
                "rd_expense": 3.0e8, "interest_expense": 1.0e8, "parent_net_profit": 30.0e8,
            },
            "2026Q3": {
                "operating_revenue": 120.0e8, "operating_cost": 45.0e8,
                "tax_surcharge": 3.0e8, "sell_expense": 15.0e8, "admin_expense": 6.0e8,
                "rd_expense": 6.0e8, "interest_expense": 1.2e8, "parent_net_profit": 36.0e8,
            },
        }
    )
    res = mod.calc_margin_bridge(b, "2026Q3")
    assert res["period"] == "FY2026Q3"
    assert res["prev_period"] == "FY2025Q3"
    assert res["market"] == "cn"
    assert res["rev_field"] == "operating_revenue"
    by_key = {item["key"]: item for item in res["items"]}
    assert by_key["gross_margin"]["curr"] == pytest.approx(62.5)
    assert by_key["gross_margin"]["prev"] == pytest.approx(60.0)
    assert by_key["gross_margin"]["delta_pp"] == pytest.approx(2.5)
    assert by_key["tax_surcharge_rate"]["curr"] == pytest.approx(2.5)
    assert by_key["opex_rate"]["curr"] == pytest.approx(17.5)
    assert by_key["opex_rate"]["prev"] == pytest.approx(15.0)
    assert by_key["opex_rate"]["delta_pp"] == pytest.approx(2.5)
    assert by_key["rd_rate"]["curr"] == pytest.approx(5.0)
    assert by_key["int_exp_rate"]["curr"] == pytest.approx(1.0)
    # 2026Q3 核心利润 = 120 - 45 - 3 - 15 - 6 - 6 - 1.2 = 43.8 -> 43.8/120 = 36.5%
    assert by_key["core_profit_margin"]["curr"] == pytest.approx(36.5)
    assert by_key["parent_net_margin"]["curr"] == pytest.approx(30.0)


def test_calc_margin_bridge_us_exempts_tax_and_interest_and_uses_sga():
    mod = load("calc_verify")
    b = _bundle(
        income={
            "2025Q3": {"total_revenue": 200.0e8, "operating_cost": 100.0e8, "sga_expense": 20.0e8,
                       "rd_expense": 10.0e8, "parent_net_profit": 50.0e8},
            "2026Q3": {"total_revenue": 250.0e8, "operating_cost": 120.0e8, "sga_expense": 25.0e8,
                       "rd_expense": 15.0e8, "parent_net_profit": 70.0e8},
        }
    )
    b["meta"]["market"] = "us"
    res = mod.calc_margin_bridge(b, "2026Q3")
    by_key = {item["key"]: item for item in res["items"]}
    assert res["opex_basis"] == "sga"
    assert by_key["tax_surcharge_rate"]["exempt"] is True
    assert by_key["tax_surcharge_rate"]["curr"] is None
    assert by_key["int_exp_rate"]["exempt"] is True
    assert by_key["int_exp_rate"]["curr"] is None
    assert by_key["opex_rate"]["curr"] == pytest.approx(10.0)
    assert by_key["rd_rate"]["curr"] == pytest.approx(6.0)
    assert by_key["core_profit_margin"]["curr"] == pytest.approx((250 - 120 - 25 - 15) / 250 * 100)


def test_calc_margin_bridge_missing_fields_stay_none_never_zero():
    mod = load("calc_verify")
    b = _bundle(income={"2026Q3": {"operating_revenue": 100.0e8, "operating_cost": 60.0e8}})
    res = mod.calc_margin_bridge(b, "2026Q3")
    by_key = {item["key"]: item for item in res["items"]}
    assert by_key["gross_margin"]["curr"] == pytest.approx(40.0)
    for k in ("tax_surcharge_rate", "opex_rate", "rd_rate", "int_exp_rate", "core_profit_margin", "parent_net_margin"):
        assert by_key[k]["curr"] is None
        assert by_key[k]["delta_pp"] is None


def test_calc_attribution_check_normal_and_divergence_warning():
    mod = load("calc_verify")
    b_ok = _bundle(
        income={"2026Q3": {"net_profit": 100.0e8, "parent_net_profit": 92.0e8, "minority_interest_income": 8.0e8}},
        balance={"2026Q3": {"total_equity": 500.0e8, "minority_interest_equity": 40.0e8}},
    )
    r_ok = mod.calc_attribution_check(b_ok, "2026Q3")
    assert r_ok["sum_diff_pct"] == pytest.approx(0.0)
    assert r_ok["mi_income_ratio"] == pytest.approx(8.0)
    assert r_ok["mi_equity_ratio"] == pytest.approx(8.0)
    assert r_ok["ratio_gap_pp"] == pytest.approx(0.0)
    assert r_ok["warning"] is None

    b_warn = _bundle(
        income={"2026Q3": {"net_profit": 100.0e8, "parent_net_profit": 75.0e8, "minority_interest_income": 25.0e8}},
        balance={"2026Q3": {"total_equity": 500.0e8, "minority_interest_equity": 50.0e8}},
    )
    r_warn = mod.calc_attribution_check(b_warn, "2026Q3")
    assert r_warn["mi_income_ratio"] == pytest.approx(25.0)
    assert r_warn["mi_equity_ratio"] == pytest.approx(10.0)
    assert r_warn["ratio_gap_pp"] == pytest.approx(15.0)
    assert r_warn["warning"] and "10pct" in r_warn["warning"]


def test_calc_attribution_check_handles_negative_and_missing_safely():
    mod = load("calc_verify")
    b = _bundle(
        income={"2026Q3": {"net_profit": -50.0e8, "parent_net_profit": -40.0e8, "minority_interest_income": -10.0e8}},
        balance={"2026Q3": {"total_equity": 0.0, "minority_interest_equity": 0.0}},
    )
    res = mod.calc_attribution_check(b, "2026Q3")
    assert res["sum_diff_pct"] == pytest.approx(0.0)
    assert res["mi_income_ratio"] is None
    assert res["mi_equity_ratio"] is None
    assert res["ratio_gap_pp"] is None
    assert res["warning"] is None


def test_calc_capex_asset_check_transfer_signal_and_non_trigger():
    mod = load("calc_verify")
    b = _bundle(
        balance={
            "2026Q1": {"fixed_assets": 100.0e8, "construction_in_progress": 50.0e8},
            "2026H1": {"fixed_assets": 110.0e8, "construction_in_progress": 60.0e8},   # 同增，不触发
            "2026Q3": {"fixed_assets": 132.0e8, "construction_in_progress": 45.0e8},   # 在建降25%，固定升20% → 触发
        }
    )
    rows = mod.calc_capex_asset_check(b, n=3)
    assert [r["period"] for r in rows] == ["FY2026Q1", "FY2026H1", "FY2026Q3"]
    assert rows[0]["chg_na"]["fixed_assets"] == "无上期"
    assert rows[1]["transfer_signal"] is False
    assert rows[2]["fixed_assets"] == pytest.approx(132.0)
    assert rows[2]["construction_in_progress"] == pytest.approx(45.0)
    assert rows[2]["chg"]["fixed_assets"] == pytest.approx(20.0)
    assert rows[2]["chg"]["construction_in_progress"] == pytest.approx(-25.0)
    assert rows[2]["transfer_signal"] is True
    assert rows[2]["signal_note"] and "转固" in rows[2]["signal_note"]


def test_calc_verify_sample_bundle_prints_quality_penetration_section(tmp_path):
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "calc_verify.py"), str(SAMPLE_BUNDLE), "--period", "2026Q3"],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "== 质量穿透（比率桥 / 归属 / 资产端） ==" in proc.stdout
    assert "-- 毛利率→净利率比率桥" in proc.stdout
    assert "-- 归属切割核验" in proc.stdout
    assert "-- 资产端转固监测" in proc.stdout
    assert proc.stdout.index("== 序列速览") < proc.stdout.index("== 质量穿透（比率桥 / 归属 / 资产端） ==") < proc.stdout.index("== 会计恒等式（硬闸） ==")


def test_calc_margin_bridge_guards_cross_period_denominator_mismatch():
    """CN 本期用 operating_revenue、上年同期缺 operating_revenue 仅给 total_revenue → 不跨口径算同比变化。"""
    mod = load("calc_verify")
    b = _bundle(
        income={
            "2025Q3": {"total_revenue": 105.0e8, "operating_cost": 40.0e8},
            "2026Q3": {"operating_revenue": 120.0e8, "operating_cost": 48.0e8},
        }
    )
    res = mod.calc_margin_bridge(b, "2026Q3")
    gm = next(i for i in res["items"] if i["key"] == "gross_margin")
    assert gm["curr"] == pytest.approx(60.0)
    assert gm["prev"] is None
    assert gm["delta_pp"] is None


def test_calc_capex_asset_check_missing_and_zero_qoq():
    """资产端五级缺失成因（本期无值/上期无值/分母为0）+ n=3 截断保留前置期对比。"""
    mod = load("calc_verify")
    b = _bundle(
        balance={
            "2025FY": {"fixed_assets": 80.0e8, "construction_in_progress": 0.0},
            "2026Q1": {"fixed_assets": 100.0e8, "construction_in_progress": 20.0e8},
            "2026H1": {"fixed_assets": 110.0e8},
            "2026Q3": {"fixed_assets": 121.0e8, "construction_in_progress": 10.0e8},
        }
    )
    rows = mod.calc_capex_asset_check(b, n=3)
    assert [r["period"] for r in rows] == ["FY2026Q1", "FY2026H1", "FY2026Q3"]
    assert rows[0]["chg"]["fixed_assets"] == pytest.approx(25.0)       # 100 vs 80（来自截断前的 2025FY）
    assert rows[0]["chg_na"]["construction_in_progress"] == "分母为0"
    assert rows[1]["chg_na"]["construction_in_progress"] == "本期无值"
    assert rows[2]["chg_na"]["construction_in_progress"] == "上期无值"
    assert rows[2]["transfer_signal"] is False


# ================================================================ v2.0.1 对抗加固回归测试（TDD）

def test_q2_v2_0_1_rejects_tier_tags_l0_to_l3(tmp_path):
    """P1-1：Q2 不得把数据来源层级标签 L0/L1/L1.5/L2/L3 误判为财报行号锚点。"""
    no_src = make_report(primary_source=False, company=None, calls=())
    spoof = no_src.replace(
        "营业成本 62.00 亿。",
        "营业成本 62.00 亿（综合 L0、L1、L1.5、L2 与 L3 多层级数据）。",
    )
    res_bad = run_check(spoof, tmp_path)
    assert status(res_bad, "Q2") == "FAIL", desc(res_bad, "Q2")

    # 真正的两位数及以上行号（置文末第六节）L120 / 第 42 行仍 PASS
    res_line = run_check(no_src + "\n- 一手定位：利润表（第 42 行）。\n", tmp_path)
    assert status(res_line, "Q2") == "PASS"


def test_q1_v2_0_1_hk_h1_semiannual_passes_without_single_quarter(tmp_path):
    """P1-2a：港股/半年报（H1/中报/中期业绩）无法拆单季，有累计同比与 ≥2 组质量维度即 PASS Q1。"""
    h1_text = make_report(period="2026H1", single_quarter=False, cum_yoy=True, quality_dims=2)
    h1_text = h1_text.replace("前三季累计营业收入", "上半年累计营业收入")
    # 即使未改 run_check 默认 md_name，也应以报告标题 H1 为准
    res = run_check(h1_text, tmp_path)
    assert status(res, "Q1") == "PASS", desc(res, "Q1")

    mid_text = h1_text.replace("# 测试公司 2026H1 财报拆解", "# 测试公司 2026 年中期业绩拆解")
    res_mid = run_check(mid_text, tmp_path, md_name="hk02020_interim.md")
    assert status(res_mid, "Q1") == "PASS", desc(res_mid, "Q1")


def test_q1_v2_0_1_rejects_benji_spoof_with_annual_or_cum_number(tmp_path):
    """P1-2b：Q1 禁止用「本季……全年营收 100.00 亿」或表头写全年但行标写本季蒙混过关。"""
    base = make_report(period="2026Q3", single_quarter=False, cum_yoy=True, quality_dims=2)
    spoof_prose = base.replace(
        "营业成本 62.00 亿。",
        "营业成本 62.00 亿。本季公司维持全年营收 100.00 亿（同比 +5.0%）。",
    )
    res_prose = run_check(spoof_prose, tmp_path)
    assert status(res_prose, "Q1") == "FAIL" and "单季" in desc(res_prose, "Q1")

    spoof_table = base.replace(
        "营业成本 62.00 亿。",
        "营业成本 62.00 亿。\n\n| 指标 | 全年预测 | 同比 |\n|---|---|---|\n| 本季重点项 | 100.00 亿 | +5.0% |\n| 指标2 | 本季维持全年 100.00 亿 | +2.0% |",
    )
    res_table = run_check(spoof_table, tmp_path)
    assert status(res_table, "Q1") == "FAIL" and "单季" in desc(res_table, "Q1")

    # 三季报标题 + 结论提及「较 2026H1 改善」不得误判为半年报而免检单季
    h1_ref_in_q3 = base.replace("# 测试公司 2026Q3 财报拆解", "# 测试公司 2026 年三季报拆解").replace(
        "**判断：一般，收入同比 +12.0%、毛利率稳定。**",
        "**判断：一般，较 2026H1 收入同比 +12.0%、毛利率稳定。**",
    )
    res_q3_h1ref = run_check(h1_ref_in_q3, tmp_path, md_name="report_q3.md")
    assert status(res_q3_h1ref, "Q1") == "FAIL" and "单季" in desc(res_q3_h1ref, "Q1")

    legit = base.replace("营业成本 62.00 亿。", "营业成本 62.00 亿；单季营收 33.00 亿（同比 +1.5%）。")
    assert status(run_check(legit, tmp_path), "Q1") == "PASS"


def test_h7_v2_0_1_blocks_col1_col3_and_nonfinancial_count_bypass(tmp_path):
    """P1-3：H7 量化阈值仅认作废条件列，不认第 1 列/时点列，也不认「个/季/月」计数。"""
    bad_col0 = make_report(quant_falsify=False)
    for idx in (1, 2, 3):
        bad_col0 = bad_col0.replace(f"| 判断{idx} |", f"| 判断{idx}（占比 {20 + idx}%） |")
    assert status(run_check(bad_col0, tmp_path), "H7") == "FAIL"

    bad_units = make_report(quant_falsify=False).replace("若指标反转", "需求走弱 3 个月且涉及 2 季、3 个方面")
    assert status(run_check(bad_units, tmp_path), "H7") == "FAIL"

    bad_time_col0 = make_report(falsify_time=False).replace("| 判断1 |", "| 判断1（2026Q3 跟踪） |")
    assert status(run_check(bad_time_col0, tmp_path), "H7") == "FAIL"


def test_h3_v2_0_1_rejects_generic_count_units_in_conclusion(tmp_path):
    """P2-1：H3 结论判断不得以「3 个品类 / 2 家对手 / 5 笔交易」充当金融定量支撑。"""
    text = make_report(judgments=3, quant_judgments=False).replace(
        "经营趋势延续且保持稳定。",
        "覆盖 3 个品类、2 家对手与 5 笔合作。",
    )
    res = run_check(text, tmp_path)
    assert status(res, "H3") == "FAIL" and "定量" in desc(res, "H3")


def test_f3_v2_0_1_local_rejects_negative_py_statement(tmp_path):
    """P2-2a：F3 local 模式不得把「未使用任何 .py 脚本 / 未运行 calc_verify.py」误判为 PASS。"""
    base = make_report(sec6_py=False, sec6_ledger=False)
    for denial in (
        "- 自算说明：本稿未使用任何 .py 脚本，纯人工整理。",
        "- 自算说明：本期未运行 calc_verify.py，按披露表抄录。",
    ):
        text = base + "\n" + denial + "\n"
        res = run_check(text, tmp_path, skip_h8=True)
        assert status(res, "F3") == "FAIL", denial


def test_q3_v2_0_1_rejects_all_dash_silence_table(tmp_path):
    """P2-2b：Q3 不得放行说明列全为破折号占位（`| 问了没答 | — | — |`）的空壳沉默登记表。"""
    text = make_report(silence_section=False).replace(
        "## 六、",
        "### 5.2 沉默登记与未答之问\n\n| 类别 | 具体内容与原文位置 | 下次观察点 |\n|---|---|---|\n"
        "| 问了没答 | — | — |\n| 科目消失 | — | - |\n\n## 六、",
    )
    res = run_check(text, tmp_path)
    assert status(res, "Q3") == "FAIL"


def test_h1_v2_0_1_ignores_h2_inside_fenced_code_block(tmp_path):
    """P2-3：H1 应忽略 Markdown 围栏代码块里的 `## ...` 注释/示例行。"""
    raw = make_report()
    fenced = "\n```bash\n## 脚本预检步骤\npython3 scripts/validate_market.py bundle.json\n```\n"
    text = raw.replace("## 结论", fenced + "\n## 结论", 1)
    assert status(run_check(text, tmp_path), "H1") == "PASS"


def test_calc_margin_bridge_v2_0_1_hk_specs_and_negative_expense_warning():
    """P1-4a/c：港股比率桥按 market_specs 豁免税附与未单列研发（单列研发时正常算），并对负成本/费用发出告警。"""
    mod = load("calc_verify")
    hk_merged = _bundle(
        income={
            "2025Q3": {"total_revenue": 100.0e8, "operating_cost": 40.0e8, "sell_expense": 10.0e8,
                       "admin_expense": 15.0e8, "interest_expense": 1.0e8, "parent_net_profit": 25.0e8},
            "2026Q3": {"total_revenue": 120.0e8, "operating_cost": 45.0e8, "sell_expense": 12.0e8,
                       "admin_expense": 18.0e8, "interest_expense": 1.2e8, "parent_net_profit": 30.0e8},
        }
    )
    hk_merged["meta"]["market"] = "hk"
    res = mod.calc_margin_bridge(hk_merged, "2026Q3")
    by_key = {item["key"]: item for item in res["items"]}
    assert by_key["tax_surcharge_rate"]["exempt"] is True
    assert by_key["rd_rate"]["exempt"] is True
    assert "一般及行政开支" in (by_key["rd_rate"].get("exempt_reason") or "")
    assert by_key["int_exp_rate"]["exempt"] is False
    assert by_key["int_exp_rate"]["curr"] == pytest.approx(1.0)
    assert by_key["core_profit_margin"]["curr"] == pytest.approx((120 - 45 - 12 - 18 - 1.2) / 120 * 100)
    assert res["warnings"] == []

    # 港股单列研发时 rd_rate 正常计算、不豁免
    hk_merged["fields"]["rd_expense"] = {
        "unit": "CNY", "cumulative": True,
        "values": {
            "2025Q3": {"value": 5.0e8, "source": {"tier": "L2", "provider": "test"}},
            "2026Q3": {"value": 6.0e8, "source": {"tier": "L2", "provider": "test"}},
        },
    }
    res_rd = mod.calc_margin_bridge(hk_merged, "2026Q3")
    by_rd = {item["key"]: item for item in res_rd["items"]}
    assert by_rd["rd_rate"]["exempt"] is False
    assert by_rd["rd_rate"]["curr"] == pytest.approx(5.0)

    # 负成本/负费用告警
    neg_b = _bundle(
        income={
            "2026Q3": {"operating_revenue": 100.0e8, "operating_cost": -40.0e8,
                       "sell_expense": -8.0e8, "admin_expense": 5.0e8, "parent_net_profit": 30.0e8},
        }
    )
    res_neg = mod.calc_margin_bridge(neg_b, "2026Q3")
    assert res_neg["warnings"], "负成本/负费用必须产生警告"
    joined = "；".join(res_neg["warnings"])
    assert "operating_cost" in joined and "sell_expense" in joined


def test_print_quality_checks_v2_0_1_uses_bundle_currency_suffix_for_assets(capsys):
    """P1-4b：资产端转固监测使用 _money_suffix(bundle) 标注币种，非 CNY 美元包不得硬编码 `亿`。"""
    mod = load("calc_verify")
    b = _bundle(
        income={
            "2026Q3": {"total_revenue": 250.0e8, "operating_cost": 120.0e8, "sga_expense": 25.0e8,
                       "rd_expense": 15.0e8, "parent_net_profit": 70.0e8},
        },
        balance={
            "2026Q2": {"fixed_assets": 100.0e8, "construction_in_progress": 50.0e8},
            "2026Q3": {"fixed_assets": 120.0e8, "construction_in_progress": 30.0e8},
        },
    )
    b["meta"]["market"] = "us"
    b["meta"]["currency"] = "USD"
    for f in b["fields"].values():
        f["unit"] = "USD"
    mod._print_quality_checks(b, "2026Q3")
    out = capsys.readouterr().out
    assert "120.00 亿 USD" in out
    assert "30.00 亿 USD" in out
    assert "120.00亿(" not in out


def test_calc_verify_v2_0_1_docstring_lists_quality_functions():
    """P2-3：calc_verify.py 顶部 docstring 须涵盖三个新增质量穿透纯函数。"""
    src = (SCRIPTS / "calc_verify.py").read_text(encoding="utf-8")
    head = src[:2500]
    for fn in ("calc_margin_bridge", "calc_attribution_check", "calc_capex_asset_check"):
        assert fn in head, f"calc_verify.py 顶部 docstring 漏列 {fn}"


# ================================================================ v2.0.3 引用定位后置文末（正文零裸定位）

def test_q2_v2_0_3_passes_when_all_locators_in_sources_section(tmp_path):
    """正文只写自然语言与轻量注脚 [1]，所有裸定位（文件名/L行号/[call ...]）放第六节 → Q2 与 H8 均 PASS。"""
    write_transcript(tmp_path / "transcripts", "2026Q3_transcript.md")
    base = make_report(primary_source=False, company=None, calls=())
    clean = (
        base.replace("营业成本 62.00 亿。", "营业成本 62.00 亿[1]。")
        + "\n### 6.1 数据引用与原文定位\n\n"
        + "- [1] `09961_2026_Q3公告.txt L409`；业绩会印证 `[call 2026Q3 00:12]`\n"
    )
    res = run_check(clean, tmp_path)
    assert status(res, "Q2") == "PASS", desc(res, "Q2")
    assert status(res, "H8") == "PASS", desc(res, "H8")


def test_q2_v2_0_3_fails_when_inline_locator_in_body(tmp_path):
    """正文（结论/一/二/五节）出现 L10+、第N行、*.txt/*.htm 或 [call ...] → Q2 FAIL 且提示移至文末。"""
    write_transcript(tmp_path / "transcripts", "2026Q3_transcript.md")
    clean_base = (
        make_report(primary_source=False, company=None, calls=(), quality_dims=3)
        .replace("营业成本 62.00 亿。", "营业成本 62.00 亿[1]。")
        + "\n### 6.1 数据引用与原文定位\n\n- [1] `09961_2026_Q3公告.txt L409`\n"
    )
    bad_samples = (
        ("结论", clean_base.replace("占比 30%。", "占比 30%（L409）。", 1)),
        ("一节行号", clean_base.replace("营业成本 62.00 亿[1]。", "营业成本 62.00 亿（第 42 行）。")),
        ("一节文件名", clean_base.replace("营业成本 62.00 亿[1]。", "营业成本 62.00 亿（`09961_2026Q3.txt`）。")),
        ("二节htm", clean_base.replace("核心利润 21.50 亿", "核心利润 21.50 亿（`d150743.htm`）")),
        ("二节call", clean_base.replace("经营现金流 12.00 亿", "经营现金流 12.00 亿（[call 2026Q3 00:12]）")),
        ("五节行号", clean_base.replace("已检索公开公告与电话会渠道；2026 年报复核", "见 `2026_H1.txt L99`；2026 年报复核")),
    )
    for tag, md in bad_samples:
        assert md != clean_base, f"{tag} fixture 未发生替换"
        res = run_check(md, tmp_path)
        assert status(res, "Q2") == "FAIL", f"{tag} 应 FAIL：{res}"
        assert "移至文末" in desc(res, "Q2"), f"{tag} 提示缺「移至文末」：{desc(res, 'Q2')}"


def test_q2_v2_0_3_allows_natural_prose_and_footnote_nums_in_body(tmp_path):
    """防误杀：正文自然语言载体、rules-numeric.md、L1/L3-核分级标签与轻量 [1] 注脚正常 PASS。"""
    base = make_report(primary_source=False, company=None, calls=())
    md = (
        base.replace(
            "营业成本 62.00 亿。",
            "据 2026 年三季报利润表[1]，见 `rules-numeric.md` §4，来源【L1】【L3-核】。",
        )
        + "\n### 6.1 数据引用与原文定位\n\n- [1] `09961_2026_Q3公告.txt L409`\n"
    )
    res = run_check(md, tmp_path)
    assert status(res, "Q2") == "PASS", desc(res, "Q2")




