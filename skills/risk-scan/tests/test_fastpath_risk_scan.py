"""Red-first tests for risk-scan compiled fast-path compile_ring and hydrate_ring."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = SKILL_DIR / "scripts"
SAMPLE_BUNDLE = SKILL_DIR / "examples" / "sample-bundle.json"


def test_risk_scan_fastpath_scripts_help_and_fail_fast(tmp_path: Path) -> None:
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


def test_risk_scan_compile_hydrate_and_dual_lint_pass(tmp_path: Path) -> None:
    dossier_core_dir = SKILL_DIR.parent / "invest-shared" / "scripts"
    if str(dossier_core_dir) not in sys.path:
        sys.path.insert(0, str(dossier_core_dir))
    import dossier_core

    out_dir = tmp_path / "compiled"
    out_dir.mkdir()
    mat_dir = tmp_path / "materials"
    mat_dir.mkdir()
    (mat_dir / "sample_2025_an.txt").write_text(
        "\n".join([
            "审计报告：标准无保留意见（连续 8 年同一所）",
            "资产负债表与利润表附注：主营业务毛利率与应收账款账龄正常",
            "公司治理与控股股东：股权质押比例 0%，独立董事未发表异议",
        ]),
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
    assert (out_dir / "brief_risk-scan.md").is_file()
    assert (out_dir / "precalc" / "risk_bundle.json").is_file()
    assert (out_dir / "precalc" / "risk_summary_for_3r.json").is_file()

    judgment = tmp_path / "judgment_risk.md"
    judgment.write_text(
        """<!-- BLOCK: meta -->
```json
{
  "risk_tier": "🟢 低风险",
  "headline": "十年营收复合增速 9.2%，净现比长期大于 1.0，六项硬伤均通过，财务质量稳健。"
}
```

<!-- BLOCK: conclusion_bullets -->
- ✅ **硬伤红灯与公告全量扫描**：六项硬伤全数通过，报告期全部公告标题已扫描，无留置或监管立案。（审计与公告）
- ✅ **核心财务印证**：十年营收复合增速 9.2%，收现比大于 1.0，核心利润占比高于 90%，利息保障充裕。（盈利与现金）
- ❓ **主要关注点 / 排险跟踪**：需持续关注后续季度资本开支转固进度与应收账款账期变化。（资产与开支）

<!-- BLOCK: unexcluded_doubt -->
本期核心科目与报告期公告全量备齐，无因缺数降级项；唯需跟踪来年年报附注中的客户集中度明细。

<!-- BLOCK: l0_section -->
**节首总判**：六项硬伤红灯全绿，治理结构与监管记录稳定。

- ✅ **审计意见为标准无保留。** 审计师出具标准无保留意见，连续聘用同一所无异常换所。（审计报告）
- ✅ **审计机构连续稳定。** 近三年无变更会计师事务所记录，审计费用合理。（审计与内控）
- ✅ **大股东股权质押安全。** 控股股东质押比例 0%，远低于 50% 红线。（股权质押）
- ✅ **独立董事无公开质疑或反对票。** 董事会及年报审议全票通过，无弃权或反对。（公司治理）
- ✅ **核心财务与董秘岗位稳定（已全量扫描报告期公告标题）。** 报告期全量公告无留置、免职或异常离职。（高管与公告）
- ✅ **无监管立案、处罚或市场禁入记录。** 报告期无证监会立案或交易所重大处罚问询。（监管核查）

**节尾结论**：硬伤项全面清零，无一票否决信号。

<!-- BLOCK: signals_lead -->
十年营收与利润保持正增长，毛利率与核心利润结构稳健。

<!-- BLOCK: signals_bullets -->
- ✅ **利润质量与四分法正常。** 核心利润占税前利润超 90%，扣非净利占比高，毛利率波动平稳。（利润结构）
- ✅ **货币资金与存贷结构健康。** 广义现金充裕且有息负债率低，货币资金收益率符合市场利率。（存贷结构）
- ✅ **应收、存货与资产结构无虚胖。** 应收与存货增速匹配营收，存货周转平稳，商誉占比低。（资产结构）
- ✅ **收现回款与分红覆盖扎实。** 收现比大于 1.0，净现比稳健，自由现金流完全覆盖现金分红。（回款分红）
- ✅ **未触发高危组合预警。** 盈利、现金流与资产负债端交叉核验无异常组合信号。（交叉体检）

<!-- BLOCK: signals_tail -->
十年成长与现金回报匹配，未见利润粉饰或资产虚胖特征。

<!-- BLOCK: penetration_lead -->
主业造血、上下游占款能力、现金流肖像与偿债指标均处于稳健区间。

<!-- BLOCK: penetration_bullets -->
- ✅ **主业利润变现比达标。** 核心利润获现率连续多年大于 1.0，未含类金融科目扰动。（利润变现）
- ✅ **上下游资金占用能力清晰。** 经营性占款保持正向优势，对上下游具备稳定议价力。（营运资金）
- ✅ **现金流肖像稳健。** 经营现金流为正且覆盖投资与分红流出，未依赖外部举债。（现金流肖像）
- ✅ **归属结构匹配，无体外藏亏迹象。** 少数股东损益占比与权益占比一致，无大额缺口。（权益归属）
- ✅ **母子公司资金往来清晰。** 母公司其他应收占比较低，分红回流通道顺畅。（母子公司）
- ✅ **排险偿债安全垫充裕。** 现金比率与速动比率健康，资产负债率低，无短期偿债缺口。（偿债防线）

<!-- BLOCK: penetration_tail -->
穿透各项资产与负债结构，短期流动性与长期偿债能力均安全可控。

<!-- BLOCK: premises_lead -->
结合利润质量、增长持续性与资本投入强度，三大前提均获支持。

<!-- BLOCK: premises_bullets -->
- ✅ **利润为真：符合。** 经营现金流与销售收现比连续多年高于 1.0，应收与存货无异常膨胀。
- ✅ **利润可持续：符合。** 十年营收平稳向上，毛利率稳定，主业利润率结构扎实。
- ✅ **无需大量再投入：符合。** 资本开支占净利与经营现金流比重温和，自由现金流充沛。

<!-- BLOCK: falsify_rows -->
| 核心利润获现率 | 连续 2 年低于 0.70 且净现比低于 0.75 | 2026 年报及 2027 年报 | 降级为高风险并重审 |
| 货币资金与有息负债 | 现金比率跌破 0.50 且有息负债率超 45% | 2026Q4–2027 年报 | 触发偿债预警并复核 |

<!-- BLOCK: evidence_rows -->
| 审计意见与内控 | ✅ 通过 | 标准无保留意见 | 2025 年报审计报告节 L1 |
| 资产与应收附注 | ✅ 通过 | 应收增速与毛利率平稳 | 2025 年报资产负债表与附注 L2 |
""",
        encoding="utf-8",
    )

    for mode in ("local", "cloud"):
        out_md = tmp_path / f"report_risk_{mode}.md"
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
        assert res["warn_codes"] == []
        assert res["check_report_ok"] is True
