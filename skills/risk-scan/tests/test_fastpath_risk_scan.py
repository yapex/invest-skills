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


def test_risk_scan_no_calc_truncation_zero_safety_announcements_and_hydrator_gaps(tmp_path: Path) -> None:
    import importlib.util

    def _load_mod(name: str, path: Path):
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    cr = _load_mod("rs_compile_test", SCRIPTS_DIR / "compile_ring.py")
    shared_dir = SKILL_DIR.parent / "invest-shared" / "scripts"
    if str(shared_dir) not in sys.path:
        sys.path.insert(0, str(shared_dir))
    import bundle_io

    # 1) Long >4,500 chars calc_txt preserves [7/8] red flags, [8/8] Layer 1, warnings, zero_defaults, gaps
    long_l2_rows = "\n".join(
        f"  FY{y} · 核心利润 10.0 · 获现率 1.05（合格） · 资金优势 +2.0 · 肖像 ++- 老母鸡 · 归属 缺口 0.1pp"
        + ("  ［注: 长期正常注释占位补充字符用于超过五千五百字测试阈值校验］" * 12)
        for y in range(2016, 2026)
    )
    long_solv_rows = "\n".join(
        f"  FY{y} · 现金比 1.20（合格） · 负债率 30.0%（合格） · 利息保障 10.0（合格） · OCF/有息 0.40（合格） · FCF 8.0（合格）"
        for y in range(2016, 2026)
    )
    calc_txt_long = "\n".join([
        "== risk-scan run_bundle · 示例公司 000001 · data_through FY2025 · 金额单位 亿 · 营收字段 operating_revenue",
        "[1/8] CAGR（FY 营收）: -3.20%（FY2016→FY2025，9 年）",
        "[2/8] 资产周转率（营收÷总资产，FY）: FY2016 0.80 · FY2025 0.65",
        "[3/8] 应收周转率（营收÷应收账款，FY）: FY2016 6.00 · FY2025 4.20",
        "[4/8] 收现比（基准 1.13）直接法 cash_from_sales÷营收: FY2016 1.12 · FY2025 0.88",
        "[5/8] Layer 2（逐年 + 最新期）:",
        long_l2_rows,
        "  FY2022 · 核心利润 5.0 · 获现率 0.40（不合格）",
        "[6/8] 波动率（变异系数）: ROE 0.15 · 收盘价 0.22",
        "[7/8] 排险·偿债能力:",
        long_solv_rows,
        "  排险红灯: FY2025 利息保障倍数低于 1.0",
        "[8/8] Layer 1 自动体检（最新期 FY2025）:",
        "  存贷与现金: 现金收益率 0.12% → 不合格",
        "  利润结构: 四分法=洗出来的（不合格）",
        "异常告警:",
        "  ⚠ layer2 FY2025: 存在负成本/费用项 [sell_expense=-1.20亿]",
        "按 0 计的字段清单（缺值不得按 0 计）:",
        "  other_income: FY2025",
        "缺口: solvency FY2025: 缺 interest_expense",
    ])
    assert len(calc_txt_long) > 5500
    compacted = cr._summarize_run_bundle(calc_txt_long, max_chars=4500)
    assert "[7/8] 排险·偿债能力:" in compacted
    assert "排险红灯: FY2025 利息保障倍数低于 1.0" in compacted
    assert "[8/8] Layer 1 自动体检" in compacted
    assert "异常告警:" in compacted
    assert "按 0 计的字段清单" in compacted
    assert "缺口: solvency FY2025: 缺 interest_expense" in compacted
    assert "不合格" in compacted

    # 2) Build brief checks: zero_safety, 0-announcement warning, L0 retention, audit/commitments excerpt, strategic-decline adapter
    bundle = bundle_io.load_bundle(SAMPLE_BUNDLE)
    # Create declining FY2025 vs FY2024 to trigger strategic-decline.md, with 0.0 margin value test
    overview_rows = [
        {"period": "FY2025", "label": "2025", "revenue_yi": 0.0, "parent_np_yi": 0.0, "deduct_np_yi": 0.0, "gross_margin_pct": 0.0, "ocf_yi": 0.0, "ocf_to_np": 0.0, "roe_pct": 0.0},
        {"period": "FY2024", "label": "2024", "revenue_yi": 100.0, "parent_np_yi": 20.0, "deduct_np_yi": 19.0, "gross_margin_pct": 40.0, "ocf_yi": 22.0, "ocf_to_np": 1.1, "roe_pct": 18.0},
    ]
    calc_json = {
        "company": "样本公司",
        "code": "sz000000",
        "data_through": "FY2025",
        "revenue_field": "operating_revenue",
        "amount_unit": "亿",
        "cagr": {"value": -0.05},
        "gaps": ["layer2 FY2025: 缺 rd_expense", "solvency FY2025: 缺 interest_expense"],
        "zero_defaults": {"other_income": ["FY2025"]},
        "warnings": ["layer2 FY2025: 存在负费用项 sell_expense=-1.20亿；触发 C1 检查"],
        "solvency": {"red_flags": ["红灯1", "红灯2", "红灯3", "红灯4"]},
        "layer1_signals": {"profit_structure": {"verdict": "不合格"}},
    }
    adapters = cr._detect_adapters(bundle, calc_json, overview_rows)
    assert "adapters/strategic-decline.md" in adapters

    dossier_empty_ann = {
        "meta": {"company": "样本公司", "code": "sz000000", "market": "cn", "currency": "CNY", "period": "FY2025"},
        "issues": ["缺报告期公告全表"],
        "announcements": [],
        "note_index": [{"file": "2025_an.txt", "line": 42, "heading": "第十节 审计报告与或有担保"}],
        "evidence_registry": [
            {"ref_num": 1, "level": "L1", "category": "income_opex", "file": "2025_an.txt", "line_start": 10, "line_end": 20, "section": "收入", "summary": "收入", "excerpt": "营业收入明细"},
            {"ref_num": 15, "level": "L1", "category": "audit_governance", "file": "2025_an.txt", "line_start": 100, "line_end": 120, "section": "审计报告", "summary": "标准无保留意见", "excerpt": "L100: 会计师事务所出具标准无保留审计意见，控股股东质押比例 0%。"},
        ],
    }
    brief_zero = cr._build_brief_risk(bundle, calc_json, calc_txt_long, dossier_empty_ann, overview_rows, "", adapters=adapters)
    assert "| 2025 | 0.0 | 0.0 | 0.0 | 0.0% | 0.0 | 0.0 | 0.0% |" in brief_zero
    assert "未提供报告期公告全表（0 条）" in brief_zero
    assert "standard" in brief_zero or "标准无保留审计意见" in brief_zero
    assert "第十节 审计报告与或有担保" in brief_zero
    assert "adapters/strategic-decline.md" in brief_zero

    # Full 50-announcement brief keeps L0 flags & count summary
    dossier_50_ann = dict(dossier_empty_ann)
    dossier_50_ann["announcements"] = [
        {"date": "2025-11-01", "title": "财务总监留置立案公告", "l0_flagged": True},
        {"date": "2025-10-01", "title": "大股东质押 60% 公告", "l0_flagged": True},
    ] + [{"date": f"2025-0{(i % 9) + 1}-10", "title": f"常规董事会决议 {i}", "l0_flagged": False} for i in range(48)]
    brief_50 = cr._build_brief_risk(bundle, calc_json, calc_txt_long, dossier_50_ann, overview_rows, "", adapters=adapters)
    assert "共归集 **50** 条" in brief_50
    assert "财务总监留置立案公告" in brief_50
    assert "大股东质押 60% 公告" in brief_50
    assert "均已扫描且未命中 L0 关键词" in brief_50

    # 3) Hydrator preserves calc gaps, zero_defaults, warnings in ## 数据口径 while keeping lint 0 FAIL / 0 WARN
    out_dir = tmp_path / "compiled_hyd"
    precalc = out_dir / "precalc"
    precalc.mkdir(parents=True)
    dossier_path = out_dir / "dossier.json"
    dossier_path.write_text(json.dumps(dossier_50_ann, ensure_ascii=False), encoding="utf-8")
    (precalc / "risk_bundle.json").write_text(json.dumps(calc_json, ensure_ascii=False), encoding="utf-8")
    (precalc / "risk_summary_for_3r.json").write_text(
        json.dumps({
            "company": "样本公司", "code": "sz000000", "market": "cn", "currency": "CNY",
            "amount_unit": "亿", "data_through": "FY2025", "overview_rows": overview_rows,
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    judgment = tmp_path / "j_hyd.md"
    judgment.write_text(
        """<!-- BLOCK: meta -->
```json
{"risk_tier": "🟡 中风险", "headline": "营收同比下滑 5.0%，缺口及按 0 计字段已完整披露，财务结构整体可控。"}
```
<!-- BLOCK: conclusion_bullets -->
- ✅ **硬伤红灯与公告全量扫描**：报告期全部 50 条公告已扫描，发现两项治理与质押关注信号。（审计与公告）
- ❌ **核心财务印证**：营收较上年下降 5.0%，部分科目存在按 0 计降级与负费用告警。（盈利与现金）
- ❓ **主要关注点 / 排险跟踪**：需核实负费用口径并跟踪明年利息保障变化。（负债与费用）
<!-- BLOCK: unexcluded_doubt -->
本期存在研发费用与利息费用缺失及负费用告警，已在口径节全量列示。
<!-- BLOCK: l0_section -->
**节首总判**：已扫描全量公告，存在高管与质押关注项。

- ✅ **审计意见为标准无保留。** 审计报告意见为标准无保留 [15]。（审计报告）
- ✅ **审计机构连续稳定。** 近三年未更换审计机构。（审计内控）
- ❓ **大股东股权质押存在高比例信号。** 控股股东质押比例高于红线，需持续跟踪。（股权质押）
- ✅ **独立董事无公开质疑或反对票。** 董事会审议全票通过。（公司治理）
- ❌ **高管岗位出现留置关注信号（已全量扫描报告期公告标题）。** 公告提示高管留置事项。（高管与公告）
- ✅ **无监管立案或市场禁入记录。** 监管核查无其他处罚记录。（监管核查）

**节尾结论**：需结合治理信号复核风险等级。
<!-- BLOCK: signals_lead -->
主业毛利率与利润结构承压。
<!-- BLOCK: signals_bullets -->
- ❌ **利润质量与四分法待复核。** 核心利润表现偏弱。（利润质量）
- ✅ **货币资金与存贷结构健康。** 未出现存贷双高。（存贷结构）
- ✅ **应收、存货与资产结构可控。** 周转平稳。（资产结构）
- ✅ **收现回款与分红覆盖尚可。** 现金流为正。（回款分红）
- ✅ **未触发高危组合预警。** 交叉信号基本正常。（组合体检）
<!-- BLOCK: signals_tail -->
需重点关注主业亏损与负费用归因。
<!-- BLOCK: penetration_lead -->
现金流与偿债能力维持基本防线。
<!-- BLOCK: penetration_bullets -->
- ✅ **主业利润变现比达标。** 现金流覆盖主业盈利。（利润变现）
- ✅ **上下游资金占用能力清晰。** 占款结构平稳。（资金占用）
- ✅ **现金流肖像稳健。** 经营现金流为正。（现金流肖像）
- ✅ **归属结构匹配。** 少数股东损益占比稳定。（权益归属）
- ✅ **母子公司资金往来清晰。** 无异常往来。（母子公司）
- ❓ **排险偿债红灯待核实。** 需跟踪后续利息保障倍数变化。（偿债防线）
<!-- BLOCK: penetration_tail -->
流动性整体可控但需跟踪利息保障。
<!-- BLOCK: premises_lead -->
结合缺口披露，三大前提谨慎评估。
<!-- BLOCK: premises_bullets -->
- ✅ **利润为真：基本符合。** 现金流核验无重大虚增。（真实性）
- ❌ **利润可持续：偏弱。** 营收与盈利较前期回落。（持续性）
- ✅ **无需大量再投入：符合。** 资本开支维持低位。（再投入）
<!-- BLOCK: falsify_rows -->
| 核心利润获现率 | 连续 2 年低于 0.70 | 2026 年报 | 降级复核 |
| 利息保障倍数 | 连续 2 年低于 1.50 | 2026 年报 | 触发排险红灯 |
<!-- BLOCK: evidence_rows -->
| 审计意见与质押 | ❌ 关注 | 标准无保留+高质押 | 2025 年报审计报告节 L100 |
| 财务附注与口径 | ✅ 通过 | 核心科目核对 | 2025 年报附注 L10 |
""",
        encoding="utf-8",
    )
    out_md = tmp_path / "r_hyd.md"
    hp = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dossier_path), "--judgment", str(judgment), "--out", str(out_md), "--precalc-dir", str(precalc), "--run-lint", "--json"],
        capture_output=True,
        text=True,
    )
    assert hp.returncode == 0, hp.stdout + "\n" + hp.stderr
    h_res = json.loads(hp.stdout)
    assert h_res["ok"] is True
    assert h_res["failed_codes"] == []
    assert h_res["warn_codes"] == []
    rep_txt = out_md.read_text(encoding="utf-8")
    assert "计算器缺口与按 0 计降级" in rep_txt
    assert "计算器异常告警" in rep_txt
    assert "other_income" in rep_txt


def test_risk_scan_l1_supplemental_penetration_and_expanded_evidence(tmp_path: Path) -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("rs_compile_supp", SCRIPTS_DIR / "compile_ring.py")
    cr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cr)

    shared_dir = SKILL_DIR.parent / "invest-shared" / "scripts"
    if str(shared_dir) not in sys.path:
        sys.path.insert(0, str(shared_dir))
    import bundle_io

    bundle = bundle_io.load_bundle(SAMPLE_BUNDLE)
    bundle["meta"]["market"] = "hk"
    bundle["meta"]["currency"] = "CNY"
    bundle["meta"]["data_through"] = "FY2026Q3"
    bundle["fields"].pop("interest_expense", None)
    bundle["fields"].pop("goodwill", None)
    bundle["fields"]["cash_and_equivalents"]["values"]["FY2026Q3"] = {"value": 2317.17 * 1e6 * 100 / 1e6, "period_end": "2026-09-30"}
    bundle["fields"]["cash_and_equivalents"]["unit"] = "CNY"
    bundle["fields"]["cash_and_equivalents"]["values"]["FY2026Q3"] = {"value": 2317.17e8, "period_end": "2026-09-30"}
    # Keep consistent unit scale of cash/debt/op in SAMPLE_BUNDLE (check actual unit)
    b_unit = bundle["fields"]["operating_profit"].get("unit", "CNY_mn")
    mult = 100.0 if b_unit.endswith("_mn") else 1e8
    bundle["fields"]["cash_and_equivalents"]["unit"] = b_unit
    bundle["fields"]["cash_and_equivalents"]["values"]["FY2026Q3"] = {"value": 2317.17 * mult, "period_end": "2026-09-30"}
    bundle["fields"].setdefault("short_term_debt", {"unit": b_unit, "cumulative": False, "values": {}})
    bundle["fields"]["short_term_debt"]["unit"] = b_unit
    bundle["fields"]["short_term_debt"]["values"]["FY2026Q3"] = {"value": 600.0 * mult, "period_end": "2026-09-30"}
    bundle["fields"]["interest_bearing_debt"]["values"]["FY2026Q3"] = {"value": 5391.29 * mult, "period_end": "2026-09-30"}
    bundle["fields"]["operating_profit"]["values"]["FY2026Q3"] = {"value": 1700.0 * mult, "period_end": "2026-09-30"}

    bpath = tmp_path / "hk_risk_bundle.json"
    bpath.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")

    dossier = {
        "meta": {"company": "腾讯控股", "code": "00700.HK", "market": "hk", "currency": "CNY", "period": "FY2026Q3"},
        "issues": [],
        "announcements": [{"date": "2026-11-10", "title": "二零二六年第三季度業績", "l0_flagged": False}],
        "note_index": [],
        "filing_supplemental": {
            "term_deposits_current_yi": 2159.44,
            "term_deposits_noncurrent_yi": 412.15,
            "term_deposits_and_other_yi": 2940.10,
            "term_deposits_total_yi": 2940.10,
            "goodwill_yi": 1537.89,
            "goodwill_addition_yi": 92.0,
            "prepayments_yi": 3233.70,
            "interest_expense_yi": 100.18,
            "capex_accrual_sq_yi": 814.33,
            "capex_accrual_ytd_yi": 1661.53,
            "capex_cash_sq_yi": 651.0,
            "fcf_sq_yi": -691.0,
            "fcf_ex_prepay_sq_yi": 169.0,
            "audit_opinion_excerpt": {
                "file": "00700_comp_2025_an.txt",
                "line_start": 120,
                "line_end": 145,
                "text": "L120: 獨立核數師報告\nL125: 羅兵咸永道會計師事務所\nL130: 我們認為財務報表真實而中肯。",
            },
        },
        "evidence_registry": [
            {"ref_num": 1, "level": "L1", "category": "income_opex", "file": "q3.txt", "line_start": 1, "line_end": 10, "section": "損益", "summary": "損益", "excerpt": "收入 207,336"},
            {"ref_num": 2, "level": "L1", "category": "balance_notes", "file": "q3.txt", "line_start": 20, "line_end": 35, "section": "定期存款", "summary": "定期存款", "excerpt": "定期存款 215,944 預付款項 160,469"},
            {"ref_num": 3, "level": "L1.5", "category": "companion_db", "file": "DB.md", "line_start": 1, "line_end": 20, "section": "DB", "summary": "DB", "excerpt": "歷史分部追蹤"},
            {"ref_num": 4, "level": "L1.5", "category": "companion_disclosure", "file": "2026H1.json", "line_start": 1, "line_end": 10, "section": "披露", "summary": "披露", "excerpt": "補充口徑"},
            {"ref_num": 5, "level": "L1", "category": "expense_nature", "file": "q3.txt", "line_start": 50, "line_end": 65, "section": "按性質", "summary": "按性質", "excerpt": "僱員福利開支 32,585"},
        ],
    }
    dpath = tmp_path / "dossier.json"
    dpath.write_text(json.dumps(dossier, ensure_ascii=False), encoding="utf-8")
    out_dir = tmp_path / "compiled"

    res = cr.compile_ring(bundle_path=bpath, dossier_path=dpath, out_dir=out_dir, period="FY2026Q3")
    assert res["ok"] is True
    brief = Path(res["brief_path"]).read_text(encoding="utf-8")
    assert "L1 财报附注补充穿透" in brief
    assert "2159.44" in brief
    assert "7.46x" in brief or "7.5x" in brief  # (2317.17 + 2159.44) / 600 = 7.46
    assert "16.97x" in brief or "17.0x" in brief  # 1700.0 / 100.18 = 16.97
    assert "1537.89" in brief and "92.0" in brief
    assert "3233.7" in brief
    assert "真實而中肯" in brief
    assert "need_evidence" in brief and "严禁" in brief
    selected = cr._select_risk_evidence(dossier["evidence_registry"], budget_chars=8500)
    sel_cats = {e["category"] for e in selected}
    assert {"balance_notes", "companion_db", "companion_disclosure", "expense_nature"} <= sel_cats


def test_risk_scan_select_evidence_prioritizes_audit_opinion_without_starving_notes() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("test_rs_compile_ring_mod", SCRIPTS_DIR / "compile_ring.py")
    assert spec is not None and spec.loader is not None
    cr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cr)

    body = "B" * 950
    registry = [
        {"ref_num": 1, "category": "audit_governance", "section": "Definitions", "excerpt": f"核數師釋義 {body}"},
        {"ref_num": 2, "category": "audit_governance", "section": "Directors", "excerpt": f"董事簡歷 {body}"},
        {"ref_num": 3, "category": "audit_governance", "section": "CG", "excerpt": f"企業管治 {body}"},
        {"ref_num": 4, "category": "balance_notes", "section": "Notes", "excerpt": f"定期存款 215,944 {body}"},
        {"ref_num": 5, "category": "commitments", "section": "Commit", "excerpt": f"資本承諾 {body}"},
        {"ref_num": 6, "category": "ma_divestiture", "section": "MA", "excerpt": f"業務合併 {body}"},
        {"ref_num": 7, "category": "companion_disclosure", "section": "Disclosure", "excerpt": f"2026H1.json {body}"},
        {"ref_num": 8, "category": "cashflow_capital", "section": "CF", "excerpt": f"資本開支 {body}"},
        {"ref_num": 9, "category": "audit_governance", "section": "Audit Opinion", "excerpt": f"獨立核數師報告 真實而中肯 {body[:400]}"},
    ]
    selected = cr._select_risk_evidence(registry, budget_chars=10000)
    assert selected[0]["ref_num"] == 9
    sel_refs = {e["ref_num"] for e in selected}
    assert {9, 4, 5, 6, 7, 8} <= sel_refs


def test_risk_scan_cash_gt_interest_gate_and_goodwill_period(tmp_path: Path) -> None:
    import importlib.util
    import pytest

    cr_spec = importlib.util.spec_from_file_location("test_rs_cr_fix", SCRIPTS_DIR / "compile_ring.py")
    assert cr_spec is not None and cr_spec.loader is not None
    cr = importlib.util.module_from_spec(cr_spec)
    cr_spec.loader.exec_module(cr)

    hr_spec = importlib.util.spec_from_file_location("test_rs_hr_fix", SCRIPTS_DIR / "hydrate_ring.py")
    assert hr_spec is not None and hr_spec.loader is not None
    hr = importlib.util.module_from_spec(hr_spec)
    hr_spec.loader.exec_module(hr)

    raw = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    bundle = dict(raw)
    bundle["meta"] = dict(raw["meta"], market="hk", currency="CNY", data_through="FY2026Q3")
    bundle["fields"] = json.loads(json.dumps(raw["fields"]))
    c_unit = bundle["fields"]["cash_and_equivalents"].get("unit", "CNY_mn")
    mult = 100.0 if c_unit.endswith("_mn") else 1e8
    bundle["fields"]["cash_and_equivalents"]["values"]["FY2026Q3"] = {"value": 2317.17 * mult, "period_end": "2026-09-30"}
    bundle["fields"].setdefault("short_term_debt", {"unit": c_unit, "cumulative": False, "values": {}})
    bundle["fields"]["short_term_debt"]["values"]["FY2026Q3"] = {"value": 600.0 * mult, "period_end": "2026-09-30"}
    bundle["fields"].setdefault("interest_bearing_debt", {"unit": c_unit, "cumulative": False, "values": {}})
    bundle["fields"]["interest_bearing_debt"]["values"]["FY2026Q3"] = {"value": 5391.29 * mult, "period_end": "2026-09-30"}
    bundle["fields"]["operating_profit"] = {
        "unit": c_unit,
        "cumulative": False,
        "values": {"FY2026Q3": {"value": 600.0 * mult, "period_end": "2026-09-30"}},
    }
    # Ensure interest_expense absent at FY2026Q3 initially
    if "interest_expense" in bundle["fields"]:
        bundle["fields"]["interest_expense"].get("values", {}).pop("FY2026Q3", None)

    bpath = tmp_path / "hk_b.json"
    bpath.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")

    # Case A: bundle lacks interest_expense, operating_profit cumulative=False vs interest_expense_horizon="ytd" => NO ratio division
    dossier_a = {
        "meta": {"company": "腾讯控股", "code": "00700.HK", "market": "hk", "currency": "CNY", "period": "FY2026Q3"},
        "issues": [],
        "filing_supplemental": {
            "term_deposits_current_yi": 2159.44,
            "term_deposits_total_yi": 2940.10,
            "interest_expense_yi": 100.18,
            "interest_expense_period": "FY2026Q3",
            "interest_expense_horizon": "ytd",
            "goodwill_yi": 168.78,
            "goodwill_period": "FY2025",
            "goodwill_addition_yi": 12.5,
        },
        "evidence_registry": [
            {"ref_num": 1, "level": "L1", "category": "balance_notes", "file": "q3.txt", "line_start": 1, "line_end": 10, "section": "BS", "summary": "BS", "excerpt": "定期存款 215,944"},
        ],
    }
    dpath_a = tmp_path / "d_a.json"
    dpath_a.write_text(json.dumps(dossier_a, ensure_ascii=False), encoding="utf-8")
    out_a = tmp_path / "out_a"
    res_a = cr.compile_ring(bundle_path=bpath, dossier_path=dpath_a, out_dir=out_a, period="FY2026Q3")
    assert res_a["ok"] is True
    brief_a = Path(res_a["brief_path"]).read_text(encoding="utf-8")
    assert "口径未与营业利润直接相除" in brief_a
    assert "结构化包缺 `interest_expense`" not in brief_a
    assert "FY2025末账面商誉 168.78" in brief_a
    assert "口径注意：账面商誉取自 FY2025 末，勿与 FY2026Q3 本期新增商誉直接混为同一截面" in brief_a

    # Verify latest_cash_yi wiring -> hydrate_ring._extract_ground_truth computes 5257.27 and 4476.61
    summary_a = json.loads(Path(res_a["risk_summary_for_3r"]).read_text(encoding="utf-8"))
    calc_a = json.loads(Path(res_a["risk_bundle_json"]).read_text(encoding="utf-8"))
    assert summary_a["latest_cash_yi"] == pytest.approx(2317.17, abs=0.01)
    gt = hr._extract_ground_truth(summary_a, calc_a, dossier_a)
    assert any(abs(v - 5257.27) < 0.05 for v in gt.get("cash", [])), gt
    assert any(abs(v - 4476.61) < 0.05 for v in gt.get("cash", [])), gt

    # Case B: bundle ALREADY has interest_expense at FY2026Q3 => skip L1 interest block completely
    bundle_b = json.loads(json.dumps(bundle))
    bundle_b["fields"].setdefault("interest_expense", {"unit": c_unit, "cumulative": True, "values": {}})
    bundle_b["fields"]["interest_expense"]["values"]["FY2026Q3"] = {"value": 1.31 * mult, "period_end": "2026-09-30"}
    bpath_b = tmp_path / "cn_b.json"
    bpath_b.write_text(json.dumps(bundle_b, ensure_ascii=False), encoding="utf-8")
    out_b = tmp_path / "out_b"
    res_b = cr.compile_ring(bundle_path=bpath_b, dossier_path=dpath_a, out_dir=out_b, period="FY2026Q3")
    assert res_b["ok"] is True
    brief_b = Path(res_b["brief_path"]).read_text(encoding="utf-8")
    assert "结构化包缺 `interest_expense`" not in brief_b
    assert "L1 利息保障倍数复核" not in brief_b
    assert "L1 利息支出附注" not in brief_b


def test_risk_scan_web_radar_protocol_and_web_evidence_hydration(tmp_path: Path) -> None:
    import importlib.util

    cr_spec = importlib.util.spec_from_file_location("test_rs_cr_web", SCRIPTS_DIR / "compile_ring.py")
    assert cr_spec is not None and cr_spec.loader is not None
    cr = importlib.util.module_from_spec(cr_spec)
    cr_spec.loader.exec_module(cr)

    raw = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    bpath = tmp_path / "b.json"
    bpath.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    dossier = {
        "meta": {"company": raw["meta"]["company"], "code": raw["meta"]["code"], "market": "cn", "currency": "CNY", "period": raw["meta"]["data_through"]},
        "issues": [],
        "announcements": [{"date": "2026-10-30", "title": "2026年第三季度报告", "l0_flagged": False}],
        "evidence_registry": [
            {"ref_num": 1, "level": "L1", "category": "audit_governance", "file": "2025_an.txt", "line_start": 10, "line_end": 25, "section": "审计报告", "summary": "标准无保留意见", "excerpt": "标准无保留意见"},
        ],
    }
    dpath = tmp_path / "d.json"
    dpath.write_text(json.dumps(dossier, ensure_ascii=False), encoding="utf-8")
    out_dir = tmp_path / "compiled"
    c_res = cr.compile_ring(bundle_path=bpath, dossier_path=dpath, out_dir=out_dir, period=raw["meta"]["data_through"])
    assert c_res["ok"] is True
    brief = Path(c_res["brief_path"]).read_text(encoding="utf-8")
    assert "google:search" in brief and "<!-- BLOCK: web_evidence -->" in brief

    j_ok = tmp_path / "j_rs_web.md"
    j_ok.write_text(
        """<!-- BLOCK: meta -->
```json
{"risk_tier": "🟢 低风险", "headline": "盈利与现金匹配，外部监管检索零异常。", "enterprise_type": "常规制造业"}
```
<!-- BLOCK: conclusion_bullets -->
- ✅ **硬伤红灯与公告全量扫描**：标准无保留审计意见，外部检索未见监管处罚或做空质疑 [1][W1]。
- ✅ **核心财务印证**：主业盈利与回款匹配，净现比 1.10 倍，货币资金覆盖有息负债 1.50 倍。
- ❓ **主要关注点**：持续跟踪应收与存货周转。
<!-- BLOCK: unexcluded_doubt -->
本期三表、公告与外部联网检索齐全，未见重大盲区。
<!-- BLOCK: l0_section -->
**节首总判**：审计与合规扫描全部通过 [1][W1]。
- ✅ **审计意见为标准无保留。** 2025 年报获标准无保留意见 [1]。
- ✅ **审计机构连续稳定。** 无异常更换。
- ✅ **大股东股权质押安全。** 公告与外部检索未见高比例质押 [W1]。
- ✅ **独立董事无公开质疑或反对票。** 无异议记录。
- ✅ **核心财务与董秘岗位稳定（已全量扫描报告期公告标题）。** 核心高管稳定。
- ✅ **无监管立案、处罚或市场禁入记录。** 公告及外部监管网站核查零命中 [W1]。
**节尾结论**：治理与外部合规层面无硬伤。
<!-- BLOCK: signals_lead -->
财务信号健康。
<!-- BLOCK: signals_bullets -->
- ✅ **利润质量与四分法正常。** 核心盈利扎实。
- ✅ **货币资金与存贷结构健康。** 现金覆盖充足。
- ✅ **应收、存货与资产结构无虚胖。** 周转平稳。
- ✅ **收现回款与分红覆盖扎实。** 净现比稳健。
- ✅ **未触发高危组合预警。** 各项比率正常。
**节尾结论**：财务信号整体健康。
<!-- BLOCK: penetration_lead -->
偿债与现金流穿透安全。
<!-- BLOCK: penetration_bullets -->
- ✅ **主业利润变现比达标。** 获现率稳健。
- ✅ **上下游资金占用能力清晰。** 营运资金良性。
- ✅ **现金流肖像稳健。** 主业现金流为正。
- ✅ **归属结构匹配，无体外藏亏迹象。** 权益匹配。
- ✅ **母子公司资金往来清晰。** 无异常占用。
- ✅ **排险偿债安全垫充裕。** 短债覆盖充分。
**节尾结论**：流动性安全。
<!-- BLOCK: premises_lead -->
三大前提成立。
<!-- BLOCK: premises_bullets -->
- ✅ **利润为真：符合。** 现金与利润同步。
- ✅ **利润可持续：符合。** 主业需求平稳。
- ✅ **无需大量再投入：符合。** 资本开支可控。
<!-- BLOCK: falsify_rows -->
| 净现比 | 连续 2 年低于 0.70 | 2026–2027 年报 | 排险复核 |
<!-- BLOCK: evidence_rows -->
| 审计意见 | ✅ 通过 | 标准无保留 | 2025_an.txt L10-L25 [1] |
<!-- BLOCK: web_evidence -->
| W1 | 外部L0风险 | 2026 年 12 月 16 日证监会与交易所公开处罚检索零记录 | https://www.csrc.gov.cn/ | L3-核 |
""",
        encoding="utf-8",
    )
    out_md = tmp_path / "r_rs_web.md"
    hp = subprocess.run(
        [sys.executable, "-B", str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dpath), "--judgment", str(j_ok), "--out", str(out_md), "--precalc-dir", str(out_dir / "precalc"), "--mode", "local", "--json"],
        capture_output=True,
        text=True,
    )
    assert hp.returncode == 0, hp.stderr + hp.stdout
    res = json.loads(hp.stdout)
    assert res["ok"] is True, res
    assert res["web_evidence"]["ok"] is True and res["web_evidence"]["cited_ids"] == ["W1"]
    assert "外部联网风险雷达核查索引" in out_md.read_text(encoding="utf-8")

    # Missing [W9] triggers WEB_EVIDENCE_UNGROUNDED
    j_bad = tmp_path / "j_rs_bad.md"
    j_bad.write_text(j_ok.read_text(encoding="utf-8").replace("[W1]", "[W9]"), encoding="utf-8")
    hp_bad = subprocess.run(
        [sys.executable, "-B", str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dpath), "--judgment", str(j_bad), "--out", str(tmp_path / "r_rs_bad.md"), "--precalc-dir", str(out_dir / "precalc"), "--mode", "local", "--json"],
        capture_output=True,
        text=True,
    )
    res_bad = json.loads(hp_bad.stdout)
    assert res_bad["ok"] is False and "WEB_EVIDENCE_UNGROUNDED" in res_bad["failed_codes"]


def test_risk_scan_mobile_readability_compresses_repeated_gaps_and_keeps_11_lint_green(tmp_path: Path) -> None:
    import importlib.util

    cr_spec = importlib.util.spec_from_file_location("test_rs_cr_mob", SCRIPTS_DIR / "compile_ring.py")
    assert cr_spec is not None and cr_spec.loader is not None
    cr = importlib.util.module_from_spec(cr_spec)
    cr_spec.loader.exec_module(cr)

    raw = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    raw["fields"].pop("prepayment", None)
    raw["fields"].pop("interest_expense", None)
    bpath = tmp_path / "b_rs_mob.json"
    bpath.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

    dossier = {
        "meta": {"company": raw["meta"]["company"], "code": raw["meta"]["code"], "market": "cn", "currency": "CNY", "period": raw["meta"]["data_through"]},
        "issues": [
            "缺 interest_expense：字段缺失（数据源未覆盖）",
            "缺 prepayment：字段缺失（数据源未覆盖）",
            "缺 weighted_avg_shares：字段缺失（数据源未覆盖）",
        ],
        "announcements": [{"date": "2026-10-30", "title": "2026年第三季度报告", "l0_flagged": False}],
        "evidence_registry": [
            {"ref_num": 1, "level": "L1", "category": "audit_governance", "file": "2025_an.txt", "line_start": 10, "line_end": 25, "section": "审计报告", "summary": "标准无保留意见", "excerpt": "标准无保留意见"},
        ],
    }
    dpath = tmp_path / "d_rs_mob.json"
    dpath.write_text(json.dumps(dossier, ensure_ascii=False), encoding="utf-8")
    out_dir = tmp_path / "compiled"
    c_res = cr.compile_ring(bundle_path=bpath, dossier_path=dpath, out_dir=out_dir, period=raw["meta"]["data_through"])
    assert c_res["ok"] is True
    brief_txt = Path(c_res["brief_path"]).read_text(encoding="utf-8")
    assert "移动端呼吸感排版" in brief_txt

    j_ok = tmp_path / "j_rs_mob.md"
    j_ok.write_text(
        """<!-- BLOCK: meta -->
```json
{"risk_tier": "🟢 低风险", "headline": "盈利与现金匹配，十年复合增速 10.0%。", "enterprise_type": "常规制造业"}
```
<!-- BLOCK: conclusion_bullets -->
- ✅ **硬伤红灯与公告全量扫描**：标准无保留审计意见，1 条报告期公告无异常 [1]。
- ✅ **核心财务印证**：主业盈利与回款匹配，净现比 1.10 倍，货币资金覆盖有息负债 1.50 倍。
- ❓ **主要关注点**：持续跟踪应收与存货周转。
<!-- BLOCK: unexcluded_doubt -->
本期三表、公告与外部联网检索齐全，未见重大盲区。
<!-- BLOCK: l0_section -->
**节首总判**：审计与合规扫描全部通过 [1]。
- ✅ **审计意见为标准无保留。** 2025 年报获标准无保留意见 [1]。
- ✅ **审计机构连续稳定。** 无异常更换。
- ✅ **大股东股权质押安全。** 公告核查未见高比例质押。
- ✅ **独立董事无公开质疑或反对票。** 无异议记录。
- ✅ **核心财务与董秘岗位稳定（已全量扫描报告期公告标题）。** 核心高管稳定。
- ✅ **无监管立案、处罚或市场禁入记录。** 公告核查零命中。
**节尾结论**：治理层面无硬伤。
<!-- BLOCK: signals_lead -->
节首总判：财务信号健康。
<!-- BLOCK: signals_bullets -->
- ✅ **利润质量与四分法正常。** 核心盈利扎实。
- ✅ **货币资金与存贷结构健康。** 现金覆盖充足。
- ✅ **应收、存货与资产结构无虚胖。** 周转平稳。
- ✅ **收现回款与分红覆盖扎实。** 净现比稳健。
- ✅ **未触发高危组合预警。** 各项比率正常。
<!-- BLOCK: signals_tail -->
节尾结论：财务信号整体健康。
<!-- BLOCK: penetration_lead -->
节首总判：偿债与现金流穿透安全。
<!-- BLOCK: penetration_bullets -->
- ✅ **主业利润变现比达标。** 获现率稳健。
- ✅ **上下游资金占用能力清晰。** 营运资金良性。
- ✅ **现金流肖像稳健。** 主业现金流为正。
- ✅ **归属结构匹配，无体外藏亏迹象。** 权益匹配。
- ✅ **母子公司资金往来清晰。** 无异常占用。
- ✅ **排险偿债安全垫充裕。** 短债覆盖充分。
<!-- BLOCK: penetration_tail -->
节尾结论：流动性安全。
<!-- BLOCK: premises_lead -->
节首总判：三大前提成立。
<!-- BLOCK: premises_bullets -->
- ✅ **利润为真：符合。** 现金与利润同步。
- ✅ **利润可持续：符合。** 主业需求平稳。
- ✅ **无需大量再投入：符合。** 资本开支可控。
<!-- BLOCK: falsify_rows -->
| 净现比 | 连续 2 年低于 0.70 | 2026–2027 年报 | 排险复核 |
<!-- BLOCK: evidence_rows -->
| 审计意见 | ✅ 通过 | 标准无保留 | 2025_an.txt L10-L25 [1] |
""",
        encoding="utf-8",
    )
    out_md = tmp_path / "r_rs_mob.md"
    hp = subprocess.run(
        [sys.executable, "-B", str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dpath), "--judgment", str(j_ok), "--out", str(out_md), "--precalc-dir", str(out_dir / "precalc"), "--mode", "local", "--run-lint", "--json"],
        capture_output=True,
        text=True,
    )
    assert hp.returncode == 0, hp.stdout + "\n" + hp.stderr
    res = json.loads(hp.stdout)
    assert res["ok"] is True and res["failed_codes"] == [] and res["check_report_ok"] is True, res
    assert len(res["lint"]) == 11
    rep = out_md.read_text(encoding="utf-8")
    assert "**节首总判**：审计与合规扫描全部通过 [1]。\n\n- ✅ **审计意见为标准无保留。**" in rep
    assert "- ✅ **无监管立案、处罚或市场禁入记录。** 公告核查零命中。\n\n**节尾结论**：治理层面无硬伤。" in rep
    assert "- 口径限制与数据缺口（共 3 条，按数据包声明列表）：\n  - 缺 interest_expense" in rep
    assert "  - 深度穿透层（FY" in rep and "按0计" in rep


def test_q1_skip_denial_excludes_weijian_but_blocks_real_skip() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "rs_report_assertions_q1_test", SCRIPTS_DIR / "report_assertions.py"
    )
    assert spec and spec.loader
    ra = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = ra
    spec.loader.exec_module(ra)

    benign_cases = [
        "本报告期未见审计非标或强调事项段，审计意见正常 [1]。",
        "经核查现有资料，未见质押披露，标注缺公告待补证 [1]。",
        "未排除疑点：一是报告期公告全表缺公告。",
    ]
    for txt in benign_cases:
        assert ra.Q1_SKIP_DENIAL_RE.search(txt) is None, f"false positive on: {txt}"

    blocked_cases = [
        "本期未核查审计意见，跳过。",
        "暂未扫描报告期公告，直接通过。",
        "未做检查报告期公告全表。",
    ]
    for txt in blocked_cases:
        assert ra.Q1_SKIP_DENIAL_RE.search(txt) is not None, f"missed real skip on: {txt}"





