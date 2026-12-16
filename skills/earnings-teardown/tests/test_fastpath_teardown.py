"""Red-first tests for earnings-teardown compiled fast-path compile_ring and hydrate_ring."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = SKILL_DIR / "scripts"
SAMPLE_BUNDLE = SKILL_DIR / "examples" / "sample-bundle.json"


def test_teardown_fastpath_scripts_help_and_fail_fast(tmp_path: Path) -> None:
    for name in ("compile_ring.py", "hydrate_ring.py"):
        script = SCRIPTS_DIR / name
        assert script.is_file(), f"missing {script}"
        proc = subprocess.run(
            [sys.executable, "-I", "-B", str(script), "--help"],
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"{name} -I -B --help failed: {proc.stderr}"

        bad_shared = tmp_path / "bad_shared"
        bad_shared.mkdir(exist_ok=True)
        env = dict(os.environ, INVEST_SHARED_HOME=str(bad_shared))
        proc_bad = subprocess.run(
            [sys.executable, str(script), "--help"],
            capture_output=True,
            text=True,
            env=env,
        )
        assert proc_bad.returncode != 0
        assert "INVEST_SHARED_HOME" in (proc_bad.stdout + proc_bad.stderr)


def test_teardown_compile_hydrate_and_ste_lint_pass(tmp_path: Path) -> None:
    dossier_core_dir = SKILL_DIR.parent / "invest-shared" / "scripts"
    if str(dossier_core_dir) not in sys.path:
        sys.path.insert(0, str(dossier_core_dir))
    import dossier_core

    out_dir = tmp_path / "compiled"
    out_dir.mkdir()
    mat_dir = tmp_path / "materials"
    tr_dir = mat_dir / "transcripts"
    tr_dir.mkdir(parents=True)
    (mat_dir / "sample_2026_q3.txt").write_text(
        "\n".join([
            "2026 年第三季度报告",
            "合并利润表：单季营业收入 12.1 亿元，毛利率保持在 39% 以上。",
            "合并现金流量表：经营活动现金流净额保持正流入。",
        ]),
        encoding="utf-8",
    )
    (tr_dir / "2026Q3_transcript.md").write_text(
        "# sh600000 2026Q3 transcript\n"
        "来源: 巨潮公告 2026Q3 业绩说明会\n"
        "URL: https://www.cninfo.com.cn/ir/2026q3\n"
        "拉取日: 2026-12-13\n"
        "层级: L1\n\n"
        "管理层发言：Q3 订单需求平稳。\n"
        "Q&A：研发费用率受新产品研发周期影响上升。\n",
        encoding="utf-8",
    )

    dossier = dossier_core.build_shared_dossier(
        SAMPLE_BUNDLE, materials_dir=mat_dir, period="FY2026Q3"
    )
    dossier_path = out_dir / "dossier.json"
    dossier_path.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")

    c_proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "compile_ring.py"),
            "--bundle",
            str(SAMPLE_BUNDLE),
            "--dossier",
            str(dossier_path),
            "--out-dir",
            str(out_dir),
            "--period",
            "FY2026Q3",
            "--json",
        ],
        capture_output=True,
        text=True,
    )
    assert c_proc.returncode == 0, c_proc.stderr
    c_res = json.loads(c_proc.stdout)
    assert c_res["ok"] is True
    assert (out_dir / "brief_teardown.md").is_file()
    assert (out_dir / "precalc" / "teardown_verify.json").is_file()
    brief_txt = (out_dir / "brief_teardown.md").read_text(encoding="utf-8")
    assert "STE" in brief_txt

    # Note: keep judgment prose strictly STE 100% compliant (short active sentences, zero 被/弱动词/黑话)
    judgment = tmp_path / "judgment_teardown.md"
    judgment.write_text(
        """<!-- BLOCK: meta -->
```json
{
  "accounting_standard": "中国企业会计准则",
  "report_period_label": "2026 年第三季度",
  "dynamic_lens": "主业收入增速、研发费用率变化与现金回款质量",
  "verdict_summary": "公司主业保持增长。护城河稳固。研发费用率上升拖累单季净利。现金回款与资产结构健康。"
}
```

<!-- BLOCK: core_overview -->
单季营业收入同比增长，毛利率稳步上行 [1]。近 4 季滚动（TTM）营业收入与自由现金流维持正向表现 [2]。公司投入新产品研发，推升当季费用率。

<!-- BLOCK: issues_list -->
1. **议题一（最高优先级｜单季毛利率与利润率分化）**：Q3 单季毛利率同比上升，核心利润率回落 1.5 个百分点，需核查研发投入节奏。
2. **议题二（次高优先级｜现金流转化与资本开支）**：Q3 经营活动现金流同比增长 5.4%，自由现金流充裕，资本开支维持低位。

<!-- BLOCK: open_question -->
季报未拆分新产品线单独毛利。此缺口限制了分品类盈利测算。我们将在下期年报附注核验分产品明细。

<!-- BLOCK: issues_detail -->
### 1.1 议题一：单季毛利率与利润率分化

**异动起点**。Q3 单季营收与毛利同步增长，核心利润率同比小幅回落。

**核查路径与假设检验**。我们围绕产品结构与费用投放核查两项假设。

- **假设 A（高毛利产品占比提升）→ 已证实。** 毛利率同比上行，产品结构持续优化 [1]。
- **假设 B（研发费用集中投放）→ 已证实。** 研发费用同比增加，管理层在业绩会确认新项目进入测试期 [2]。

**分层判断与护城河含义**。
- **L1 财报实锤层**：利润表确认研发费用增加与毛利率改善同步发生 [1]。
- **L2/L3 推论与披露缺口**：业绩会沟通验证新产品推进节奏，但季报未披露分品类毛利，不单因归因 [2]。
- **对护城河的实质影响**：研发投入属于主动投入，并未削弱长期竞争壁垒。

> **延伸关注点（暂未展开，可按需追问）**：
> 1. **新产品交付时间表**。后续看年报订单与收入确认节奏。

### 1.2 议题二：现金流转化与资本开支

**异动起点**。Q3 单季经营活动现金流与自由现金流均保持正向增长。

**核查路径与假设检验**。回款速度与应收账款账龄同步核查。

- **假设 A（下游回款保持平稳）→ 已证实。** 销售收现表现正常，应收账款增速温和 [1]。

**分层判断与护城河含义**。
- **L1 财报实锤层**：现金流量表确认经营现金流高于当期净利润 [1]。
- **L2/L3 推论与披露缺口**：短期下游付款节奏稳定，无异常账期变化。
- **对护城河的实质影响**：公司对下游仍具备稳固议价力。

> **延伸关注点（暂未展开，可按需追问）**：
> 1. **固定资产投资节奏**。关注下期资本开支指引。

<!-- BLOCK: baseline_and_valuation -->
- **常规业务支柱**。核心业务支柱维持正增长，两年年报至近 4 季滚动（TTM）趋势平稳 [1]。
- **费用控制与权益归属**。销售及管理费用率保持平稳，归母净利润占比与归母权益占比一致。
- **资本开支与资产安全**。货币资金高于有息负债，净现金充裕，无短期流动性压力。
- **当前估值参考**：按当前收盘价与总股本计算市值，企业价值与市盈率（PE）仅供定价对照，不构成买卖建议。

**已核实、影响不大的次要波动（确认全表已查明，不占用正文篇幅）**：
1. **财务费用小幅波动**。利息收入随现金余额变化，不影响主业判断。

<!-- BLOCK: falsify_rows -->
| 1. 单季毛利率与利润率分化 | 连续两季单季毛利率跌破 35% 且研发未产出 | FY2026 年报 | 重估产品竞争判断 |
| 2. 现金流转化与议价力 | 连续两季经营现金流低于归母净利润 0.80 倍 | FY2026 年报 | 重估回款质量判断 |

<!-- BLOCK: silence_rows -->
| 口径切换 | 本期无 | 下期年报附注核实 |
| 缺席量化指引 | 管理层未给出明年研发费用率目标区间 | 下期年报核实 |

<!-- BLOCK: prior_tracking -->
1. **上期费用率跟踪项**。本期研发费用率上升，下期继续观察。
""",
        encoding="utf-8",
    )

    for mode in ("local", "cloud"):
        out_md = tmp_path / f"report_teardown_{mode}.md"
        h_proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "hydrate_ring.py"),
                "--dossier",
                str(dossier_path),
                "--judgment",
                str(judgment),
                "--out",
                str(out_md),
                "--mode",
                mode,
                "--run-lint",
                "--json",
            ],
            capture_output=True,
            text=True,
        )
        assert h_proc.returncode == 0, f"mode={mode} stderr={h_proc.stderr}\nstdout={h_proc.stdout}"
        res = json.loads(h_proc.stdout)
        assert res["ok"] is True, res
        assert res["failed_codes"] == []
        assert res["warn_codes"] == [], f"Unexpected warnings in mode={mode}: {res['lint']}"


def test_teardown_operating_margin_vs_core_margin_separation(tmp_path: Path) -> None:
    dossier_core_dir = SKILL_DIR.parent / "invest-shared" / "scripts"
    if str(dossier_core_dir) not in sys.path:
        sys.path.insert(0, str(dossier_core_dir))
    import dossier_core

    out_dir = tmp_path / "compiled_sep"
    out_dir.mkdir()
    dossier = dossier_core.build_shared_dossier(SAMPLE_BUNDLE, period="FY2026Q3")
    dossier_path = out_dir / "dossier.json"
    dossier_path.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")

    p_c = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "compile_ring.py"), "--bundle", str(SAMPLE_BUNDLE), "--dossier", str(dossier_path), "--out-dir", str(out_dir), "--period", "FY2026Q3", "--json"],
        capture_output=True,
        text=True,
    )
    assert p_c.returncode == 0, p_c.stderr

    sum_path = out_dir / "precalc" / "teardown_summary.json"
    summary = json.loads(sum_path.read_text(encoding="utf-8"))
    summary["sq"]["values"]["operating_margin_pct"] = 31.81
    summary["sq"]["values"]["core_margin_pct"] = 31.0
    sum_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    j_ok = tmp_path / "j_sep_ok.md"
    j_ok.write_text(
        """<!-- BLOCK: meta -->
```json
{"accounting_standard": "中国企业会计准则", "report_period_label": "2026 年第三季度", "dynamic_lens": "利润率结构", "verdict_summary": "公司利润率维持稳定。"}
```
<!-- BLOCK: core_overview -->
单季营业利润率 31.81%，核心利润率 31.0% [1]。
""",
        encoding="utf-8",
    )
    p_ok = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dossier_path), "--judgment", str(j_ok), "--out", str(tmp_path / "r_sep_ok.md"), "--json"],
        capture_output=True,
        text=True,
    )
    assert p_ok.returncode == 0, p_ok.stdout
    res_ok = json.loads(p_ok.stdout)
    assert res_ok["grounding"]["ok"] is True
    assert res_ok["grounding"]["checked"] >= 2

    j_bad = tmp_path / "j_sep_bad.md"
    j_bad.write_text(
        '<!-- BLOCK: core_overview -->\n单季营业利润率 79.5% [1]。\n',
        encoding="utf-8",
    )
    p_bad = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dossier_path), "--judgment", str(j_bad), "--out", str(tmp_path / "r_sep_bad.md"), "--json"],
        capture_output=True,
        text=True,
    )
    assert p_bad.returncode == 1
    res_bad = json.loads(p_bad.stdout)
    assert res_bad["ok"] is False
    assert "NUMERIC_GROUNDING_MISMATCH" in res_bad["failed_codes"]


def test_teardown_brief_full_context_and_hydrated_appendix_tables(tmp_path: Path) -> None:
    import copy

    raw = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    b = copy.deepcopy(raw)
    # Ensure inventory and fixed_assets exist so DSO/DIO and Table C new columns populate cleanly
    if "fixed_assets" not in b["fields"]:
        fa_vals = {}
        for p, v in b["fields"]["cash_and_equivalents"]["values"].items():
            fa_vals[p] = {"value": 300.0, "period_end": v["period_end"], "source": v["source"]}
        b["fields"]["fixed_assets"] = {"unit": b["fields"]["cash_and_equivalents"]["unit"], "cumulative": False, "values": fa_vals}
    bpath = tmp_path / "td_bundle.json"
    bpath.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")

    # Build rich dossier with >12 evidence items so transcript sits at ref_num=14, plus peers, announcements, note_index
    registry = [
        {
            "id": f"E{i}",
            "ref_num": i,
            "level": "L1",
            "category": "rpo_backlog" if i > 1 else "segments",
            "file": "sample_2026_q3.txt",
            "line_start": i * 20,
            "line_end": i * 20 + 10,
            "section": "分部数据" if i == 1 else f"附注条目 {i}",
            "summary": "分部收入与毛利率拆分" if i == 1 else f"常规附注条目 {i}",
            "excerpt": "L20: 主业核心分部收入增长 8.4%，高毛利产品占比提升。" if i == 1 else f"常规附注文本 {i}",
        }
        for i in range(1, 14)
    ] + [
        {
            "id": "E14",
            "ref_num": 14,
            "level": "L1.5",
            "category": "transcript_qa",
            "file": "2026Q3_transcript.md",
            "line_start": 45,
            "line_end": 70,
            "section": "Q&A",
            "summary": "管理层回应研发投入节奏与资本开支计划",
            "excerpt": "L45: CFO 回应研发投入集中在核心技术迭代，全年资本开支维持审慎区间。",
        }
    ]
    mat_dir = tmp_path / "materials"
    tr_dir = mat_dir / "transcripts"
    tr_dir.mkdir(parents=True)
    (mat_dir / "sample_2026_q3.txt").write_text(
        "\n".join(["2026Q3 Report", *(["filler line"] * 25), "主业核心分部收入增长 8.4%，高毛利产品占比提升。"]),
        encoding="utf-8",
    )
    (tr_dir / "2026Q3_transcript.md").write_text(
        "\n".join([
            "# sz000000 2026Q3 transcript",
            "来源: 官方业绩会",
            "URL: https://example.com/ir",
            "拉取日: 2026-12-14",
            "层级: L1",
            *[f"发言记录第 {k} 行" for k in range(40)],
            "Q&A：CFO 回应研发投入集中在核心技术迭代，全年资本开支维持审慎区间。",
            "后续补充说明：核心产品毛利率稳步上行。",
        ]),
        encoding="utf-8",
    )
    dossier = {
        "schema_version": "1.0",
        "meta": {"company": "样本公司", "code": "sz000000", "market": "cn", "currency": "CNY", "quote_currency": "CNY", "period": "FY2026Q3", "as_of": "2026-12-14", "materials_dir": str(mat_dir)},
        "issues": [],
        "transcript_meta": {"status": "ok", "file": "2026Q3_transcript.md", "body_period": "FY2026Q3", "has_qa": True, "nav_noise_stripped": 3},
        "anomaly_triggers": [{"code": "capex_surge", "severity": "high", "title": "资本开支变化", "detail": "关注转固进度"}],
        "announcements": [{"date": "2026-10-28", "title": "2026年第三季度报告", "l0_flagged": False}],
        "note_index": [{"file": "sample_2026_q3.txt", "line": 88, "heading": "主营业务分行业与分产品收入"}],
        "peer_summaries": [{"company": "可比龙头", "period": "FY2025", "revenue_yoy": 0.11, "gross_margin": 0.42, "operating_margin": 0.25, "roe": 0.22, "ocf_to_np": 1.15, "capex_to_rev": 0.04}],
        "evidence_registry": registry,
    }
    out_dir = tmp_path / "compiled_rich"
    out_dir.mkdir()
    dpath = out_dir / "dossier.json"
    dpath.write_text(json.dumps(dossier, ensure_ascii=False), encoding="utf-8")

    # Structured Wave-1 report with conclusion/risk/falsify lines beyond first 18 lines
    w1_path = tmp_path / "w1_3r.md"
    w1_path.write_text(
        "# 3R 报告\n" + "\n".join(f"常规背景行 {i}" for i in range(1, 22)) + "\n"
        "## 2. Right People\n"
        "- ✅ **P1 资本配置**：分红稳健。\n"
        "### 判断—证伪对照表\n"
        "| H1 | 毛利率 | 连续两年低于 35% | FY2027 年报 | 降级 |\n",
        encoding="utf-8",
    )

    cp = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "compile_ring.py"), "--bundle", str(bpath), "--dossier", str(dpath), "--out-dir", str(out_dir), "--period", "FY2026Q3", "--wave1-inputs", str(w1_path), "--json"],
        capture_output=True,
        text=True,
    )
    assert cp.returncode == 0, cp.stderr
    brief_txt = (out_dir / "brief_teardown.md").read_text(encoding="utf-8")
    assert "三层滚动核心指标预计算表" in brief_txt
    assert "近五季度资产负债表追踪" in brief_txt
    assert "质量穿透（比率桥 / 归属 / 资产端）" in brief_txt
    assert "离线可比同行核心指标" in brief_txt
    assert "可比龙头" in brief_txt
    assert "主业核心分部收入增长 8.4%" in brief_txt
    assert "CFO 回应研发投入集中在核心技术迭代" in brief_txt  # [14] >12 still embedded!
    assert "主营业务分行业与分产品收入" in brief_txt
    assert "判断—证伪对照表" in brief_txt
    assert "TTM 周转天数" in brief_txt

    # Hydrate clean judgment & verify Table B & Table C additions pass W1 + W2 STE with 0 WARN
    j_rich = tmp_path / "j_rich.md"
    j_rich.write_text(
        """<!-- BLOCK: meta -->
```json
{"accounting_standard": "中国企业会计准则", "report_period_label": "2026 年第三季度", "dynamic_lens": "主业收入增速与现金回款", "verdict_summary": "公司主业保持增长。盈利结构稳定。现金回款质量稳健。"}
```
<!-- BLOCK: core_overview -->
单季营业收入保持增长，毛利率稳步上行 [1]。近 4 季滚动（TTM）营业收入与自由现金流维持正向表现 [14]。

<!-- BLOCK: issues_list -->
1. **议题一（最高优先级｜主业分部盈利与费用变化）**：Q3 单季毛利率提升 1.2 个百分点，主业收入同比上升 5.4%，需跟踪费用投入节奏。
2. **议题二（次高优先级｜现金流转化与固定资产周转）**：Q3 经营活动现金流同比增长 5.4%，期末固定资产维持 3.0 亿元。

<!-- BLOCK: open_question -->
季报未拆分细项产品毛利，下期年报附注继续核实。

<!-- BLOCK: issues_detail -->
### 1.1 议题一：主业分部盈利与费用变化

**异动起点**。Q3 单季主业营收保持增长，高毛利产品占比提高 [1]。

**核查路径与假设检验**。我们围绕产品结构与管理层费用指引核查假设。

- **假设 A（高毛利产品推动盈利改善）→ 已证实。** 利润表显示毛利率维持稳定 [1]。

**分层判断与护城河含义**。
- **L1 财报实锤层**：三表证实营收与核心利润稳健增长 [1]。
- **L2/L3 推论与披露缺口**：管理层在业绩会确认研发投放聚焦技术迭代 [14]。
- **对护城河的实质影响**：主业产品竞争壁垒保持稳固。

> **延伸关注点（暂未展开，可按需追问）**：
> 1. **分品类盈利明细**。下期年报附注核实。

### 1.2 议题二：现金流转化与固定资产周转

**异动起点**。Q3 经营活动现金流充裕，资本开支保持低位。

**核查路径与假设检验**。核查回款周期与固定资产变动。

- **假设 A（下游回款保持稳定）→ 已证实。** 现金流量表显示回款稳健 [1]。

**分层判断与护城河含义**。
- **L1 财报实锤层**：现金流量表确认自由现金流为正 [1]。
- **L2/L3 推论与披露缺口**：短期产能投入保持审慎 [14]。
- **对护城河的实质影响**：公司对上下游议价力稳定。

> **延伸关注点（暂未展开，可按需追问）**：
> 1. **在建工程转固进度**。关注后续季度公告。

<!-- BLOCK: baseline_and_valuation -->
- **常规业务支柱**。核心支柱保持正增长，近 4 季滚动（TTM）表现平稳 [1]。
- **费用控制与权益归属**。营业费用率维持稳定，归母权益归属清晰。
- **资本开支与资产安全**。净现金充裕，无短期流动性压力。
- **当前估值参考**：按当前股价与总股本计算市盈率（PE），仅供客观对照，不构成买卖建议。

**已核实、影响不大的次要波动（确认全表已查明，不占用正文篇幅）**：
1. **其他收益微调**。规模较小，不影响主业判断。

<!-- BLOCK: falsify_rows -->
| 1. 主业盈利能力 | 连续两季毛利率跌破 35% | FY2026 年报 | 重估产品竞争判断 |
| 2. 现金流转化 | 连续两季经营现金流低于净利 0.80 倍 | FY2026 年报 | 重估回款质量判断 |

<!-- BLOCK: silence_rows -->
| 口径切换 | 本期无 | 下期年报核实 |

<!-- BLOCK: prior_tracking -->
1. **上期费用跟踪项**。本期费用率保持平稳，下期继续观察。
""",
        encoding="utf-8",
    )
    rep_path = tmp_path / "rep_rich.md"
    hp = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dpath), "--judgment", str(j_rich), "--out", str(rep_path), "--precalc-dir", str(out_dir / "precalc"), "--mode", "local", "--run-lint", "--json"],
        capture_output=True,
        text=True,
    )
    assert hp.returncode == 0, hp.stdout + "\n" + hp.stderr
    h_res = json.loads(hp.stdout)
    assert h_res["ok"] is True
    assert h_res["failed_codes"] == []
    assert h_res["warn_codes"] == [], h_res["lint"]
    rep_md = rep_path.read_text(encoding="utf-8")
    assert "| 营业费用率 |" in rep_md
    assert "| 核心利润获现率 |" in rep_md
    assert "应收账款周转天数（DSO）" in rep_md
    assert "| 期末期次 | 总现金及等价物 | 总有息负债 | 净现金 | 应收账款 | 存货 | 合同负债 | 固定资产 |" in rep_md


def test_teardown_detective_web_evidence_and_strict_tx_tracking_gate(tmp_path: Path) -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("et_compile_web", SCRIPTS_DIR / "compile_ring.py")
    assert spec is not None and spec.loader is not None
    cr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cr)

    raw = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    bpath = tmp_path / "b.json"
    bpath.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    dossier = {
        "schema_version": "1.0",
        "meta": {"company": raw["meta"]["company"], "code": raw["meta"]["code"], "market": "cn", "currency": "CNY", "period": raw["meta"]["data_through"]},
        "issues": [],
        "prior_tracking_items": [
            {"id": "TX-005", "file": "prior_tracking.json", "line": 1, "text": "新AI亏损是否收窄"},
            {"id": "TX-006", "file": "prior_tracking.json", "line": 2, "text": "算力预付款是否回落"},
        ],
        "evidence_registry": [
            {"ref_num": 1, "level": "L1", "category": "income_opex", "file": "q3.txt", "line_start": 10, "line_end": 20, "section": "利润表", "summary": "利润表", "excerpt": "主业稳健"},
        ],
    }
    dpath = tmp_path / "d.json"
    dpath.write_text(json.dumps(dossier, ensure_ascii=False), encoding="utf-8")
    out_dir = tmp_path / "compiled"
    c_res = cr.compile_ring(bundle_path=bpath, dossier_path=dpath, out_dir=out_dir, period=raw["meta"]["data_through"])
    assert c_res["ok"] is True
    brief = Path(c_res["brief_path"]).read_text(encoding="utf-8")
    assert "google:search" in brief and "PRIOR_TRACKING_OMITTED" in brief and "<!-- BLOCK: web_evidence -->" in brief

    # 1) Omitting TX-006 triggers PRIOR_TRACKING_OMITTED
    j_miss = tmp_path / "j_miss.md"
    j_miss.write_text(
        """<!-- BLOCK: meta -->
```json
{"accounting_standard": "中国企业会计准则", "report_period_label": "2026 年第三季度", "dynamic_lens": "盈利与现金流", "verdict_summary": "公司主业运行平稳。"}
```
<!-- BLOCK: core_overview -->
单季主业保持增长，同季同行资本开支 504.77 亿元 [1][W1]。
<!-- BLOCK: issues_list -->
1. **议题一（成本与投入）**：核查成本结构 [1]。
<!-- BLOCK: open_question -->
下期年报核实明细。
<!-- BLOCK: issues_detail -->
### 1.1 议题一：成本与投入
**异动起点**。主业保持增长 [1]。
**核查路径与假设检验**。对比同行同季资本开支 504.77 亿元 [W1]。
- **假设 A（行业共振）→ 已证实。** 同行同步扩投 [W1]。
**分层判断与护城河含义**。
- **L1 财报实锤层**：主表数据一致 [1]。
- **L2/L3 推论与披露缺口**：同季同行数据佐证行业趋势 [W1]。
- **对护城河的实质影响**：主业竞争力稳固。
> **延伸关注点（暂未展开，可按需追问）**：
> 1. **折旧节奏**。下期年报核查。
<!-- BLOCK: baseline_and_valuation -->
- **常规业务支柱**。稳健 [1]。
- **费用控制与权益归属**。清晰。
- **资本开支与资产安全**。可控。
- **当前估值参考**：仅供客观对照，不构成买卖建议。
**已核实、影响不大的次要波动（确认全表已查明，不占用正文篇幅）**：
1. **其他微调**。影响有限。
<!-- BLOCK: falsify_rows -->
| 1. 主业盈利 | 连续两季毛利率跌破 30% | FY2026 年报 | 重估判断 |
<!-- BLOCK: silence_rows -->
| 口径切换 | 本期无 | 下期年报核实 |
<!-- BLOCK: prior_tracking -->
1. **TX-005**。本期已核查，继续跟踪。
<!-- BLOCK: web_evidence -->
| W1 | 同业对标 | 2026 年 11 月 19 日同行公告单季资本开支 504.77 亿元 | https://example.com/peer.pdf | L1-竞品 |
""",
        encoding="utf-8",
    )
    hp_miss = subprocess.run(
        [sys.executable, "-B", str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dpath), "--judgment", str(j_miss), "--out", str(tmp_path / "r_miss.md"), "--precalc-dir", str(out_dir / "precalc"), "--mode", "local", "--json"],
        capture_output=True,
        text=True,
    )
    res_miss = json.loads(hp_miss.stdout)
    assert res_miss["ok"] is False
    assert "PRIOR_TRACKING_OMITTED" in res_miss["failed_codes"]
    assert res_miss["missing_tracking_ids"] == ["TX-006"]

    # 2) Addressing both TX-005 & TX-006 passes cleanly and renders web_evidence in ### 3.3
    j_ok = tmp_path / "j_ok.md"
    j_ok.write_text(
        j_miss.read_text(encoding="utf-8").replace(
            "1. **TX-005**。本期已核查，继续跟踪。",
            "1. **TX-005**。本期已核查，继续跟踪。\n2. **TX-006**。本期预付款仍高，继续跟踪。",
        ),
        encoding="utf-8",
    )
    out_ok = tmp_path / "r_ok.md"
    hp_ok = subprocess.run(
        [sys.executable, "-B", str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dpath), "--judgment", str(j_ok), "--out", str(out_ok), "--precalc-dir", str(out_dir / "precalc"), "--mode", "local", "--json"],
        capture_output=True,
        text=True,
    )
    res_ok = json.loads(hp_ok.stdout)
    assert res_ok["ok"] is True, res_ok
    assert res_ok["web_evidence"]["ok"] is True and res_ok["missing_tracking_ids"] == []
    assert "外部联网与竞品核查索引" in out_ok.read_text(encoding="utf-8")


def test_teardown_table_c_no_narrow_fallback_and_goodwill_period(tmp_path: Path) -> None:
    """Table C must emit '—' instead of mixing narrow net_cash when term_deposits_yi is None, and tag goodwill period."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("et_compile_tc", SCRIPTS_DIR / "compile_ring.py")
    cr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cr)

    raw = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    b = dict(raw)
    b["meta"] = dict(raw["meta"], market="hk", currency="CNY", data_through="FY2026Q3")
    b["fields"] = json.loads(json.dumps(raw["fields"]))
    b_unit = b["fields"]["cash_and_equivalents"].get("unit", "CNY_mn")
    mult = 100.0 if b_unit.endswith("_mn") else 1e8
    b["fields"]["cash_and_equivalents"]["values"]["FY2026Q3"] = {"value": 2317.17 * mult, "period_end": "2026-09-30"}
    b["fields"].setdefault("interest_bearing_debt", {"unit": b_unit, "cumulative": False, "values": {}})
    b["fields"]["interest_bearing_debt"]["values"]["FY2026Q3"] = {"value": 5391.29 * mult, "period_end": "2026-09-30"}
    for hp_p, hp_d in (("FY2026H1", "2026-06-30"), ("FY2025", "2025-12-31"), ("FY2025Q3", "2025-09-30")):
        b["fields"]["interest_bearing_debt"]["values"][hp_p] = {"value": 10.0 * mult, "period_end": hp_d}

    dossier = {
        "schema_version": "1.0",
        "meta": {"company": "腾讯控股", "code": "00700.HK", "market": "hk", "currency": "CNY", "quote_currency": "HKD", "period": "FY2026Q3", "as_of": "2026-12-16"},
        "issues": [],
        "filing_supplemental": {
            "term_deposits_total_yi": 2940.10,
            "term_deposits_and_other_yi": 2940.10,
            "goodwill_yi": 168.78,
            "goodwill_period": "FY2025",
        },
        "ground_truth_pool": {"operating_profit": [591.0, 2200.0]},
        "evidence_registry": [
            {"ref_num": 1, "level": "L1", "category": "balance_notes", "file": "2026_q3.txt", "line_start": 10, "line_end": 20, "section": "BS", "summary": "BS", "excerpt": "定期存款 294,010"},
        ],
    }

    bs_5q = cr._build_bs_5q(b, "FY2026Q3", dossier=dossier)
    hist_rows = [r for r in bs_5q if r["period"] != "FY2026Q3"]
    assert hist_rows and any(r.get("net_cash_yi") is not None and r.get("term_deposits_yi") is None for r in hist_rows)

    bpath = tmp_path / "b.json"
    bpath.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    dpath = tmp_path / "d.json"
    dpath.write_text(json.dumps(dossier, ensure_ascii=False), encoding="utf-8")
    out_dir = tmp_path / "compiled"
    c_res = cr.compile_ring(bundle_path=bpath, dossier_path=dpath, out_dir=out_dir, period="FY2026Q3")
    assert c_res["ok"] is True
    brief = Path(c_res["brief_path"]).read_text(encoding="utf-8")
    assert "FY2025末账面商誉 168.78" in brief

    # Verify Table C rows in brief_teardown.md never fall back to narrow net_cash_yi for historical rows
    for r in hist_rows:
        if r.get("term_deposits_yi") is None:
            row_prefix = f"| {r['period']} |"
            matching = [ln for ln in brief.splitlines() if ln.startswith(row_prefix)]
            assert matching, f"missing row {row_prefix} in brief"
            cols = [c.strip() for c in matching[-1].strip("|").split("|")]
            assert cols[2] == "—" and cols[4] == "—", matching[-1]

    # Also test hydrate_ring.py rendering Table C directly via summary JSON
    import importlib.util as _iu
    hspec = _iu.spec_from_file_location("et_hydrate_tc", SCRIPTS_DIR / "hydrate_ring.py")
    hr = _iu.module_from_spec(hspec)
    hspec.loader.exec_module(hr)
    summary = json.loads((out_dir / "precalc" / "teardown_summary.json").read_text(encoding="utf-8"))
    rendered = hr._render_appendix_tables(summary)
    assert "历史期次缺定期存款明细时标「—」，不以狭义净现金混充。" in rendered
    for r in hist_rows:
        if r.get("term_deposits_yi") is None:
            row_prefix = f"| {r['period']} |"
            matching = [ln for ln in rendered.splitlines() if ln.startswith(row_prefix)]
            assert matching
            cols = [c.strip() for c in matching[-1].strip("|").split("|")]
            assert cols[2] == "—" and cols[4] == "—", matching[-1]


def test_teardown_broad_net_cash_core_profit_fallback_and_prior_tracking(tmp_path: Path) -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("et_compile_test", SCRIPTS_DIR / "compile_ring.py")
    cr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cr)

    raw = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    b = dict(raw)
    b["meta"] = dict(raw["meta"], market="hk", currency="CNY", data_through="FY2026Q3")
    b["fields"] = json.loads(json.dumps(raw["fields"]))
    # Set HK balance sheet narrow cash=2317.17, debt=5391.29, while supplemental term_deposits_total_yi=2940.10
    b_unit = b["fields"]["cash_and_equivalents"].get("unit", "CNY_mn")
    mult = 100.0 if b_unit.endswith("_mn") else 1e8
    b["fields"]["cash_and_equivalents"]["values"]["FY2026Q3"] = {"value": 2317.17 * mult, "period_end": "2026-09-30"}
    b["fields"].setdefault("interest_bearing_debt", {"unit": b_unit, "cumulative": False, "values": {}})
    b["fields"]["interest_bearing_debt"]["values"]["FY2026Q3"] = {"value": 5391.29 * mult, "period_end": "2026-09-30"}

    mat_dir = tmp_path / "materials"
    tr_dir = mat_dir / "transcripts"
    tr_dir.mkdir(parents=True)
    (tr_dir / "2026Q3_transcript_L1.md").write_text(
        "\n".join([
            "# 2026Q3",
            "来源: 官方业绩会",
            "URL: https://example.com/ir",
            "拉取日: 2026-12-16",
            "层级: L1",
            "Q&A: WorkBuddy reasoning.",
        ]),
        encoding="utf-8",
    )

    dossier = {
        "schema_version": "1.0",
        "meta": {"company": "腾讯控股", "code": "00700.HK", "market": "hk", "currency": "CNY", "quote_currency": "HKD", "period": "FY2026Q3", "as_of": "2026-12-11", "materials_dir": str(mat_dir)},
        "issues": [],
        "transcript_meta": {"status": "ok", "file": "2026Q3_transcript_L1.md", "body_period": "FY2026Q3", "has_qa": True, "nav_noise_stripped": 0},
        "filing_supplemental": {
            "term_deposits_total_yi": 2940.10,
            "term_deposits_and_other_yi": 2940.10,
            "non_ifrs_op_sq_yi": 680.73,
            "non_ifrs_ex_ai_op_yi": 833.0,
            "prepayments_yi": 3233.70,
            "capex_accrual_sq_yi": 814.33,
            "capex_cash_sq_yi": 651.0,
            "fcf_sq_yi": -691.0,
            "fcf_ex_prepay_sq_yi": 169.0,
        },
        "prior_tracking_items": [
            {"id": "TX-001", "file": "DB.md", "line": 12, "text": "- TX-001: 跟踪 AI 基础设施折旧对毛利率影响"},
        ],
        "ground_truth_pool": {
            "operating_profit": [591.0, 680.73, 833.0, 2200.0, 2000.0],
            "fcf": [-691.0, 169.0],
        },
        "evidence_registry": [
            {"ref_num": 1, "level": "L1", "category": "expense_nature", "file": "q3.txt", "line_start": 1658, "line_end": 1685, "section": "3 按性質劃分的開支", "summary": "按性质开支", "excerpt": "僱員福利開支 32,585 技術基礎設施 19,991"},
            {"ref_num": 2, "level": "L1.5", "category": "transcript_qa", "file": "2026Q3_transcript_L1.md", "line_start": 288, "line_end": 320, "section": "Q&A", "summary": "管理层 Q&A", "excerpt": "WorkBuddy reasoning & AI infra spend"},
            {"ref_num": 3, "level": "L1.5", "category": "transcript_prior", "file": "2026Q2_transcript_ir.md", "line_start": 10, "line_end": 30, "section": "Prior Q2", "summary": "上季电话会", "excerpt": "Q2 capex lump sum"},
        ],
    }

    bs_5q = cr._build_bs_5q(b, "FY2026Q3", dossier=dossier)
    assert bs_5q[0]["period"] == "FY2026Q3"
    assert bs_5q[0]["term_deposits_yi"] == pytest.approx(2940.10, abs=0.05)
    # broad_net_cash = 2317.17 + 2940.10 - 5391.29 = -134.02 (matches filing -137.02 class, NOT -3074 narrow!)
    assert bs_5q[0]["broad_net_cash_yi"] == pytest.approx(-134.02, abs=0.5)

    bpath = tmp_path / "hk_td_bundle.json"
    bpath.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    dpath = tmp_path / "dossier.json"
    dpath.write_text(json.dumps(dossier, ensure_ascii=False), encoding="utf-8")
    out_dir = tmp_path / "compiled"
    c_res = cr.compile_ring(bundle_path=bpath, dossier_path=dpath, out_dir=out_dir, period="FY2026Q3")
    assert c_res["ok"] is True
    brief = Path(c_res["brief_path"]).read_text(encoding="utf-8")
    assert "TX-001" in brief
    assert "32,585" in brief and "169.0" in brief
    assert "失速" in brief and "造血" in brief and "吞噬" in brief

    # Hydrate with missing core_profit across all periods => falls back cleanly to 营业利润 instead of blank '—（—）'
    sum_path = out_dir / "precalc" / "teardown_summary.json"
    summary = json.loads(sum_path.read_text(encoding="utf-8"))
    for blk in (summary["sq"]["values"], summary["ttm"], *summary["annuals"]):
        blk["core_profit_yi"] = None
        blk["core_margin_pct"] = None
        blk["ocf_to_core"] = None
    sum_path.write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")

    j_path = tmp_path / "j_td.md"
    j_path.write_text(
        """<!-- BLOCK: meta -->
```json
{"accounting_standard": "IFRS", "report_period_label": "2026 年第三季度", "dynamic_lens": "AI 算力投入与利润分化", "verdict_summary": "公司主业盈利稳健。算力采购导致单季自由现金流转负。"}
```
<!-- BLOCK: core_overview -->
单季营业利润维持稳健，剔除算力采购预付款后自由现金流（FCF）转为 169.00 亿元 [1][2]。

<!-- BLOCK: issues_list -->
1. **议题一（AI 算力开支与盈利能力）**：技术基础设施成本增长，剔除预付后自由现金流（FCF）为 169.00 亿元 [1]。
2. **议题二（现金流与资产负债表）**：期末现金 2317.17 亿元与定期存款 2940.10 亿元覆盖短期需求 [2]。

<!-- BLOCK: open_question -->
下期年报核查算力预付款交付进度。

<!-- BLOCK: issues_detail -->
### 1.1 议题一：AI 算力开支与盈利能力

**异动起点**。技术基础设施与研发支出同比增加 [1]。

**核查路径与假设检验**。我们核查按性质划分开支与电话会口径。

- **假设 A（新 AI 投入阶段性影响营业利润）→ 已证实。** 附注确认雇员与基础设施成本变化，管理层说明推理算力投入节奏 [1][2]。

**分层判断与护城河含义**。
- **L1 财报实锤层**：按性质划分的开支表列明基础设施成本明细 [1]。
- **L2/L3 推论与披露缺口**：电话会说明新业务仍处投入期 [2]。
- **对护城河的实质影响**：主业竞争力保持稳固。

> **延伸关注点（暂未展开，可按需追问）**：
> 1. **算力折旧节奏**。关注下期年报明细。

<!-- BLOCK: baseline_and_valuation -->
- **常规业务支柱**。核心业务增长稳健，近 4 季滚动（TTM）趋势稳定 [1]。
- **费用控制与权益归属**。一般费用管理平稳，权益归属清晰。
- **资本开支与资产安全**。定期存款与现金储备充足，短期偿债压力可控。
- **当前估值参考**：市值与市盈率（PE）仅作客观对照，不构成买卖建议。

**已核实、影响不大的次要波动（确认全表已查明，不占用正文篇幅）**：
1. **利息收入微调**。对核心盈利影响有限。

<!-- BLOCK: falsify_rows -->
| 1. 盈利与投入匹配 | 连续两季营业利润率低于 22% | FY2026 年报 | 重估投入产出比 |
| 2. 广义现金流充裕 | 连续两季自由现金流低于 100 亿元 | FY2026 年报 | 复核现金调度节奏 |

<!-- BLOCK: silence_rows -->
| 未来算力指引 | 管理层未给出明年资本开支具体数字 | 下期年报核实 |

<!-- BLOCK: prior_tracking -->
1. **TX-001**。基础设施折旧增加已在三季报附注体现，下期继续跟踪。
""",
        encoding="utf-8",
    )
    out_md = tmp_path / "r_hk.md"
    hp = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dpath), "--judgment", str(j_path), "--out", str(out_md), "--precalc-dir", str(out_dir / "precalc"), "--mode", "local", "--run-lint", "--json"],
        capture_output=True,
        text=True,
    )
    assert hp.returncode == 0, hp.stdout + "\n" + hp.stderr
    h_res = json.loads(hp.stdout)
    assert "ste_diagnostics" in h_res and "jargon" in h_res["ste_diagnostics"]
    rep_md = out_md.read_text(encoding="utf-8")
    assert "营业利润（核心利润缺项回退）" in rep_md
    assert "定期存款及其他" in rep_md and "广义净现金" in rep_md
    assert "核心利润（利润率） | —（—）" not in rep_md


def test_teardown_select_evidence_round_robin_preserves_prior_transcript_disclosure_and_ma() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("test_et_compile_ring_mod", SCRIPTS_DIR / "compile_ring.py")
    assert spec is not None and spec.loader is not None
    cr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cr)

    body = "C" * 1150
    registry = [
        {"ref_num": 1, "category": "transcript_remarks", "section": "Remarks", "excerpt": f"remarks {body}"},
        {"ref_num": 2, "category": "transcript_qa", "section": "QA", "excerpt": f"qa {body}"},
        {"ref_num": 3, "category": "expense_nature", "section": "Exp1", "excerpt": f"Note3 32,585 19,991 {body[:900]}"},
        {"ref_num": 4, "category": "expense_nature", "section": "Exp2", "excerpt": f"exp2 {body[:900]}"},
        {"ref_num": 5, "category": "expense_nature", "section": "Exp3", "excerpt": f"exp3 {body[:900]}"},
        {"ref_num": 6, "category": "expense_nature", "section": "Exp4", "excerpt": f"exp4 {body[:900]}"},
        {"ref_num": 7, "category": "mda_profitability", "section": "MDA1", "excerpt": f"mda1 {body[:800]}"},
        {"ref_num": 8, "category": "mda_profitability", "section": "MDA2", "excerpt": f"mda2 {body[:800]}"},
        {"ref_num": 9, "category": "mda_profitability", "section": "MDA3", "excerpt": f"mda3 {body[:800]}"},
        {"ref_num": 10, "category": "mda_profitability", "section": "MDA4", "excerpt": f"mda4 {body[:800]}"},
        {"ref_num": 11, "category": "transcript_prior", "section": "Prior", "excerpt": f"2026Q2_transcript {body[:900]}"},
        {"ref_num": 12, "category": "companion_disclosure", "section": "2026H1", "excerpt": f"2026H1.json {body[:900]}"},
        {"ref_num": 13, "category": "ma_divestiture", "section": "Note16", "excerpt": f"16 業務合併 140 {body[:400]}"},
    ]
    selected = cr._select_teardown_evidence(registry, budget_chars=14500)
    sel_refs = {e["ref_num"] for e in selected}
    assert {1, 2, 3, 7, 11, 12, 13} <= sel_refs


def test_teardown_mobile_readability_splits_hypotheses_and_keeps_lint_green(tmp_path: Path) -> None:
    dossier_core_dir = SKILL_DIR.parent / "invest-shared" / "scripts"
    if str(dossier_core_dir) not in sys.path:
        sys.path.insert(0, str(dossier_core_dir))
    import dossier_core
    import importlib.util

    raw = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    bpath = tmp_path / "b_td_mob.json"
    bpath.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    mat = tmp_path / "mat"
    mat.mkdir()
    dossier = dossier_core.build_shared_dossier(bpath, materials_dir=mat, period=raw["meta"]["data_through"])
    dpath = tmp_path / "dossier.json"
    dpath.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")

    spec = importlib.util.spec_from_file_location("test_et_cr_mob", SCRIPTS_DIR / "compile_ring.py")
    assert spec is not None and spec.loader is not None
    cr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cr)
    out_dir = tmp_path / "compiled"
    c_res = cr.compile_ring(bundle_path=bpath, dossier_path=dpath, out_dir=out_dir, period=raw["meta"]["data_through"])
    assert c_res["ok"] is True
    brief_txt = Path(c_res["brief_path"]).read_text(encoding="utf-8")
    assert "移动端友好排版" in brief_txt

    j_path = tmp_path / "j_td_mob.md"
    j_path.write_text(
        """<!-- BLOCK: meta -->
```json
{"accounting_standard": "中国企业会计准则", "report_period_label": "2026 年第二季度", "dynamic_lens": "收入增速与盈利质量", "verdict_summary": "公司主业经营平稳，费用投入保持稳定节奏。"}
```
<!-- BLOCK: core_overview -->
单季核心业务收入延续增长，近 4 季滚动（TTM）趋势稳定 [1]。现金回款正常，资本开支维持审慎 [1]。
<!-- BLOCK: issues_list -->
1. **议题一（成本与投入节奏）**：当期研发费用同比增加 12%，同时基础设施开支保持高位运行，主业盈利保持稳定 [1]。
2. **议题二（现金回款与周转）**：当季经营现金流实现净流入，应收账款周转天数稳定在 30 天以内 [1]。
<!-- BLOCK: open_question -->
季报未拆细部分分部成本，下期年报核实明细。
<!-- BLOCK: issues_detail -->
### 1.1 议题一：成本结构与费用节奏
**异动起点**。单季营业成本同比增加，同时研发与常规运营开支同步变动 [1]。
**核查路径与假设检验**。
- **假设 A（费用结构投入扩张）→ 已证实。** 按性质划分的开支中，技术基础设施运营成本同比扩大，研发团队人员薪酬维持稳定增长 [1]。与此同时，常规销售及管理费用增速维持低位，主业运营效率未出现明显偏离 [1]。此外，同业公司同期也增加算力与基础设施预算，整体行业正处于阶段性投入窗口 [W1]。以上三方面共同推动费用占比调整，未动摇公司原有产品定价与盈利根基 [1]。
- **假设 B（回款恶化）→ 已排除。** 期末应收账款周转健康，现金流指标正常 [1]。
**分层判断与护城河含义**。
- **L1 财报实锤层**：主表与附注确认核心营收及利润变动明细 [1]。
- **L2/L3 推论与披露缺口**：同业趋势佐证行业共性投入周期 [W1]。
- **对护城河的实质影响**：核心商业模式维持稳定，短期费用投入属于可控扩张。
> **延伸关注点（暂未展开，可按需追问）**：
> 1. **折旧转化进度**。下期年报核对固定资产与在建工程明细。
<!-- BLOCK: baseline_and_valuation -->
- **常规业务支柱**。主力分部收入稳定增长，高毛利产品占比提升带动结构向好 [1]。常规衍生服务收入平稳，客户端续约意愿保持稳定，长期需求底座稳固 [1]。此外海外合作渠道稳步推进，区域交付效率延续平稳表现，季度回款节奏正常 [1]。对比同业近期经营数据，公司主营业务韧性处于稳健区间，未出现客户流失信号 [W1]。整体来看基本盘收入结构多元，单项短期波动不影响全年盈利水平 [1]。
- **费用控制与权益归属**。整体费用率符合预期，归母净利润归属结构清晰 [1]。
- **资本开支与资产安全**。货币资金充足，偿债比率处于安全范围 [1]。
- **当前估值参考**：市值与市盈率（PE）仅供客观对照，不构成买卖建议。
**已核实、影响不大的次要波动（确认全表已查明，不占用正文篇幅）**：
1. **利息收入微调**。受市场利率下行影响小幅回落，对利润影响极小。
<!-- BLOCK: falsify_rows -->
| 1. 费用投入可控 | 连续两季营业利润率低于 15% | FY2026 年报 | 重估投入效率 |
| 2. 现金回款稳定 | 连续两季经营现金流低于 0 亿元 | FY2026 年报 | 复核现金调度 |
<!-- BLOCK: silence_rows -->
| 口径切换 | 本期无 | 下期年报核实 |
<!-- BLOCK: prior_tracking -->
1. **本期跟踪项**：本期无预置上期跟踪台账，新建下期跟踪项如下，持续关注费用投入效率。
<!-- BLOCK: web_evidence -->
| W1 | 同业对照 | 2026 年 11 月 19 日同业公司披露同期加大基础设施与研发投入 | https://example.com/peer-q2.pdf | L1-竞品 |
""",
        encoding="utf-8",
    )
    out_md = tmp_path / "r_td_mob.md"
    hp = subprocess.run(
        [sys.executable, "-B", str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dpath), "--judgment", str(j_path), "--out", str(out_md), "--precalc-dir", str(out_dir / "precalc"), "--mode", "local", "--run-lint", "--json"],
        capture_output=True,
        text=True,
    )
    assert hp.returncode == 0, hp.stdout + "\n" + hp.stderr
    h_res = json.loads(hp.stdout)
    assert h_res["ok"] is True, h_res
    assert h_res["failed_codes"] == [], h_res["failed_codes"]
    assert h_res["readability"]["bullets_split"] >= 2
    rep = out_md.read_text(encoding="utf-8")
    assert "### 1.1 议题一：成本结构与费用节奏\n\n**异动起点**" in rep
    assert "**核查路径与假设检验**。\n\n- **假设 A" in rep
    assert "**上期跟踪项复核（对照前期跟踪记录）**：\n\n1. **本期跟踪项**" in rep
    assert "与此同时，常规销售及管理费用增速维持低位" in rep
    assert "对比同业近期经营数据，公司主营业务韧性处于稳健区间" in rep



