"""Red-first tests for earnings-teardown compiled fast-path compile_ring and hydrate_ring."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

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
