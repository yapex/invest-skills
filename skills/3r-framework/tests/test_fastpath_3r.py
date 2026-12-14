"""Red-first tests for 3r-framework compiled fast-path compile_ring and hydrate_ring."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = SKILL_DIR / "scripts"
SAMPLE_BUNDLE = SKILL_DIR / "examples" / "sample-bundle.json"


def test_3r_fastpath_scripts_help_and_fail_fast(tmp_path: Path) -> None:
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


def test_3r_compile_declarative_dcf_hydrate_and_lint_pass(tmp_path: Path) -> None:
    dossier_core_dir = SKILL_DIR.parent / "invest-shared" / "scripts"
    if str(dossier_core_dir) not in sys.path:
        sys.path.insert(0, str(dossier_core_dir))
    import dossier_core

    out_dir = tmp_path / "compiled"
    out_dir.mkdir()
    dossier = dossier_core.build_shared_dossier(SAMPLE_BUNDLE, period="FY2026H1")
    dossier_path = out_dir / "dossier.json"
    dossier_path.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")

    # 1) Compile ring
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
            "FY2026H1",
            "--json",
        ],
        capture_output=True,
        text=True,
    )
    assert c_proc.returncode == 0, c_proc.stderr
    c_res = json.loads(c_proc.stdout)
    assert c_res["ok"] is True
    assert (out_dir / "brief_3r.md").is_file()
    assert (out_dir / "precalc" / "3r_check.txt").is_file()
    assert (out_dir / "precalc" / "3r_summary.json").is_file()

    # 2) Need-evidence escalation check
    need_j = tmp_path / "need.md"
    need_j.write_text(
        '<!-- BLOCK: need_evidence -->\n```json\n[{"file": "2025_an.txt", "query_or_section": "Segment"}]\n```\n',
        encoding="utf-8",
    )
    need_proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "hydrate_ring.py"),
            "--dossier",
            str(dossier_path),
            "--judgment",
            str(need_j),
            "--out",
            str(tmp_path / "unused.md"),
            "--json",
        ],
        capture_output=True,
        text=True,
    )
    assert need_proc.returncode == 0
    assert json.loads(need_proc.stdout)["status"] == "need_evidence"

    # 3) Full judgment with declarative valuation_params and {{dcf.*}} placeholders
    judgment = tmp_path / "judgment_3r.md"
    judgment.write_text(
        """<!-- BLOCK: meta -->
```json
{
  "tier_label": "合格（标准配置）",
  "headline": "M0/B1–B5 无一票否决，B3 提价权 B 级，Right People 资本配置清晰。",
  "pricing_grade": "B 级（结构升级型）"
}
```

<!-- BLOCK: valuation_params -->
```json
{
  "owner_earnings_base": 18.0,
  "g1": [0.05, 0.08, 0.11],
  "g2": 0.03,
  "risk_tier": "core",
  "rf": 0.02,
  "certainty": "normal",
  "payout": 0.45,
  "base_reason": "剔除短期扰动后的常态化股东盈余 18.0 亿元（已扣 SBC）。"
}
```

<!-- BLOCK: summary_table_rows -->
| 1. 存在性（B1） | 下游核心需求稳态，十年平滑增长 | ✅ | 十年营收与净利连续增长，无结构崩盘 | H1（2026–2027 年） |
| 2. 独占与提价（B2/B3） | 渠道与产品壁垒 + B 级提价权 | ✅ | 毛利率稳居 38% 附近，毛销差保持扩张 | H2/H3（年度连续监测） |
| 3. 含金量与回报（B4/B5） | 高净现比 + 低资本消耗，ROIC 稳健 | ✅ | 经营现金流/净利大于 1.0，资本开支受控 | H4（2027H1 投产节点） |
| 4. Right People（P1/P2） | 分红与资本配置清晰，无治理红旗 | ✅ | 持续现金分红与净现金稳健，零高溢价跨界 | H5（年度股东大会） |

<!-- BLOCK: business -->
- **M0 赚钱机制**：向核心客户供应高粘性主力产品并收取稳定差价，不押注单一宏观变量（✅）。
- **B1 需求长青与抹掉测试**：十年营收连续向上且下游复购粘性强，明天从行业抹掉无法由对手无缝补位（✅）。
- **B2 护城河战史与鱼塘份额**：长期竞争中对手降价未撼动主力份额，公司保持头部利润份额（✅）。

<!-- BLOCK: pricing_power -->
- **B3 提价权（危机压力测试）**：**B 级（结构升级型）**。十年毛利率稳定在 37% 以上，销售费用率未吞噬毛利，毛销差同步提升，B3 提价权量化检验稳健（✅）。

<!-- BLOCK: moat_and_roic -->
- **B4–B5 含金量与复利引擎**：十年自由现金流转化率高于 0.90，无杠杆回报高于 15%，依靠工艺效率领先对手（✅）。
- **B6 侵蚀因子**：若二线竞争者价格战外溢至主力产品线，将压缩毛利率与毛销差（⚠️，纳入文末 H1/H2 跟踪）。

<!-- BLOCK: people -->
- **P1 十年资本配置总账**：公司近十年累计现金分红占自由现金流约 50%，并无低效扩张，股权激励（SBC）稀释比例可控且留存 1 元创造超 1 元市值（✅）。
- **P2 诚信与利益一致三红线**：大股东无资金占用与高频定增圈钱记录，三年战略承诺兑现度高，私有化自营同样可行，可安心持有 5 年（✅）。

<!-- BLOCK: price_narrative -->
基于常态化基数计算的理想买入区间为 **{{dcf.buy_zone}}**（中性每股 {{dcf.neutral_ps}}，悲观每股 {{dcf.pess_ps}}，乐观每股 {{dcf.opt_ps}}），现价隐含十年增速为 **{{dcf.implied_g_10y}}**；红线价触发任一 H1–H5 条款即执行，逻辑坏线为壁垒破产，极端高估双轨线为 **{{dcf.sell_extreme}}**。

<!-- BLOCK: falsify_rows -->
| H1 | 核心产品毛利率 | 连续 2 年低于 32% | FY2026–FY2027 年报 | 触及红线卖出 |
| H2 | 毛销差与费用率 | 毛销差跌破 28% | FY2026–FY2027 年报 | 提价权降级并减仓 |
| H3 | 净现比与回款 | 净现比连续 2 年低于 0.70 | FY2026–FY2027 年报 | 联动排雷复核 |
| H4 | 资本配置回报 | 分红回购合计低于自由现金流 30% | FY2027 年度股东大会 | 逻辑坏卖出 |
""",
        encoding="utf-8",
    )

    for mode in ("local", "cloud"):
        out_md = tmp_path / f"report_3r_{mode}.md"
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
        assert "{{" not in out_md.read_text(encoding="utf-8")
        assert res["dcf"]["neutral_ps"]


def test_3r_dual_currency_hk_fx_guard_and_grounding_mismatch(tmp_path: Path) -> None:
    dossier_core_dir = SKILL_DIR.parent / "invest-shared" / "scripts"
    if str(dossier_core_dir) not in sys.path:
        sys.path.insert(0, str(dossier_core_dir))
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    import dcf_scenario
    import dossier_core

    out_dir = tmp_path / "compiled_hk"
    precalc_dir = out_dir / "precalc"
    precalc_dir.mkdir(parents=True)
    dossier = dossier_core.build_shared_dossier(SAMPLE_BUNDLE, period="FY2026H1")
    dossier["meta"]["market"] = "hk"
    dossier["meta"]["currency"] = "CNY"
    dossier["meta"]["quote_currency"] = "HKD"
    dossier_path = out_dir / "dossier.json"
    dossier_path.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {
        "ok": True,
        "company": "示例港股",
        "code": "00700",
        "market": "hk",
        "currency": "CNY",
        "quote_currency": "HKD",
        "fx_rate": None,
        "amount_unit": "亿",
        "period": "FY2026H1",
        "as_of": "2026-12-13",
        "years": [2025, 2024, 2023, 2022, 2021],
        "ten_year_metrics": {
            "2025": {"revenue_yi": 100.0, "parent_np_yi": 20.0, "ocf_yi": 22.0, "capex_yi": 5.0, "gross_margin_pct": 40.0, "gross_sell_spread_pct": 30.0, "roe_pct": 18.0, "ocf_to_np": 1.1},
            "2024": {"revenue_yi": 90.0, "parent_np_yi": 18.0, "ocf_yi": 19.0, "capex_yi": 4.5, "gross_margin_pct": 39.0, "gross_sell_spread_pct": 29.0, "roe_pct": 17.0, "ocf_to_np": 1.06},
            "2023": {"revenue_yi": 82.0, "parent_np_yi": 16.0, "ocf_yi": 17.0, "capex_yi": 4.0, "gross_margin_pct": 38.5, "gross_sell_spread_pct": 28.5, "roe_pct": 16.5, "ocf_to_np": 1.06},
            "2022": {"revenue_yi": 75.0, "parent_np_yi": 14.5, "ocf_yi": 15.5, "capex_yi": 3.8, "gross_margin_pct": 38.0, "gross_sell_spread_pct": 28.0, "roe_pct": 16.0, "ocf_to_np": 1.07},
            "2021": {"revenue_yi": 68.0, "parent_np_yi": 13.0, "ocf_yi": 14.0, "capex_yi": 3.5, "gross_margin_pct": 37.5, "gross_sell_spread_pct": 27.5, "roe_pct": 15.5, "ocf_to_np": 1.08},
        },
        "latest_fy": "2025",
        "latest_fy_metrics": {"revenue_yi": 100.0, "parent_np_yi": 20.0, "ocf_yi": 22.0, "capex_yi": 5.0, "gross_margin_pct": 40.0},
        "latest_close": 400.0,
        "shares_yi": 1.0,
    }
    (precalc_dir / "3r_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    base_blocks = """<!-- BLOCK: meta -->
```json
{"tier_label": "合格（标准配置）", "headline": "双币种口径稳健。", "pricing_grade": "B 级（结构升级型）"}
```
<!-- BLOCK: summary_table_rows -->
| 1. 存在性（B1） | 核心需求稳定 | ✅ | 营业收入 100.00 亿元 | H1（2026–2027 年） |
<!-- BLOCK: business -->
- **M0 赚钱机制**：主业持续服务高频客户（✅）。
<!-- BLOCK: pricing_power -->
- **B3 提价权（危机压力测试）**：**B 级**。毛利率 40.0% 维持稳健（✅）。
<!-- BLOCK: moat_and_roic -->
- **B4–B5 含金量与复利引擎**：自由现金流稳健，回报超 15%（✅）。
<!-- BLOCK: people -->
- **P1 十年资本配置总账**：持续分红占自由现金流约 45%，股权激励（SBC）摊薄低于 2%（✅）。
<!-- BLOCK: price_narrative -->
理想买入区间 **{{dcf.buy_zone}}**（中性 {{dcf.neutral_ps}}），隐含增速 **{{dcf.implied_g_10y}}**；红线/逻辑坏/高估 **{{dcf.sell_extreme}}**。
<!-- BLOCK: falsify_rows -->
| H1 | 毛利率 | 连续 2 年低于 32% | FY2027 年报 | 触及红线卖出 |
| H2 | 毛销差 | 连续 2 年跌破 25% | FY2027 年报 | 降级复核 |
| H3 | 净现比 | 连续 2 年低于 0.70 | FY2027 年报 | 联动排雷 |
"""

    # 1) Missing fx under dual-currency HK fails fast with VALUATION_PARAM_ERROR
    no_fx_j = tmp_path / "j_nofx.md"
    no_fx_j.write_text(
        '<!-- BLOCK: valuation_params -->\n```json\n{"owner_earnings_base": 18.0, "g1": [0.05, 0.08, 0.11], "g2": 0.03}\n```\n'
        + base_blocks,
        encoding="utf-8",
    )
    p_fail = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dossier_path), "--judgment", str(no_fx_j), "--out", str(tmp_path / "r_fail.md"), "--json"],
        capture_output=True,
        text=True,
    )
    assert p_fail.returncode == 1
    res_fail = json.loads(p_fail.stdout)
    assert res_fail["ok"] is False
    assert res_fail["status"] == "error"
    assert "VALUATION_PARAM_ERROR" in res_fail["failed_codes"]

    # 2) Passing fx=0.92 aligns price*0.92 with dcf_scenario.analyze and renders CNY + HKD conversion note
    fx = 0.92
    with_fx_j = tmp_path / "j_fx.md"
    with_fx_j.write_text(
        f'<!-- BLOCK: valuation_params -->\n```json\n{{"owner_earnings_base": 18.0, "g1": [0.05, 0.08, 0.11], "g2": 0.03, "risk_tier": "core", "rf": 0.02, "certainty": "normal", "payout": 0.45, "fx": {fx}}}\n```\n'
        + base_blocks,
        encoding="utf-8",
    )
    out_fx = tmp_path / "r_fx.md"
    p_ok = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dossier_path), "--judgment", str(with_fx_j), "--out", str(out_fx), "--run-lint", "--json"],
        capture_output=True,
        text=True,
    )
    assert p_ok.returncode == 0, f"stderr={p_ok.stderr}\nstdout={p_ok.stdout}"
    res_ok = json.loads(p_ok.stdout)
    assert res_ok["ok"] is True
    assert res_ok["dcf"]["buy_zone"].endswith("元")
    expected_dcf = dcf_scenario.analyze(
        base=18.0, g1s=[0.05, 0.08, 0.11], g2=0.03, r=dcf_scenario.risk_tier_rate("core", 0.02),
        years=5, shares=1.0, deep=0.35, std=0.30, price=400.0 * fx, payout=0.45, rf=0.02, ps_unit="元",
    )
    expected_zone = f"{expected_dcf['zone']['lo']:.2f}–{expected_dcf['zone']['hi']:.2f} 元"
    assert res_ok["dcf"]["buy_zone"] == expected_zone
    fx_md = out_fx.read_text(encoding="utf-8")
    assert "HKD" in fx_md
    assert f"--fx {fx:.4f}" in fx_md

    # 3) Fabricated figure triggers hard failure NUMERIC_GROUNDING_MISMATCH even if report is otherwise valid
    bad_num_j = tmp_path / "j_badnum.md"
    bad_num_j.write_text(
        (
            f'<!-- BLOCK: valuation_params -->\n```json\n{{"owner_earnings_base": 18.0, "g1": [0.05, 0.08, 0.11], "g2": 0.03, "fx": {fx}}}\n```\n'
            + base_blocks.replace("主业持续服务高频客户（✅）。", "本期营业收入 9999 亿元，规模大幅扩张（✅）。")
        ),
        encoding="utf-8",
    )
    p_ground = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dossier_path), "--judgment", str(bad_num_j), "--out", str(tmp_path / "r_ground.md"), "--run-lint", "--json"],
        capture_output=True,
        text=True,
    )
    assert p_ground.returncode == 1
    res_ground = json.loads(p_ground.stdout)
    assert res_ground["ok"] is False
    assert "NUMERIC_GROUNDING_MISMATCH" in res_ground["failed_codes"]
    assert res_ground["grounding"]["ok"] is False


def test_3r_unresolved_placeholder_emits_failed_code(tmp_path: Path) -> None:
    dossier_core_dir = SKILL_DIR.parent / "invest-shared" / "scripts"
    if str(dossier_core_dir) not in sys.path:
        sys.path.insert(0, str(dossier_core_dir))
    import dossier_core

    out_dir = tmp_path / "compiled_unres"
    out_dir.mkdir()
    dossier = dossier_core.build_shared_dossier(SAMPLE_BUNDLE, period="FY2026H1")
    dossier_path = out_dir / "dossier.json"
    dossier_path.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")

    p_c = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "compile_ring.py"), "--bundle", str(SAMPLE_BUNDLE), "--dossier", str(dossier_path), "--out-dir", str(out_dir), "--period", "FY2026H1", "--json"],
        capture_output=True,
        text=True,
    )
    assert p_c.returncode == 0

    bad_j = tmp_path / "j_unres.md"
    bad_j.write_text(
        """<!-- BLOCK: meta -->
```json
{"tier_label": "合格（标准配置）", "headline": "测未解析占位符。", "pricing_grade": "B 级"}
```
<!-- BLOCK: valuation_params -->
```json
{"owner_earnings_base": 18.0, "g1": [0.05, 0.08, 0.11], "g2": 0.03}
```
<!-- BLOCK: price_narrative -->
买入区间 **{{dcf.buy_zone}}**，不存在字段 {{dcf.nonexistent}}。
""",
        encoding="utf-8",
    )
    p_h = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dossier_path), "--judgment", str(bad_j), "--out", str(tmp_path / "r_unres.md"), "--json"],
        capture_output=True,
        text=True,
    )
    assert p_h.returncode == 1
    res = json.loads(p_h.stdout)
    assert res["ok"] is False
    assert "dcf.nonexistent" in res["unresolved_placeholders"]
    assert "UNRESOLVED_PLACEHOLDER" in res["failed_codes"]


def test_3r_outsiders_five_lever_ledger_untruncated_calculators_and_hydration(tmp_path: Path) -> None:
    dossier_core_dir = SKILL_DIR.parent / "invest-shared" / "scripts"
    if str(dossier_core_dir) not in sys.path:
        sys.path.insert(0, str(dossier_core_dir))
    import dossier_core

    b = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    fields = b["fields"]
    years_all = sorted(k for k in fields["parent_net_profit"]["values"] if k.startswith("FY"))
    cap_unit = str((fields.get("capital_expenditure") or {}).get("unit") or "CNY")
    cap_mult = 1e6 if cap_unit.endswith("_mn") else 1.0
    # Enrich FY entries with goodwill, M&A/investing outflows, buybacks, debt, and monthly PE series
    for idx, pk in enumerate(years_all):
        pe = fields["parent_net_profit"]["values"][pk]["period_end"]
        src = {"tier": "L1", "file": "sample_an.txt", "line": 100 + idx, "quote": pk}
        gw_val = 450e8 if idx >= 2 else 80e8
        fields.setdefault("goodwill", {"unit": "CNY", "cumulative": False, "values": {}})["values"][pk] = {
            "value": gw_val, "period_end": pe, "source": src,
        }
        cap = abs(float((fields.get("capital_expenditure", {}).get("values", {}).get(pk) or {}).get("value") or 0.0)) * cap_mult
        ma_out = 200e8 if idx == 2 else 10e8
        fields.setdefault("investing_cash_flow", {"unit": "CNY", "cumulative": True, "values": {}})["values"][pk] = {
            "value": -(cap + ma_out), "period_end": pe, "source": src,
        }
        fields.setdefault("buyback_paid", {"unit": "CNY", "cumulative": True, "values": {}})["values"][pk] = {
            "value": 5e8, "period_end": pe, "source": src,
        }
        fields.setdefault("total_debt", {"unit": "CNY", "cumulative": False, "values": {}})["values"][pk] = {
            "value": 120e8 if idx >= 2 else 30e8, "period_end": pe, "source": src,
        }

    # Build >= 24 monthly PE points so weighted buyback timing activates cleanly
    pe_vals: dict[str, float] = {}
    for pk in years_all:
        yr = pk[2:6]
        for m in ("03-31", "06-30", "09-30", "12-31"):
            pe_vals[f"{yr}-{m}"] = 18.0 if int(yr) <= 2022 else 26.0
    b.setdefault("market_series", {})["pe_ttm"] = {
        "unit": "ratio", "freq": "quarterly", "source": "L2:test", "method": "contract", "values": pe_vals,
    }

    bpath = tmp_path / "enriched_bundle.json"
    bpath.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")

    mat_dir = tmp_path / "materials"
    mat_dir.mkdir()
    (mat_dir / "sample_2025_an.txt").write_text(
        "\n".join([
            "2025 年年度报告",
            "重大资产重组与商誉减值：并购整合后保持纪律，商誉未出现大额减值。",
            "股东回报规划与股份回购：近三年回购注销与现金分红合计超自由现金流 80%。",
            "战略调整与管理层反思：公司在 2023 年坦承前期扩张节奏过快并主动收缩非核心业务。",
        ]),
        encoding="utf-8",
    )
    tr_dir = mat_dir / "transcripts"
    tr_dir.mkdir()
    (tr_dir / "2025FY_transcript.md").write_text(
        "# 2025FY transcript\n来源: 业绩会\nURL: https://example.com\n拉取日: 2026-12-14\n层级: L1.5\n\n"
        "Prepared Remarks\n管理层回顾并购整合得失。\nQuestions and Answers\nCEO 回应战略调整与回购择时。\n",
        encoding="utf-8",
    )

    dossier = dossier_core.build_shared_dossier(bpath, materials_dir=mat_dir, period="FY2025")
    dossier["xbrl_supplemental"] = {"FY2025": {"unit": "CNY_mn", "sbc_expense": 120.0}}
    out_dir = tmp_path / "compiled"
    out_dir.mkdir()
    dossier_path = out_dir / "dossier.json"
    dossier_path.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")

    c_proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "compile_ring.py"), "--bundle", str(bpath), "--dossier", str(dossier_path), "--out-dir", str(out_dir), "--period", "FY2025", "--json"],
        capture_output=True,
        text=True,
    )
    assert c_proc.returncode == 0, c_proc.stderr

    summary = json.loads((out_dir / "precalc" / "3r_summary.json").read_text(encoding="utf-8"))
    cap = summary["outsiders_capital_allocation"]
    assert len(cap["years"]) >= 5
    totals = cap["totals"]
    assert totals["max_goodwill_jump"]["delta_yi"] > 300.0
    assert totals["non_capex_cfi_sum_yi"] < -100.0
    assert totals["buyback_weighted_pe_pct"] is not None
    assert totals["sbc_sum_yi"] == 1.2

    brief_txt = (out_dir / "brief_3r.md").read_text(encoding="utf-8")
    for idx in range(1, 7):
        assert f"[{idx}/6]" in brief_txt, f"missing calculator [{idx}/6] in brief_3r.md"
    assert "《商界局外人》十年资本配置五方向预计算总账" in brief_txt
    assert "跨年定性与治理一手原文摘录" in brief_txt
    assert "坦承前期扩张节奏过快" in brief_txt
    assert "3–5 年战略承诺兑现与漂移核销" in brief_txt

    j_rich = tmp_path / "j_rich.md"
    j_rich.write_text(
        """<!-- BLOCK: meta -->
```json
{"tier_label": "合格（标准配置）", "headline": "商业壁垒与资本配置稳健。", "pricing_grade": "B 级（结构升级型）"}
```
<!-- BLOCK: valuation_params -->
```json
{"owner_earnings_base": 18.0, "g1": [0.05, 0.08, 0.11], "g2": 0.03, "risk_tier": "core", "rf": 0.02, "certainty": "normal", "payout": 0.45, "base_reason": "常态化股东盈余 18 亿元。"}
```
<!-- BLOCK: summary_table_rows -->
| 1. 存在性（B1） | 核心需求稳定 | ✅ | 多年营收平稳增长 | H1（2026–2027 年） |
| 2. 独占与提价（B2/B3） | 壁垒稳固与 B 级提价权 | ✅ | 毛利率与毛销差稳定 | H2（年度监测） |
| 3. 含金量与回报（B4/B5） | 高净现比与资本回报 | ✅ | 自由现金流充沛 | H3（2027 年） |
| 4. Right People（P1/P2） | 五方向资本配置清晰 | ✅ | 分红与回购连续兑现，战略坦诚 | H4（年度股东会） |
<!-- BLOCK: business -->
- **M0 赚钱机制**：向客户收费提供高粘性服务（✅）。
- **B1 需求长青与抹掉测试**：需求持续十年以上，对手无法短期替代（✅）。
- **B2 护城河战史与鱼塘份额**：经历行业竞争后整合头部份额并筑高壁垒 [1]（✅）。
<!-- BLOCK: pricing_power -->
- **B3 提价权（危机压力测试）**：**B 级（结构升级型）**。毛利率稳定且毛销差扩张（✅）。
<!-- BLOCK: moat_and_roic -->
- **B4–B5 含金量与复利引擎**：自由现金流转化扎实，投入资本回报稳健（✅）。
- **B6 侵蚀因子**：关注新竞争者对毛利率的冲击（⚠️）。
<!-- BLOCK: people -->
- **P1 十年资本配置能力（《商界局外人》五方向长周期评价）**：①有机再投资 CapEx 占比温和；②并购带来商誉跃升后整合未现减值 [1]；③连续多年稳定现金分红；④回购持续实施并跟踪市盈率分位择时；⑤负债率整体可控。
- **P2 诚信、战略漂移与坦诚认错**：3–5 年战略承诺中管理层曾坦承 2023 年扩张过快并主动收缩（商业判断可辩护、披露纪律 🟢）[2]；本地材料未含独立代理声明（DEF 14A）明细，激励条款留作边界说明；能安心持有 5 年（✅）。
<!-- BLOCK: price_narrative -->
理想买入区间 **{{dcf.buy_zone}}**（中性 {{dcf.neutral_ps}}，悲观 {{dcf.pess_ps}}，乐观 {{dcf.opt_ps}}），隐含十年增速 **{{dcf.implied_g_10y}}**；红线/逻辑坏/极端高估 **{{dcf.sell_extreme}}**。
<!-- BLOCK: falsify_rows -->
| H1 | 毛利率 | 连续 2 年低于 32% | FY2026–FY2027 年报 | 红线卖出 |
| H2 | 毛销差与费率 | 毛销差跌破 25% | FY2027 年报 | 降仓复核 |
| H3 | 净现比与商誉 | 净现比连续 2 年低于 0.70 或发生大额商誉减值 | FY2027 年报 | 联动排雷 |
""",
        encoding="utf-8",
    )

    for mode in ("local", "cloud"):
        out_md = tmp_path / f"r_rich_{mode}.md"
        h_proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dossier_path), "--judgment", str(j_rich), "--out", str(out_md), "--mode", mode, "--run-lint", "--json"],
            capture_output=True,
            text=True,
        )
        assert h_proc.returncode == 0, f"mode={mode} stderr={h_proc.stderr}\nstdout={h_proc.stdout}"
        h_res = json.loads(h_proc.stdout)
        assert h_res["ok"] is True
        assert h_res["failed_codes"] == []
        assert h_res["warn_codes"] == []
        report_txt = out_md.read_text(encoding="utf-8")
        assert "非 CapEx 投资净流（并购代理）" in report_txt
        assert "资本配置汇总" in report_txt
