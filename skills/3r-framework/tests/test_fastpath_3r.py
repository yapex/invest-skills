"""Red-first tests for 3r-framework compiled fast-path compile_ring and hydrate_ring."""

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
    years_all = sorted(k for k in fields["parent_net_profit"]["values"] if len(k) == 6 and k.startswith("FY"))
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


def test_3r_capital_allocation_full_ledger_debt_funding_sbc_and_ma_roic(tmp_path: Path) -> None:
    dossier_core_dir = SKILL_DIR.parent / "invest-shared" / "scripts"
    if str(dossier_core_dir) not in sys.path:
        sys.path.insert(0, str(dossier_core_dir))
    import dossier_core

    cap_script = SCRIPTS_DIR / "capital_allocation.py"
    assert cap_script.is_file(), f"missing {cap_script}"
    help_proc = subprocess.run(
        [sys.executable, "-I", "-B", str(cap_script), "--help"],
        capture_output=True,
        text=True,
    )
    assert help_proc.returncode == 0, f"capital_allocation.py --help failed: {help_proc.stderr}"

    raw_us = SAMPLE_BUNDLE.read_text(encoding="utf-8").replace("CNY", "USD")
    b = json.loads(raw_us)
    b["meta"]["market"] = "us"
    b["meta"]["company"] = "US Capital Test Corp"
    b["meta"]["code"] = "USCAP"
    b["meta"]["currency"] = "USD"
    b["meta"]["quote_currency"] = "USD"
    b["meta"]["fiscal_year_end"] = "12-31"
    b["meta"]["data_through"] = "FY2026Q3"

    fields = b["fields"]
    # US contract: use sga_expense instead of sell_expense, and remove CN-only deduct_profit
    sell_entry = fields.pop("sell_expense", None)
    if sell_entry:
        fields["sga_expense"] = sell_entry
    fields.pop("deduct_profit", None)
    # Remove total_debt if present; rely strictly on interest_bearing_debt
    fields.pop("total_debt", None)

    years_all = sorted(k for k in fields["parent_net_profit"]["values"] if len(k) == 6 and k.startswith("FY"))
    # Set deterministic 10y flows in USD_mn (100 USD_mn = 1 亿 USD):
    # OCF ~ 20/yr -> 200 亿 total, CapEx ~ 2/yr -> 20 亿 total, FCF ~ 180 亿 total
    # Dividends ~ 4/yr -> 40 亿, Buybacks ~ 10/yr -> 100 亿 (return = 140 亿 <= 180 亿 FCF)
    # Major M&A in 2017 (35 亿) & 2021 (45 亿) -> total non-CapEx CFI = -80 亿 -> FCF after return & M&A = -40 亿
    # Net debt issuance in 2017 (+20 亿) & 2021 (+25 亿) -> CFF > 0 in 2017 & 2021
    ocf_yi_map = {2016: 12.0, 2017: 14.0, 2018: 16.0, 2019: 17.0, 2020: 19.0, 2021: 21.0, 2022: 22.0, 2023: 24.0, 2024: 26.0, 2025: 29.0}
    cap_yi_map = {y: 2.0 for y in ocf_yi_map}
    div_yi_map = {y: 4.0 for y in ocf_yi_map}
    bb_yi_map = {y: 10.0 for y in ocf_yi_map}
    ma_yi_map = {y: (35.0 if y == 2017 else (45.0 if y == 2021 else 0.0)) for y in ocf_yi_map}
    cff_yi_map = {y: (12.0 if y == 2017 else (15.0 if y == 2021 else -14.0)) for y in ocf_yi_map}
    gw_yi_map = {2017: 25.0, 2018: 25.0, 2019: 25.0, 2020: 25.0, 2021: 65.0, 2022: 65.0, 2023: 65.0, 2024: 65.0, 2025: 65.0}
    debt_yi_map = {2017: 40.0, 2018: 40.0, 2019: 40.0, 2020: 40.0, 2021: 65.0, 2022: 65.0, 2023: 65.0, 2024: 65.0, 2025: 65.0}
    sh_yi_map = {2017: 2.000, 2018: 1.980, 2019: 1.950, 2020: 1.920, 2021: 1.900, 2022: 1.870, 2023: 1.850, 2024: 1.820, 2025: 1.800}
    wsh_yi_map = {2016: 2.040, 2017: 2.010, 2018: 1.990, 2019: 1.965, 2020: 1.935, 2021: 1.910, 2022: 1.885, 2023: 1.860, 2024: 1.835, 2025: 1.810}

    fields["weighted_avg_shares"] = {"unit": "shares_mn", "cumulative": False, "values": {}}
    fields["total_profit"] = {"unit": "USD_mn", "cumulative": True, "values": {}}
    fields["income_tax"] = {"unit": "USD_mn", "cumulative": True, "values": {}}

    for pk in years_all:
        yr = int(pk[2:6])
        pe = fields["parent_net_profit"]["values"][pk]["period_end"]
        src = {"tier": "L1", "file": "uscap_an.txt", "line": 100 + yr, "quote": pk}
        # USD_mn: 1 亿 = 100 mn
        fields["operating_cash_flow"]["values"][pk] = {"value": ocf_yi_map[yr] * 100.0, "period_end": pe, "source": src}
        fields["capital_expenditure"]["values"][pk] = {"value": cap_yi_map[yr] * 100.0, "period_end": pe, "source": src}
        fields["dividends_paid"]["values"][pk] = {"value": div_yi_map[yr] * 100.0, "period_end": pe, "source": src}
        fields["buyback_paid"]["values"][pk] = {"value": bb_yi_map[yr] * 100.0, "period_end": pe, "source": src}
        fields["investing_cash_flow"]["values"][pk] = {"value": -(cap_yi_map[yr] + ma_yi_map[yr]) * 100.0, "period_end": pe, "source": src}
        fields["financing_cash_flow"]["values"][pk] = {"value": cff_yi_map[yr] * 100.0, "period_end": pe, "source": src}
        op_yi = ocf_yi_map[yr] * 0.9
        fields["operating_profit"]["values"][pk] = {"value": op_yi * 100.0, "period_end": pe, "source": src}
        fields["total_profit"]["values"][pk] = {"value": op_yi * 100.0, "period_end": pe, "source": src}
        fields["income_tax"]["values"][pk] = {"value": op_yi * 0.20 * 100.0, "period_end": pe, "source": src}
        fields["parent_net_profit"]["values"][pk] = {"value": op_yi * 0.80 * 100.0, "period_end": pe, "source": src}
        fields["total_equity"]["values"][pk] = {"value": 30.0 * 100.0, "period_end": pe, "source": src}
        fields["parent_equity"]["values"][pk] = {"value": 30.0 * 100.0, "period_end": pe, "source": src}
        fields["cash_and_equivalents"]["values"][pk] = {"value": 15.0 * 100.0, "period_end": pe, "source": src}
        fields["total_assets"]["values"][pk] = {"value": 120.0 * 100.0, "period_end": pe, "source": src}
        fields["weighted_avg_shares"]["values"][pk] = {"value": wsh_yi_map[yr] * 100.0, "period_end": pe, "source": src}

        if yr == 2016:
            # Deliberately omit 2016 balance-sheet shares, goodwill, and debt (mirroring US SEC 10y reality)
            fields["total_shares"]["values"].pop(pk, None)
            fields["goodwill"]["values"].pop(pk, None)
            fields["interest_bearing_debt"]["values"].pop(pk, None)
            fields["short_term_debt"]["values"].pop(pk, None)
            fields["long_term_debt"]["values"].pop(pk, None)
        else:
            fields["goodwill"]["values"][pk] = {"value": gw_yi_map[yr] * 100.0, "period_end": pe, "source": src}
            fields["interest_bearing_debt"]["values"][pk] = {"value": debt_yi_map[yr] * 100.0, "period_end": pe, "source": src}
            fields["short_term_debt"]["values"][pk] = {"value": 0.0, "period_end": pe, "source": src}
            fields["long_term_debt"]["values"][pk] = {"value": debt_yi_map[yr] * 100.0, "period_end": pe, "source": src}
            fields["total_shares"]["values"][pk] = {"value": sh_yi_map[yr] * 100.0, "period_end": pe, "source": src}

    # Add latest FY2026Q3 fields copied cleanly from FY2025 scaled to 9m + point-in-time balance
    for fname, fobj in list(fields.items()):
        vals = fobj.get("values") or {}
        if "FY2025" in vals:
            cell = dict(vals["FY2025"])
            cell["period_end"] = "2026-09-30"
            vals["FY2026Q3"] = cell
            vals.pop("FY2026H1", None)
    b["meta"]["disclosures"]["FY2026Q3"] = "2026-10-28"

    pe_vals = {}
    for yr in range(2016, 2026):
        for m in ("03-31", "06-30", "09-30", "12-31"):
            pe_vals[f"{yr}-{m}"] = 20.0 if yr <= 2020 else 32.0
    b.setdefault("market_series", {})["pe_ttm"] = {
        "unit": "ratio", "freq": "quarterly", "source": "L2:test", "method": "contract", "values": pe_vals,
    }

    bpath = tmp_path / "uscap_bundle.json"
    bpath.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")

    xbrl_supp = {
        f"FY{yr}": {
            "unit": "USD_mn",
            "sbc_expense": 150.0,  # 1.50 亿/yr -> 15.00 亿 over 10y
            "acquisitions_paid": ma_yi_map[yr] * 100.0 if ma_yi_map[yr] > 0 else 0.0,
            "debt_issued": 2000.0 if yr == 2017 else (2500.0 if yr == 2021 else 0.0),
            "debt_repaid": 200.0 if yr in (2022, 2023) else 0.0,
            "net_debt_issued": (2000.0 if yr == 2017 else (2500.0 if yr == 2021 else (-200.0 if yr in (2022, 2023) else 0.0))),
        }
        for yr in range(2016, 2026)
    }
    mpath = tmp_path / "uscap_manifest.json"
    mpath.write_text(json.dumps({"xbrl_supplemental": xbrl_supp, "events": {"notices": [], "risks": []}}), encoding="utf-8")

    # 1) Standalone CLI capital_allocation.py works
    cli_proc = subprocess.run(
        [sys.executable, "-B", str(cap_script), str(bpath), "--manifest", str(mpath), "--json"],
        capture_output=True,
        text=True,
    )
    assert cli_proc.returncode == 0, cli_proc.stderr
    cli_ledger = json.loads(cli_proc.stdout)
    assert cli_ledger["totals"]["ocf_sum_yi"] == pytest.approx(200.0, abs=0.05)

    # 2) Compile dossier + ring
    mat_dir = tmp_path / "materials"
    mat_dir.mkdir()
    (mat_dir / "USCAP_2025_an.txt").write_text(
        "Item 1. Business Overview\nNote 8. Business Combinations: 2021 acquisition integrated well.\n"
        "Item 7. Capital Allocation: repurchases and dividends funded sustainably.\n",
        encoding="utf-8",
    )
    dossier = dossier_core.build_shared_dossier(bpath, manifest_path=mpath, materials_dir=mat_dir, period="FY2026Q3")
    out_dir = tmp_path / "compiled"
    out_dir.mkdir()
    dossier_path = out_dir / "dossier.json"
    dossier_path.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")

    c_proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "compile_ring.py"), "--bundle", str(bpath), "--dossier", str(dossier_path), "--out-dir", str(out_dir), "--period", "FY2026Q3", "--json"],
        capture_output=True,
        text=True,
    )
    assert c_proc.returncode == 0, c_proc.stderr

    summary = json.loads((out_dir / "precalc" / "3r_summary.json").read_text(encoding="utf-8"))
    cap = summary["outsiders_capital_allocation"]
    totals = cap["totals"]
    per_year = cap["per_year"]

    assert totals["debt_span"] == "2017–2025"
    assert totals["debt_start_yi"] == pytest.approx(40.0, abs=0.05)
    assert totals["debt_end_yi"] == pytest.approx(65.0, abs=0.05)
    assert totals["debt_delta_yi"] == pytest.approx(25.0, abs=0.05)
    assert totals["shareholder_return_sum_yi"] == pytest.approx(140.0, abs=0.05)
    assert totals["shareholder_return_to_fcf_pct"] == pytest.approx(77.8, abs=0.2)
    assert totals["net_external_financing_sum_yi"] == pytest.approx(55.0, abs=0.2)
    assert totals["acquisitions_paid_sum_yi"] == pytest.approx(80.0, abs=0.05)
    assert totals["net_debt_issued_sum_yi"] == pytest.approx(41.0, abs=0.05)
    assert "并购" in totals["funding_verdict"] and ("发债" in totals["funding_verdict"] or "举债" in totals["funding_verdict"])
    assert totals["sbc_sum_yi"] == pytest.approx(15.0, abs=0.05)
    assert totals["sbc_to_ocf_pct"] == pytest.approx(7.5, abs=0.2)
    assert totals["sbc_to_fcf_pct"] == pytest.approx(8.3, abs=0.2)
    assert totals["sbc_to_buyback_pct"] == pytest.approx(15.0, abs=0.2)
    assert totals["net_buyback_after_sbc_yi"] == pytest.approx(85.0, abs=0.05)
    assert totals["shares_span"] == "2017–2025"
    assert totals["shares_change_pct"] == pytest.approx(-10.0, abs=0.2)
    assert totals["weighted_shares_span"] == "2016–2025"
    assert totals["weighted_shares_change_pct"] == pytest.approx(-11.3, abs=0.2)
    assert "期末投入资本" in totals["roic_incl_gw_basis"] and "含商誉" in totals["roic_incl_gw_basis"]
    assert totals["roic_incl_gw_median_pct"] is not None
    assert totals["roic_incl_gw_latest_pct"] is not None

    ma_years = {ev["year"]: ev for ev in totals["major_ma_events"]}
    assert {2017, 2021} <= set(ma_years), f"expected 2017 and 2021 in major_ma_events, got {ma_years}"
    assert ma_years[2021]["roic_pre_avg_pct"] is not None
    assert ma_years[2021]["roic_post_avg_pct"] is not None

    assert per_year["2021"]["sbc_yi"] == pytest.approx(1.5, abs=0.01)
    assert per_year["2021"]["net_external_financing_yi"] is not None
    assert per_year["2021"]["roic_incl_gw_pct"] is not None
    assert per_year["2021"]["acquisitions_paid_yi"] == pytest.approx(45.0, abs=0.05)
    assert per_year["2021"]["net_debt_issued_yi"] == pytest.approx(25.0, abs=0.05)

    # 3) Hydrate report citing 10y cumulative OCF/CapEx/FCF directly (even without '十年' in that clause)
    j_full = tmp_path / "j_full.md"
    j_full.write_text(
        """<!-- BLOCK: meta -->
```json
{"tier_label": "优秀", "headline": "十年内生造血与资本配置纪律清晰。", "pricing_grade": "B 级（结构升级型）"}
```
<!-- BLOCK: valuation_params -->
```json
{"owner_earnings_base": 24.0, "g1": [0.05, 0.08, 0.11], "g2": 0.03, "risk_tier": "core", "rf": 0.04, "certainty": "normal", "payout": 0.60, "base_reason": "常态化股东盈余 24.0 亿 USD。"}
```
<!-- BLOCK: summary_table_rows -->
| 1. 存在性（B1） | 核心需求稳态 | ✅ | 十年营收平滑向上 | H1（2026–2027 年） |
| 2. 独占与提价（B2/B3） | 壁垒稳固与 B 级提价权 | ✅ | 毛利率稳定，销售及管理费用可控 | H2（年度监测） |
| 3. 含金量与回报（B4/B5） | 高净现比与含商誉回报稳健 | ✅ | 累计自由现金流充沛 | H3（2027 年） |
| 4. Right People（P1/P2） | 十年五方向配置清晰 | ✅ | 2016–2025 累计分红 40 亿 USD、回购 100 亿 USD | H4（年度股东会） |
<!-- BLOCK: business -->
- **M0 赚钱机制**：向客户收费提供高粘性数据服务（✅）。
- **B1 需求长青与抹掉测试**：十年需求连续增长，无法由对手短期替代（✅）。
- **B2 护城河战史与鱼塘份额**：长期整合核心资产筑高壁垒 [1]（✅）。
<!-- BLOCK: pricing_power -->
- **B3 提价权（危机压力测试）**：**B 级（结构升级型）**。毛利率与毛销差保持稳健（✅）。
<!-- BLOCK: moat_and_roic -->
- **B4–B5 含金量与复利引擎**：累计经营现金流 200.00 亿 USD，资本开支 20.00 亿 USD，自由现金流 180.00 亿 USD，无杠杆回报高于 15%（✅）。
- **B6 侵蚀因子**：跟踪商誉整合与负债到期节奏（⚠️）。
<!-- BLOCK: people -->
- **P1 十年资本配置能力（《商界局外人》五方向长周期评价）**：2016–2025 年累计经营现金流 200.00 亿 USD，资本开支仅 20.00 亿 USD，累计自由现金流 180.00 亿 USD；累计现金分红 40.00 亿 USD、股票回购 100.00 亿 USD（合计占自由现金流 77.8%），日常股东回报全额由内生现金覆盖，仅 2017 与 2021 年大额并购（累计 80.00 亿 USD）通过发债补足缺口；2017–2025 年总股本净缩减 10.0%，累计股权激励费用（SBC）15.00 亿 USD 仅占经营现金流 7.5%；2021 年重大并购后含商誉投入资本回报率（ROIC）维持稳定 [1]（✅）。
- **P2 诚信、战略漂移与坦诚认错**：3–5 年战略承诺兑现度良好，本地材料窗口边界仅覆盖近两年年报，未见关联掏空红旗，能安心持有 5 年（✅）。
<!-- BLOCK: price_narrative -->
理想买入区间 **{{dcf.buy_zone}}**（中性 {{dcf.neutral_ps}}，悲观 {{dcf.pess_ps}}，乐观 {{dcf.opt_ps}}），现价隐含十年增速 **{{dcf.implied_g_10y}}**；红线/逻辑坏/极端高估 **{{dcf.sell_extreme}}**。
<!-- BLOCK: falsify_rows -->
| H1 | 毛利率 | 连续 2 年低于 32% | FY2026–FY2027 年报 | 红线卖出 |
| H2 | 毛销差与费率 | 毛销差跌破 25% | FY2027 年报 | 降仓复核 |
| H3 | 净现比与商誉 | 净现比连续 2 年低于 0.70 或发生大额商誉减值 | FY2027 年报 | 联动排雷 |
""",
        encoding="utf-8",
    )
    out_md = tmp_path / "r_uscap.md"
    h_proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dossier_path), "--judgment", str(j_full), "--out", str(out_md), "--mode", "local", "--run-lint", "--json"],
        capture_output=True,
        text=True,
    )
    assert h_proc.returncode == 0, f"stderr={h_proc.stderr}\nstdout={h_proc.stdout}"
    h_res = json.loads(h_proc.stdout)
    assert h_res["ok"] is True, h_res
    assert h_res["grounding"]["ok"] is True, h_res["grounding"]
    assert h_res["failed_codes"] == [], h_res["failed_codes"]
    assert h_res["warn_codes"] == [], h_res["warn_codes"]

    rep_txt = out_md.read_text(encoding="utf-8")
    assert "累计 / 变动" in rep_txt
    assert "经营现金流（OCF）" in rep_txt
    assert "股权激励费用（SBC）" in rep_txt
    assert "净发债额" in rep_txt or "净外部融资代理" in rep_txt
    assert "含商誉全投入资本回报率（ROIC）" in rep_txt
    assert "期末投入资本" in rep_txt
    assert "资本配置汇总" in rep_txt


def test_3r_compile_real_fx_payout_fresher_shares_peers_and_no_hardcoded_defaults(tmp_path: Path) -> None:
    dossier_core_dir = SKILL_DIR.parent / "invest-shared" / "scripts"
    if str(dossier_core_dir) not in sys.path:
        sys.path.insert(0, str(dossier_core_dir))
    import dossier_core

    bundle = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    bundle["meta"]["market"] = "hk"
    bundle["meta"]["currency"] = "CNY"
    bundle["meta"]["quote_currency"] = "HKD"
    bundle["meta"].pop("fx_rate", None)
    bundle["meta"].pop("fx_direct", None)
    bundle["meta"]["data_through"] = "FY2026Q3"
    bundle["market_series"]["pe_ttm"]["note"] = "行情币种 HKD 折算报表币种 CNY：汇率 HKD/CNY=0.8565（日期 2026-12-11）"

    # Trim total_shares to end at FY2025 (91.20 亿股 in shares_mn) while H1 filing has fresher 90.9223 亿股
    ts_vals = bundle["fields"]["total_shares"]["values"]
    for pk in list(ts_vals):
        if "2026" in pk:
            ts_vals.pop(pk)
    ts_vals["FY2025"] = {"value": 9120.0, "period_end": "2025-12-31"}

    # Set distinct 3Y dividends + buybacks vs net profit => 0.60 payout (values in CNY_mn)
    for yr in (2023, 2024, 2025):
        pk = f"FY{yr}"
        bundle["fields"]["parent_net_profit"]["values"][pk] = {"value": 10000.0, "period_end": f"{yr}-12-31"}
        bundle["fields"]["dividends_paid"]["values"][pk] = {"value": -2000.0, "period_end": f"{yr}-12-31"}
        bundle["fields"].setdefault("buyback_paid", {"unit": "CNY_mn", "cumulative": True, "values": {}})["values"][pk] = {
            "value": -4000.0,
            "period_end": f"{yr}-12-31",
        }
    bundle["fields"]["parent_net_profit"]["values"]["FY2025Q3"] = {"value": 8000.0, "period_end": "2025-09-30"}
    bundle["fields"]["parent_net_profit"]["values"]["FY2026Q3"] = {"value": 9500.0, "period_end": "2026-09-30"}

    bpath = tmp_path / "hk_pe_note.json"
    bpath.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")

    # Peer bundle so peer_summaries gets populated
    peer_b = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    peer_b["meta"]["company"] = "网易"
    peer_b["meta"]["code"] = "09999.HK"
    peer_p = tmp_path / "peer_ntes.json"
    peer_p.write_text(json.dumps(peer_b, ensure_ascii=False), encoding="utf-8")

    mat_dir = tmp_path / "materials"
    mat_dir.mkdir()
    (mat_dir / "00700_comp_2026_h1_zh.txt").write_text(
        "已發行股份總數為 9,092,234,841股。\n",
        encoding="utf-8",
    )

    dossier = dossier_core.build_shared_dossier(
        bpath,
        materials_dir=mat_dir,
        period="FY2026Q3",
        peer_paths=[peer_p],
    )
    out_dir = tmp_path / "compiled"
    out_dir.mkdir()
    dpath = out_dir / "dossier.json"
    dpath.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")

    proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "compile_ring.py"),
            "--bundle",
            str(bpath),
            "--dossier",
            str(dpath),
            "--out-dir",
            str(out_dir),
            "--period",
            "FY2026Q3",
            "--json",
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    summary = json.loads((out_dir / "precalc" / "3r_summary.json").read_text(encoding="utf-8"))
    brief = (out_dir / "brief_3r.md").read_text(encoding="utf-8")
    check_txt = (out_dir / "precalc" / "3r_check.txt").read_text(encoding="utf-8")

    assert summary["fx_rate"] == pytest.approx(0.8565, abs=1e-4)
    assert summary["shares_yi"] == pytest.approx(90.9223, abs=1e-3)
    assert summary["default_payout"] == pytest.approx(0.60, abs=0.02)
    assert summary["ttm_parent_np_yi"] == pytest.approx(115.0, abs=0.1)
    assert '"fx": 0.92' not in brief
    assert '"payout": 0.45' not in brief
    assert '"owner_earnings_base": 18.0' not in brief
    assert "0.8565" in brief
    assert "网易" in brief
    assert "拒绝" not in check_txt and "末/代)市值:" in check_txt

    # Dual-currency bundle with NO FX anywhere must yield None & never inject 0.92
    no_fx_bundle = json.loads(bpath.read_text(encoding="utf-8"))
    no_fx_bundle["market_series"]["pe_ttm"].pop("note", None)
    no_fx_path = tmp_path / "hk_nofx.json"
    no_fx_path.write_text(json.dumps(no_fx_bundle, ensure_ascii=False), encoding="utf-8")
    out_nofx = tmp_path / "compiled_nofx"
    out_nofx.mkdir()
    d_nofx = dossier_core.build_shared_dossier(no_fx_path, materials_dir=mat_dir, period="FY2026Q3")
    dp_nofx = out_nofx / "dossier.json"
    dp_nofx.write_text(json.dumps(d_nofx, ensure_ascii=False), encoding="utf-8")
    subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "compile_ring.py"), "--bundle", str(no_fx_path), "--dossier", str(dp_nofx), "--out-dir", str(out_nofx), "--period", "FY2026Q3"],
        check=True,
        capture_output=True,
        text=True,
    )
    sum_nofx = json.loads((out_nofx / "precalc" / "3r_summary.json").read_text(encoding="utf-8"))
    brief_nofx = (out_nofx / "brief_3r.md").read_text(encoding="utf-8")
    assert sum_nofx["fx_rate"] is None
    assert '"fx": 0.92' not in brief_nofx


def test_3r_hydrate_renders_peer_table_fallback_base_and_charts(tmp_path: Path) -> None:
    precalc_dir = tmp_path / "precalc"
    precalc_dir.mkdir()
    dossier = {
        "meta": {"company": "腾讯控股", "code": "00700.HK", "market": "hk", "currency": "CNY", "quote_currency": "HKD", "period": "FY2026Q3", "as_of": "2026-12-11"},
        "peer_summaries": [
            {"company": "网易", "period": "FY2025", "revenue_yoy": 0.08, "gross_margin": 0.62, "operating_margin": 0.30, "roe": 0.24, "ocf_to_np": 1.15, "capex_to_rev": 0.03},
        ],
        "evidence_registry": [{"ref_num": 1, "level": "L1", "file": "00700_2025_an.txt", "line_start": 10, "line_end": 20, "section": "分段", "category": "segments", "summary": "分部", "excerpt": "增值服务稳健"}],
        "ground_truth_pool": {"revenue": [7000.0, 2000.0], "parent_net_profit": [2248.42, 2300.0], "ocf": [3030.5], "capex": [1128.8], "fcf": [1901.7], "gross_margin": [55.0]},
        "transcript_meta": {"status": "missing"},
    }
    dpath = tmp_path / "dossier.json"
    dpath.write_text(json.dumps(dossier, ensure_ascii=False), encoding="utf-8")

    summary = {
        "company": "腾讯控股",
        "code": "00700.HK",
        "market": "hk",
        "currency": "CNY",
        "quote_currency": "HKD",
        "fx_rate": 0.8565,
        "amount_unit": "亿 CNY",
        "period": "FY2026Q3",
        "as_of": "2026-12-11",
        "years": [2025, 2024, 2023, 2022, 2021],
        "ten_year_metrics": {
            "2025": {"revenue_yi": 7000.0, "parent_np_yi": 2248.42, "ocf_yi": 3030.5, "capex_yi": 1128.8, "gross_margin_pct": 55.0, "gross_sell_spread_pct": 48.0, "roe_pct": 22.0, "ocf_to_np": 1.35},
            "2024": {"revenue_yi": 6600.0, "parent_np_yi": 1940.73, "ocf_yi": 2585.2, "capex_yi": 893.2, "gross_margin_pct": 53.0, "gross_sell_spread_pct": 46.0, "roe_pct": 21.0, "ocf_to_np": 1.33},
            "2023": {"revenue_yi": 6090.0, "parent_np_yi": 1152.16, "ocf_yi": 2219.6, "capex_yi": 470.5, "gross_margin_pct": 48.0, "gross_sell_spread_pct": 42.0, "roe_pct": 14.0, "ocf_to_np": 1.93},
            "2022": {"revenue_yi": 5545.0, "parent_np_yi": 1882.43, "ocf_yi": 1460.9, "capex_yi": 503.2, "gross_margin_pct": 43.0, "gross_sell_spread_pct": 38.0, "roe_pct": 26.0, "ocf_to_np": 0.78},
            "2021": {"revenue_yi": 5601.0, "parent_np_yi": 2248.22, "ocf_yi": 1751.9, "capex_yi": 767.6, "gross_margin_pct": 44.0, "gross_sell_spread_pct": 37.0, "roe_pct": 28.0, "ocf_to_np": 0.78},
        },
        "outsiders_capital_allocation": {
            "years": [2025, 2024],
            "per_year": {
                "2025": {"ocf_yi": 3030.5, "capex_yi": 1128.8, "fcf_yi": 1901.7, "non_capex_cfi_yi": -200.0, "goodwill_yi": 1537.9, "dividends_yi": 375.4, "buyback_yi": 733.1, "net_external_financing_yi": 0.0, "shares_yi": 91.2, "total_debt_yi": 3500.0, "roic_incl_gw_pct": 18.5},
                "2024": {"ocf_yi": 2585.2, "capex_yi": 893.2, "fcf_yi": 1692.0, "non_capex_cfi_yi": -150.0, "goodwill_yi": 1500.0, "dividends_yi": 288.6, "buyback_yi": 1023.3, "net_external_financing_yi": 0.0, "shares_yi": 92.2, "total_debt_yi": 3400.0, "roic_incl_gw_pct": 17.5},
            },
            "totals": {"span_years": "2024–2025", "ocf_sum_yi": 5615.7, "capex_sum_yi": 2022.0, "fcf_sum_yi": 3593.7, "div_sum_yi": 664.0, "bb_sum_yi": 1756.4, "shareholder_return_sum_yi": 2420.4, "shareholder_return_to_fcf_pct": 67.3},
        },
        "suggested_owner_earnings_base": 2300.0,
        "latest_fy": "2025",
        "latest_fy_metrics": {"revenue_yi": 7000.0, "parent_np_yi": 2248.42},
        "latest_close": 500.0,
        "shares_yi": 90.9223,
    }
    (precalc_dir / "3r_summary.json").write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")

    j_path = tmp_path / "j.md"
    j_path.write_text(
        """<!-- BLOCK: meta -->
```json
{"tier_label": "合格（标准配置）", "headline": "竞争壁垒与回报均稳健。", "pricing_grade": "B 级（结构升级型）"}
```
<!-- BLOCK: valuation_params -->
```json
{"g1": [0.06, 0.09, 0.12], "g2": 0.03, "risk_tier": "core", "rf": 0.02, "certainty": "normal", "payout": 0.58, "base_reason": "常态化股东盈余参考近四季度滚动利润。"}
```
<!-- BLOCK: summary_table_rows -->
| 1. 存在性（B1） | 高粘性生态 | ✅ | 营业收入 7000.00 亿 CNY | H1（2026–2027 年） |
| 2. 独占与提价（B2/B3） | 壁垒稳固 | ✅ | 毛利率 55.0% 提升 | H2（年度监测） |
| 3. 含金量与回报（B4/B5） | 高现金转化 | ✅ | 净现比 1.35 | H3（2027 年） |
| 4. Right People（P1/P2） | 大额分红回购 | ✅ | 累计自由现金流 3593.7 亿 CNY | H4（年度股东会） |
<!-- BLOCK: business -->
- **M0 赚钱机制**：向用户提供数字内容与企业服务（✅）。
- **B1 需求长青与抹掉测试**：高频刚需无法无缝替代（✅）。
- **B2 护城河战史与鱼塘份额**：鱼塘份额稳居前列 [1]（✅）。
<!-- BLOCK: pricing_power -->
- **B3 提价权（危机压力测试）**：**B 级（结构升级型）**。毛利率提升至 55.0%，毛销差达 48.0%（✅）。
<!-- BLOCK: moat_and_roic -->
- **B4–B5 含金量与复利引擎**：经营现金流（OCF）3030.5 亿 CNY，资本开支（CapEx）1128.8 亿 CNY，自由现金流（FCF）1901.7 亿 CNY，投入资本回报率（ROIC）超 15%（✅）。
- **B6 侵蚀因子**：关注算力投入回收期与竞争格局变化（⚠️）。
<!-- BLOCK: people -->
- **P1 十年资本配置能力（《商界局外人》五方向长周期评价）**：2024–2025 年累计经营现金流（OCF）5615.7 亿 CNY，资本开支（CapEx）2022.0 亿 CNY，自由现金流（FCF）3593.7 亿 CNY，分红 664.0 亿 CNY 与回购 1756.4 亿 CNY 合计占自由现金流 67.3%，总股本持续缩减（✅）。
- **P2 诚信与战略漂移**：承诺兑现度稳健，可安心持有（✅）。
<!-- BLOCK: price_narrative -->
理想买入区间 **{{dcf.buy_zone}}**（中性 {{dcf.neutral_ps}}，悲观 {{dcf.pess_ps}}，乐观 {{dcf.opt_ps}}），隐含十年增速 **{{dcf.implied_g_10y}}**；极端高估卖出线 **{{dcf.sell_extreme}}**。
<!-- BLOCK: falsify_rows -->
| H1 | 毛利率 | 连续 2 年低于 45% | FY2027 年报 | 红线卖出 |
| H2 | 毛销差 | 连续 2 年低于 38% | FY2027 年报 | 降仓复核 |
| H3 | 净现比 | 连续 2 年低于 0.70 | FY2027 年报 | 联动排雷 |
""",
        encoding="utf-8",
    )
    charts_dir = tmp_path / "charts"
    out_md = tmp_path / "r_peer.md"
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dpath), "--judgment", str(j_path), "--out", str(out_md), "--precalc-dir", str(precalc_dir), "--charts-dir", str(charts_dir), "--mode", "local", "--run-lint", "--json"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    res = json.loads(proc.stdout)
    assert res["ok"] is True, res
    md_text = out_md.read_text(encoding="utf-8")
    assert "网易" in md_text and "62.0%" in md_text
    assert "2300.00" in md_text
    assert (charts_dir / "charts.json").is_file()


def test_3r_select_qualitative_evidence_no_starvation_keeps_buyback_and_multiyear_candor() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("test_3r_compile_ring_mod", SCRIPTS_DIR / "compile_ring.py")
    assert spec is not None and spec.loader is not None
    cr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cr)

    body = "A" * 1050
    registry = [
        {"ref_num": 1, "category": "companion_returns", "section": "ret", "excerpt": f"ret {body}"},
        {"ref_num": 2, "category": "companion_db", "section": "db", "excerpt": f"db {body}"},
        {"ref_num": 3, "category": "strategy_candor", "section": "2026Q3", "excerpt": f"candor26 {body[:600]}"},
        {"ref_num": 4, "category": "strategy_candor", "section": "2025AN", "excerpt": f"candor25 {body[:600]}"},
        {"ref_num": 5, "category": "strategy_candor", "section": "2024AN", "excerpt": f"candor24 {body[:600]}"},
        {"ref_num": 6, "category": "strategy_candor", "section": "2023AN", "excerpt": f"candor23 {body[:600]}"},
        {"ref_num": 7, "category": "ma_divestiture", "section": "2026Q3", "excerpt": f"Note16 業務合併 {body[:500]}"},
        {"ref_num": 8, "category": "ma_divestiture", "section": "2025AN", "excerpt": f"ma25 {body[:800]}"},
        {"ref_num": 9, "category": "ma_divestiture", "section": "2024AN", "excerpt": f"ma24 {body[:500]}"},
        {"ref_num": 10, "category": "ma_divestiture", "section": "2023AN", "excerpt": f"ma23 {body[:800]}"},
        {"ref_num": 11, "category": "capital_allocation", "section": "Equity", "excerpt": f"股份回購及註銷 (27,010) {body[:900]}"},
        {"ref_num": 12, "category": "transcript_remarks", "section": "Remarks", "excerpt": f"remarks {body}"},
        {"ref_num": 13, "category": "transcript_qa", "section": "QA", "excerpt": f"qa {body}"},
        {"ref_num": 14, "category": "transcript_prior", "section": "Prior", "excerpt": f"prior {body}"},
        {"ref_num": 15, "category": "expense_nature", "section": "Exp", "excerpt": f"exp {body}"},
    ]
    chosen = cr._select_qualitative_evidence(registry, budget_chars=12500)
    refs = {e["ref_num"] for e in chosen}
    assert 11 in refs  # 27,010 buyback preserved
    assert {3, 4} <= refs  # at least 2 years of strategy_candor preserved
    assert {7, 12, 13, 14} <= refs  # Note 16 M&A + Q3/prior transcripts preserved


def test_3r_stale_shares_guard_charts_no_zero_fill_and_goodwill_period(tmp_path: Path) -> None:
    import importlib.util

    cr_spec = importlib.util.spec_from_file_location("test_3r_cr_fix", SCRIPTS_DIR / "compile_ring.py")
    assert cr_spec is not None and cr_spec.loader is not None
    cr = importlib.util.module_from_spec(cr_spec)
    cr_spec.loader.exec_module(cr)

    hr_spec = importlib.util.spec_from_file_location("test_3r_hr_fix", SCRIPTS_DIR / "hydrate_ring.py")
    assert hr_spec is not None and hr_spec.loader is not None
    hr = importlib.util.module_from_spec(hr_spec)
    hr_spec.loader.exec_module(hr)

    # 1) Stale comp_2024_an.txt shares must NOT overwrite newer FY2025 bundle shares when eff_period == FY2026Q3
    bundle = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    bundle["meta"] = dict(bundle["meta"], market="hk", currency="CNY", data_through="FY2026Q3")
    bundle["fields"]["total_shares"] = {
        "unit": "shares",
        "cumulative": False,
        "values": {"FY2025": {"value": 91.0e8, "period_end": "2025-12-31"}},
    }
    dossier_stale = {
        "meta": {"company": "腾讯控股", "code": "00700.HK", "market": "hk", "currency": "CNY", "period": "FY2026Q3"},
        "issues": [],
        "filing_supplemental": {
            "latest_shares_yi": 95.0,
            "goodwill_yi": 168.78,
            "goodwill_period": "FY2025",
            "sources": {"latest_shares_yi": {"file": "00700_comp_2024_an.txt", "line": 12}},
        },
        "evidence_registry": [
            {"ref_num": 1, "level": "L1", "category": "strategy_candor", "file": "2025_an.txt", "line_start": 1, "line_end": 10, "section": "MD&A", "summary": "MD&A", "excerpt": "AI 投入稳步推进"},
        ],
    }
    assert cr._resolve_shares_yi(bundle, dossier_stale, "FY2026Q3") == pytest.approx(91.0, abs=0.001)

    dossier_newer = json.loads(json.dumps(dossier_stale))
    dossier_newer["filing_supplemental"]["latest_shares_yi"] = 90.2
    dossier_newer["filing_supplemental"]["sources"]["latest_shares_yi"]["file"] = "00700_comp_2026_q3.txt"
    assert cr._resolve_shares_yi(bundle, dossier_newer, "FY2026Q3") == pytest.approx(90.2, abs=0.001)

    bpath = tmp_path / "b.json"
    bpath.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    dpath = tmp_path / "d.json"
    dpath.write_text(json.dumps(dossier_newer, ensure_ascii=False), encoding="utf-8")
    out_dir = tmp_path / "compiled"
    c_res = cr.compile_ring(bundle_path=bpath, dossier_path=dpath, out_dir=out_dir, period="FY2026Q3")
    assert c_res["ok"] is True
    brief = Path(c_res["brief_path"]).read_text(encoding="utf-8")
    assert "FY2025末账面商誉 168.78" in brief

    # 2) Sparse ten_year_metrics must keep None in line charts (no 0.0 zero-fill) & exclude None years from bar charts
    summary = {
        "company": "测试公司",
        "code": "00700.HK",
        "amount_unit": "亿元",
        "years": ["2023", "2022", "2021"],
        "ten_year_metrics": {
            "2023": {"roe_pct": 22.0, "gross_margin_pct": 52.0, "gross_sell_spread_pct": 44.0, "parent_np_yi": 180.0, "ocf_yi": 220.0, "capex_yi": 45.0},
            "2022": {"roe_pct": 19.5, "gross_margin_pct": 49.0, "gross_sell_spread_pct": 41.0, "parent_np_yi": 150.0, "ocf_yi": 190.0, "capex_yi": 35.0},
            "2021": {},
        },
    }
    charts_dir = tmp_path / "charts_sparse"
    ch_res = hr._render_charts_if_requested(charts_dir, summary)
    assert ch_res["status"] == "ok", ch_res
    assert set(ch_res["files"]) >= {"chart_roe.png", "chart_gm.png", "chart_cash.png", "chart_capex.png"}
    spec_map = {c["file"]: c for c in json.loads((charts_dir / "charts.json").read_text(encoding="utf-8"))["charts"]}
    assert spec_map["chart_roe.png"]["series"][0]["values"] == [None, 19.5, 22.0]
    assert spec_map["chart_gm.png"]["series"][0]["values"] == [None, 49.0, 52.0]
    assert spec_map["chart_gm.png"]["series"][1]["values"] == [None, 41.0, 44.0]
    assert spec_map["chart_cash.png"]["x"] == ["2022", "2023"]
    assert spec_map["chart_capex.png"]["x"] == ["2022", "2023"]

    # Also verify single-series OCF bar fallback when parent_np_yi is absent across all years
    summary_ocf_only = {
        "company": "测试公司",
        "code": "00700.HK",
        "amount_unit": "亿元",
        "years": ["2023", "2022", "2021"],
        "ten_year_metrics": {
            "2023": {"ocf_yi": 220.0},
            "2022": {"ocf_yi": 190.0},
            "2021": {},
        },
    }
    charts_dir2 = tmp_path / "charts_ocf_only"
    ch_res2 = hr._render_charts_if_requested(charts_dir2, summary_ocf_only)
    assert ch_res2["status"] == "ok", ch_res2
    spec_map2 = {c["file"]: c for c in json.loads((charts_dir2 / "charts.json").read_text(encoding="utf-8"))["charts"]}
    assert spec_map2["chart_cash.png"]["kind"] == "bar"
    assert spec_map2["chart_cash.png"]["x"] == ["2022", "2023"]
    assert spec_map2["chart_cash.png"]["y"] == [190.0, 220.0]


def test_3r_b2_blueprint_prior_moat_anchor_and_web_evidence_hydration(tmp_path: Path) -> None:
    import importlib.util

    cr_spec = importlib.util.spec_from_file_location("test_3r_cr_web", SCRIPTS_DIR / "compile_ring.py")
    assert cr_spec is not None and cr_spec.loader is not None
    cr = importlib.util.module_from_spec(cr_spec)
    cr_spec.loader.exec_module(cr)

    # 1) prior_moat_anchor prioritized at 0 in _select_qualitative_evidence
    registry = [
        {"ref_num": 1, "level": "L1.5", "category": "prior_moat_anchor", "file": "prior_moat_anchor.md", "line_start": 1, "line_end": 12, "section": "B2 历史战史锚点", "summary": "历史战史", "excerpt": "受攻史：米聊与多闪未击穿社交关系链。"},
        {"ref_num": 2, "level": "L1", "category": "strategy_candor", "file": "2025_an.txt", "line_start": 1, "line_end": 10, "section": "MD&A", "summary": "MD&A", "excerpt": "主业稳健"},
    ]
    sel = cr._select_qualitative_evidence(registry, budget_chars=4000)
    assert sel[0]["category"] == "prior_moat_anchor"

    # 2) Compile brief contains detective web protocol & upgraded B2 blueprint
    bundle = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    bpath = tmp_path / "b.json"
    bpath.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    dossier = {
        "schema_version": "1.0",
        "meta": {"company": bundle["meta"]["company"], "code": bundle["meta"]["code"], "market": "cn", "currency": "CNY", "period": bundle["meta"]["data_through"]},
        "issues": [],
        "evidence_registry": registry,
    }
    dpath = tmp_path / "d.json"
    dpath.write_text(json.dumps(dossier, ensure_ascii=False), encoding="utf-8")
    out_dir = tmp_path / "compiled"
    c_res = cr.compile_ring(bundle_path=bpath, dossier_path=dpath, out_dir=out_dir, period=bundle["meta"]["data_through"])
    assert c_res["ok"] is True
    brief = Path(c_res["brief_path"]).read_text(encoding="utf-8")
    assert "google:search" in brief and "受攻史与侵略者经济账" in brief and "<!-- BLOCK: web_evidence -->" in brief

    # 3) Hydrate with [W1] peer comparison passes grounding & renders appendix table; missing [W9] fails WEB_EVIDENCE_UNGROUNDED
    j_ok = tmp_path / "j_ok.md"
    j_ok.write_text(
        """<!-- BLOCK: meta -->
```json
{"tier_label": "合格（标准配置）", "headline": "竞争壁垒稳固且长期资本配置清晰。", "pricing_grade": "B 级（结构升级型）"}
```
<!-- BLOCK: valuation_params -->
```json
{"owner_earnings_base": 20.0, "g1": [0.05, 0.08, 0.11], "g2": 0.03, "risk_tier": "core", "rf": 0.02, "certainty": "normal", "payout": 0.50, "base_reason": "常态化扣非基数。"}
```
<!-- BLOCK: summary_table_rows -->
| 1. 存在性（B1） | 需求稳固 | ✅ | 十年营收平滑向上 | H1（2027 年） |
| 2. 独占与提价（B2/B3） | 双向战史验证与 B 级提价权 | ✅ | 毛利率与毛销差稳健 [1][W1] | H2（2027 年） |
| 3. 含金量与回报（B4/B5） | 高净现比 | ✅ | 自由现金流稳健 | H3（2027 年） |
| 4. Right People（P1/P2） | 十年分红回购清晰 | ✅ | 十年持续现金回报 | H4（年度股东会） |
<!-- BLOCK: business -->
- **M0 赚钱机制**：向客户提供高粘性产品与服务（✅）。
- **B1 需求长青与抹掉测试**：十年需求连续增长，无法无缝替代（✅）。
- **B2 护城河战史与鱼塘份额**：受攻史与侵略者经济账显示外部补贴进攻未击穿主业 [1]；出击史显示核心能力聚焦主业；同行龙头同季资本开支 504.77 亿元且毛利率 39.5% [W1]，反证核查未见系统性份额流失 [W1]（✅）。
<!-- BLOCK: pricing_power -->
- **B3 提价权（危机压力测试）**：**B 级**。毛利率与毛销差稳定（✅）。
<!-- BLOCK: moat_and_roic -->
- **B4–B5 含金量与复利引擎**：十年净现比与资本回报稳健（✅）。
- **B6 侵蚀因子**：关注行业竞争与资本开支节奏（⚠️）。
<!-- BLOCK: people -->
- **P1 十年资本配置能力**：2016–2025 年累计经营现金流（OCF）充沛、分红与回购稳定且无高溢价跨界并购（✅）。
- **P2 诚信与战略漂移**：历史承诺兑现度稳健，可安心持有 5 年（✅）。
<!-- BLOCK: price_narrative -->
理想买入区间 **{{dcf.buy_zone}}**（中性 {{dcf.neutral_ps}}，悲观 {{dcf.pess_ps}}，乐观 {{dcf.opt_ps}}），现价隐含十年增速 **{{dcf.implied_g_10y}}**；极端高估卖出线 **{{dcf.sell_extreme}}**。
<!-- BLOCK: falsify_rows -->
| H1 | 毛利率 | 连续 2 年低于 30% | FY2027 年报 | 红线卖出 |
| H2 | 毛销差 | 跌破 20% | FY2027 年报 | 降仓复核 |
| H3 | 净现比 | 连续 2 年低于 0.70 | FY2027 年报 | 联动排雷 |
<!-- BLOCK: web_evidence -->
| W1 | 竞品与反证 | 2026 年 11 月 19 日同行龙头公告资本开支 504.77 亿元、毛利率 39.5% | https://example.com/peer-2026q3.pdf | L1-竞品 |
""",
        encoding="utf-8",
    )
    out_md = tmp_path / "r_web.md"
    hp = subprocess.run(
        [sys.executable, "-B", str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dpath), "--judgment", str(j_ok), "--out", str(out_md), "--precalc-dir", str(out_dir / "precalc"), "--mode", "local", "--json"],
        capture_output=True,
        text=True,
    )
    assert hp.returncode == 0, hp.stderr + hp.stdout
    h_res = json.loads(hp.stdout)
    assert h_res["ok"] is True, h_res
    assert h_res["web_evidence"]["ok"] is True and h_res["web_evidence"]["cited_ids"] == ["W1"]
    md_out = out_md.read_text(encoding="utf-8")
    assert "外部联网与竞品核查索引" in md_out and "https://example.com/peer-2026q3.pdf" in md_out

    # Unregistered [W9] must trigger WEB_EVIDENCE_UNGROUNDED
    j_bad = tmp_path / "j_bad.md"
    j_bad.write_text(j_ok.read_text(encoding="utf-8").replace("[W1]", "[W9]"), encoding="utf-8")
    hp_bad = subprocess.run(
        [sys.executable, "-B", str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dpath), "--judgment", str(j_bad), "--out", str(tmp_path / "r_bad.md"), "--precalc-dir", str(out_dir / "precalc"), "--mode", "local", "--json"],
        capture_output=True,
        text=True,
    )
    h_bad = json.loads(hp_bad.stdout)
    assert h_bad["ok"] is False and "WEB_EVIDENCE_UNGROUNDED" in h_bad["failed_codes"]


def test_3r_mobile_readability_heading_blueprint_giant_bullet_and_q2_anti_bypass(tmp_path: Path) -> None:
    import importlib.util

    dossier_core_dir = SKILL_DIR.parent / "invest-shared" / "scripts"
    if str(dossier_core_dir) not in sys.path:
        sys.path.insert(0, str(dossier_core_dir))
    import dossier_core

    bundle = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    bpath = tmp_path / "b_mob.json"
    bpath.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    mat = tmp_path / "mat"
    mat.mkdir()
    dossier = dossier_core.build_shared_dossier(bpath, materials_dir=mat, period=bundle["meta"]["data_through"])
    dpath = tmp_path / "dossier.json"
    dpath.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")

    out_dir = tmp_path / "compiled"
    spec = importlib.util.spec_from_file_location("test_3r_compile_mob", SCRIPTS_DIR / "compile_ring.py")
    assert spec is not None and spec.loader is not None
    cr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cr)
    c_res = cr.compile_ring(bundle_path=bpath, dossier_path=dpath, out_dir=out_dir, period=bundle["meta"]["data_through"])
    assert c_res["ok"] is True
    brief_txt = Path(c_res["brief_path"]).read_text(encoding="utf-8")
    assert "### M0 赚钱机制" in brief_txt and "移动端友好排版" in brief_txt

    # 1) Legacy giant 400-char single-line bullet & heading-style blueprint both hydrate cleanly with 0 FAIL / 0 WARN
    j_giant = tmp_path / "j_giant.md"
    j_giant.write_text(
        """<!-- BLOCK: meta -->
```json
{"tier_label": "合格（标准配置）", "headline": "长期现金流与资本配置纪律清晰。", "pricing_grade": "B 级"}
```
<!-- BLOCK: valuation_params -->
```json
{"g1": [0.05, 0.08, 0.11], "g2": 0.03, "risk_tier": "core", "rf": 0.02, "certainty": "normal", "payout": 0.45, "base_reason": "常态化扣非盈余基数。"}
```
<!-- BLOCK: summary_table_rows -->
| 1. 存在性（B1） | 需求稳固 | ✅ | 十年营收延续增长 | H1（2027 年） |
| 2. 独占与提价（B2/B3） | 壁垒稳固与 B 级提价权 | ✅ | 毛利率与毛销差稳健 | H2（2027 年） |
| 3. 含金量与回报（B4/B5） | 高现金转化 | ✅ | 十年净现比达标 | H3（2027 年） |
| 4. Right People（P1/P2） | 十年分红与回购稳定 | ✅ | 持续分红与回购 | H4（年度股东会） |
<!-- BLOCK: business -->
- **M0 赚钱机制**：公司以高粘性主业和全国性渠道网络为核心变现底座，2026Q3 集团实现持续增长并维持高毛利结构 [1]：其一为主力核心产品持续提供稳定收入来源和高质量经营现金流贡献；其二为政企与企业客户提供高毛利增值服务与年度订阅支持；其三通过多年积累的线下终端网络与软件生态形成高客户沉淀与自然复购。
- **B1 需求长青与抹掉测试**：底层需求稳固且竞争对手难以在十年周期内无缝替代 [1]。
- **B2 护城河战史与鱼塘份额**：经历两轮价格战后主业盈利维持稳定，空头提出两点质疑：① **成本周期波动**：短期原材料涨价可能压制毛利率 [W1]；② **竞争加剧**：新兴区域竞争对手发起补贴促销 [W1]。**实证回应**：首先，公司通过高端产品结构升级与成本优化已平稳对冲上游材料涨价影响；其次，主要竞争对手投入不足一年便因单位经济持续亏损收窄补贴规模；再次，核心大客户留存率持续保持高位水平 [1]。
<!-- BLOCK: pricing_power -->
### B3 提价权（危机压力测试）

**B 级（结构升级型）**。

- **定量检验**：十年毛利率稳定且毛销差同步提升，不存在用高销售费用换增长的假象。
<!-- BLOCK: moat_and_roic -->
### B4–B5 含金量与复利引擎

十年自由现金流转化稳健，投入资本回报长期达标 [1]。

### B6 侵蚀因子

关注下游需求阶段性波动与行业价格竞争节奏（⚠️）。
<!-- BLOCK: people -->
### P1 十年资本配置能力（《商界局外人》五方向长周期评价）

2016–2025 年累计经营现金流（OCF）充沛，分红与回购合计占比稳健，资本配置以股东长期回报为主，并维持低杠杆债务结构（✅）。

### P2 诚信与战略漂移

历史战略承诺兑现度高，可安心持有五年（✅）。
<!-- BLOCK: price_narrative -->
理想买入区间 **{{dcf.buy_zone}}**（中性 {{dcf.neutral_ps}}，悲观 {{dcf.pess_ps}}，乐观 {{dcf.opt_ps}}），现价隐含十年增速 **{{dcf.implied_g_10y}}**；极端高估卖出线 **{{dcf.sell_extreme}}**。
<!-- BLOCK: falsify_rows -->
| H1 | 毛利率 | 连续 2 年低于 30% | FY2027 年报 | 红线卖出 |
| H2 | 毛销差 | 跌破 20% | FY2027 年报 | 降仓复核 |
| H3 | 净现比 | 连续 2 年低于 0.70 | FY2027 年报 | 联动排雷 |
<!-- BLOCK: web_evidence -->
| W1 | 竞争核查 | 2026 年 11 月 19 日同业财报显示行业定价秩序稳定 | https://example.com/peer.pdf | L1-竞品 |
""",
        encoding="utf-8",
    )
    out_md = tmp_path / "r_mobile.md"
    hp = subprocess.run(
        [sys.executable, "-B", str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dpath), "--judgment", str(j_giant), "--out", str(out_md), "--precalc-dir", str(out_dir / "precalc"), "--mode", "local", "--run-lint", "--json"],
        capture_output=True,
        text=True,
    )
    assert hp.returncode == 0, hp.stderr + hp.stdout
    h_res = json.loads(hp.stdout)
    assert h_res["ok"] is True and h_res["failed_codes"] == [] and h_res["warn_codes"] == [], h_res
    assert h_res["readability"]["enumerations_split"] >= 2
    rep = out_md.read_text(encoding="utf-8")
    assert "**资本配置汇总**：\n\n- **造血与再投资**" in rep
    assert "  - 其一为主力核心产品" in rep
    assert "  - ① **成本周期波动**" in rep
    assert "    - 首先，公司通过高端产品结构升级" in rep

    # 2) Degraded single-quarter P1 MUST STILL FAIL Q2 even with multi-line 资本配置汇总 table rendered below
    j_bad_q2 = tmp_path / "j_bad_q2.md"
    j_bad_q2.write_text(
        j_giant.read_text(encoding="utf-8").replace(
            "2016–2025 年累计经营现金流（OCF）充沛，分红与回购合计占比稳健，资本配置以股东长期回报为主，并维持低杠杆债务结构（✅）。",
            "2026Q1 单季分红 2.00 亿元，本季回购 1.00 亿元（✅）。",
        ),
        encoding="utf-8",
    )
    out_bad = tmp_path / "r_bad_q2.md"
    hp_bad = subprocess.run(
        [sys.executable, "-B", str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dpath), "--judgment", str(j_bad_q2), "--out", str(out_bad), "--precalc-dir", str(out_dir / "precalc"), "--mode", "local", "--run-lint", "--json"],
        capture_output=True,
        text=True,
    )
    assert hp_bad.returncode != 0
    bad_res = json.loads(hp_bad.stdout)
    assert "Q2" in bad_res["failed_codes"], bad_res


def test_3r_b2_despair_test_in_skill_docs_and_compiled_brief(tmp_path: Path) -> None:
    import importlib.util

    skill_txt = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    comp_txt = (SKILL_DIR / "references" / "competitive-history-research.md").read_text(encoding="utf-8")
    narr_txt = (SKILL_DIR / "references" / "report-narrative.md").read_text(encoding="utf-8")

    for doc_txt in (skill_txt, comp_txt, narr_txt):
        assert "等额资金绝望测试" in doc_txt
        assert "抹掉测试" in doc_txt
        assert "客户侧" in doc_txt and "进攻者侧" in doc_txt

    assert "## 0. 等额资金绝望测试（进攻者视角 · 战史前置硬问）" in comp_txt
    assert "最让你绝望的地方在哪里" in comp_txt

    cr_spec = importlib.util.spec_from_file_location("test_3r_cr_despair", SCRIPTS_DIR / "compile_ring.py")
    assert cr_spec is not None and cr_spec.loader is not None
    cr = importlib.util.module_from_spec(cr_spec)
    cr_spec.loader.exec_module(cr)

    bundle = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    bpath = tmp_path / "b.json"
    bpath.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    dossier = {
        "schema_version": "1.0",
        "meta": {"company": bundle["meta"]["company"], "code": bundle["meta"]["code"], "market": "cn", "currency": "CNY", "period": bundle["meta"]["data_through"]},
        "issues": [],
        "evidence_registry": [],
    }
    dpath = tmp_path / "d.json"
    dpath.write_text(json.dumps(dossier, ensure_ascii=False), encoding="utf-8")
    out_dir = tmp_path / "compiled"
    c_res = cr.compile_ring(bundle_path=bpath, dossier_path=dpath, out_dir=out_dir, period=bundle["meta"]["data_through"])
    assert c_res["ok"] is True
    brief = Path(c_res["brief_path"]).read_text(encoding="utf-8")
    assert "等额资金绝望测试" in brief
    assert "最让你绝望" in brief
    assert "受攻史与侵略者经济账" in brief


def test_3r_hydrate_excess_net_cash_passthrough(tmp_path: Path) -> None:
    dossier_core_dir = SKILL_DIR.parent / "invest-shared" / "scripts"
    for p in (str(dossier_core_dir), str(SCRIPTS_DIR)):
        if p not in sys.path:
            sys.path.insert(0, p)
    import dcf_scenario
    import dossier_core
    import implied_growth_revalue as igr

    out_dir = tmp_path / "compiled_nc"
    precalc_dir = out_dir / "precalc"
    precalc_dir.mkdir(parents=True)
    dossier = dossier_core.build_shared_dossier(SAMPLE_BUNDLE, period="FY2026H1")
    dossier_path = out_dir / "dossier.json"
    dossier_path.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {
        "ok": True,
        "company": "示例富现金",
        "code": "600001",
        "market": "cn",
        "currency": "CNY",
        "quote_currency": "CNY",
        "fx_rate": 1.0,
        "amount_unit": "亿",
        "period": "FY2026H1",
        "as_of": "2026-12-13",
        "years": [2025, 2024, 2023, 2022, 2021],
        "ten_year_metrics": {
            "2025": {"revenue_yi": 100.0, "parent_np_yi": 20.0, "ocf_yi": 22.0, "capex_yi": 5.0, "gross_margin_pct": 40.0, "gross_sell_spread_pct": 30.0, "roe_pct": 18.0, "ocf_to_np": 1.1},
        },
        "latest_fy": "2025",
        "latest_fy_metrics": {"revenue_yi": 100.0, "parent_np_yi": 20.0, "ocf_yi": 22.0, "capex_yi": 5.0, "gross_margin_pct": 40.0},
        "latest_close": 220.0,
        "shares_yi": 1.0,
    }
    (precalc_dir / "3r_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    blocks = """<!-- BLOCK: meta -->
```json
{"tier_label": "合格（标准配置）", "headline": "富现金稳健。", "pricing_grade": "B 级（结构升级型）"}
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
    j0 = tmp_path / "j0.md"
    j0.write_text(
        '<!-- BLOCK: valuation_params -->\n```json\n{"owner_earnings_base": 20.0, "g1": [0.05, 0.08, 0.11], "g2": 0.03, "rf": 0.02, "payout": 0.4}\n```\n' + blocks,
        encoding="utf-8",
    )
    j1 = tmp_path / "j1.md"
    j1.write_text(
        '<!-- BLOCK: valuation_params -->\n```json\n{"owner_earnings_base": 20.0, "g1": [0.05, 0.08, 0.11], "g2": 0.03, "rf": 0.02, "payout": 0.4, "excess_net_cash": 100.0}\n```\n' + blocks,
        encoding="utf-8",
    )
    r0_path = tmp_path / "r0.md"
    r1_path = tmp_path / "r1.md"
    p0 = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dossier_path), "--judgment", str(j0), "--out", str(r0_path), "--run-lint", "--json"],
        capture_output=True, text=True,
    )
    p1 = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dossier_path), "--judgment", str(j1), "--out", str(r1_path), "--run-lint", "--json"],
        capture_output=True, text=True,
    )
    assert p0.returncode == 0, p0.stdout + p0.stderr
    assert p1.returncode == 0, p1.stdout + p1.stderr
    res0 = json.loads(p0.stdout)
    res1 = json.loads(p1.stdout)
    assert res1["ok"] is True

    exp = dcf_scenario.analyze(
        base=20.0, g1s=[0.05, 0.08, 0.11], g2=0.03, r=dcf_scenario.risk_tier_rate("core", 0.02),
        years=5, shares=1.0, deep=0.35, std=0.30, price=220.0, payout=0.4, rf=0.02,
        ps_unit="元", excess_net_cash=100.0,
    )
    assert res1["dcf"]["neutral_ps"] == f"{exp['per'][1]:.2f} 元"
    assert res1["dcf"]["buy_zone"] == f"{exp['zone']['lo']:.2f}–{exp['zone']['hi']:.2f} 元"
    assert exp["per"][1] > float(res0["dcf"]["neutral_ps"].split()[0])

    exp_g = igr.g_two_stage(220.0 - exp["net_cash"]["excess_conserv"], exp["net_cash"]["op_base"], dcf_scenario.risk_tier_rate("core", 0.02), 0.03, 10)
    assert res1["dcf"]["implied_g_10y"] == f"{exp_g:+.1%}"

    md1 = r1_path.read_text(encoding="utf-8")
    assert "--excess-net-cash 100.00" in md1
    assert "超额净现金" in md1


def test_3r_hydrate_r2_auto_certainty_and_two_tier_lines(tmp_path: Path) -> None:
    dossier_core_dir = SKILL_DIR.parent / "invest-shared" / "scripts"
    for p in (str(dossier_core_dir), str(SCRIPTS_DIR)):
        if p not in sys.path:
            sys.path.insert(0, p)
    import dcf_scenario
    import dossier_core

    out_dir = tmp_path / "compiled_r2"
    precalc_dir = out_dir / "precalc"
    precalc_dir.mkdir(parents=True)
    dossier = dossier_core.build_shared_dossier(SAMPLE_BUNDLE, period="FY2026H1")
    dossier_path = out_dir / "dossier.json"
    dossier_path.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {
        "ok": True,
        "company": "示例优秀",
        "code": "600002",
        "market": "cn",
        "currency": "CNY",
        "quote_currency": "CNY",
        "fx_rate": 1.0,
        "amount_unit": "亿",
        "period": "FY2026H1",
        "as_of": "2026-12-13",
        "years": [2025, 2024, 2023, 2022, 2021],
        "ten_year_metrics": {
            "2025": {"revenue_yi": 100.0, "parent_np_yi": 20.0, "ocf_yi": 22.0, "capex_yi": 5.0, "gross_margin_pct": 45.0, "gross_sell_spread_pct": 35.0, "roe_pct": 22.0, "ocf_to_np": 1.1},
        },
        "latest_fy": "2025",
        "latest_fy_metrics": {"revenue_yi": 100.0, "parent_np_yi": 20.0, "ocf_yi": 22.0, "capex_yi": 5.0, "gross_margin_pct": 45.0},
        "latest_close": 220.0,
        "shares_yi": 1.0,
    }
    (precalc_dir / "3r_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    def _mk_j(tier: str, certainty_field: str) -> str:
        return f"""<!-- BLOCK: meta -->
```json
{{"tier_label": "{tier}", "headline": "高质量复利稳健。", "pricing_grade": "A 级（直接提价型）"}}
```
<!-- BLOCK: valuation_params -->
```json
{{"owner_earnings_base": 20.0, "g1": [0.05, 0.08, 0.11], "g2": 0.03, "rf": 0.02, "payout": 0.4{certainty_field}}}
```
<!-- BLOCK: summary_table_rows -->
| 1. 存在性（B1） | 核心需求稳定 | ✅ | 营业收入 100.00 亿元 | H1（2026–2027 年） |
<!-- BLOCK: business -->
- **M0 赚钱机制**：主业持续服务高频客户（✅）。
<!-- BLOCK: pricing_power -->
- **B3 提价权（危机压力测试）**：**A 级**。毛利率 45.0% 维持稳健（✅）。
<!-- BLOCK: moat_and_roic -->
- **B4–B5 含金量与复利引擎**：自由现金流稳健，回报超 22%（✅）。
<!-- BLOCK: people -->
- **P1 十年资本配置总账**：持续分红占自由现金流约 45%，股权激励（SBC）摊薄低于 2%（✅）。
<!-- BLOCK: price_narrative -->
理想买入区间 **{{{{dcf.buy_zone}}}}**（中性 {{{{dcf.neutral_ps}}}}），隐含增速 **{{{{dcf.implied_g_10y}}}}**；红线/逻辑坏/高估 **{{{{dcf.sell_extreme}}}}**。
<!-- BLOCK: falsify_rows -->
| H1 | 毛利率 | 连续 2 年低于 36% | FY2027 年报 | 触及红线卖出 |
| H2 | 毛销差 | 连续 2 年跌破 28% | FY2027 年报 | 降级复核 |
| H3 | 净现比 | 连续 2 年低于 0.70 | FY2027 年报 | 联动排雷 |
"""

    j_auto = tmp_path / "j_auto.md"
    j_auto.write_text(_mk_j("优秀", ', "certainty": "auto"'), encoding="utf-8")
    r_auto = tmp_path / "r_auto.md"
    p_auto = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dossier_path), "--judgment", str(j_auto), "--out", str(r_auto), "--run-lint", "--json"],
        capture_output=True, text=True,
    )
    assert p_auto.returncode == 0, p_auto.stdout + p_auto.stderr
    res_auto = json.loads(p_auto.stdout)
    assert res_auto["ok"] is True

    exp_high = dcf_scenario.analyze(
        base=20.0, g1s=[0.05, 0.08, 0.11], g2=0.03, r=dcf_scenario.risk_tier_rate("core", 0.02),
        years=5, shares=1.0, deep=0.30, std=0.20, price=220.0, payout=0.4, rf=0.02, ps_unit="元",
    )
    assert res_auto["dcf"]["starter_buy_line"] == f"{exp_high['zone']['hi']:.2f} 元"
    assert res_auto["dcf"]["heavy_buy_line"] == f"{exp_high['zone']['lo']:.2f} 元"
    assert res_auto["dcf"]["buy_zone"] == f"{exp_high['zone']['lo']:.2f}–{exp_high['zone']['hi']:.2f} 元"
    md_auto = r_auto.read_text(encoding="utf-8")
    assert "合理建仓线" in md_auto and "重仓击球区" in md_auto
    assert "--certainty high" in md_auto

    # Explicit certainty="normal" overrides tier_label="优秀"
    j_norm = tmp_path / "j_norm.md"
    j_norm.write_text(_mk_j("优秀", ', "certainty": "normal"'), encoding="utf-8")
    r_norm = tmp_path / "r_norm.md"
    p_norm = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dossier_path), "--judgment", str(j_norm), "--out", str(r_norm), "--run-lint", "--json"],
        capture_output=True, text=True,
    )
    assert p_norm.returncode == 0, p_norm.stdout + p_norm.stderr
    res_norm = json.loads(p_norm.stdout)
    exp_norm = dcf_scenario.analyze(
        base=20.0, g1s=[0.05, 0.08, 0.11], g2=0.03, r=dcf_scenario.risk_tier_rate("core", 0.02),
        years=5, shares=1.0, deep=0.35, std=0.30, price=220.0, payout=0.4, rf=0.02, ps_unit="元",
    )
    assert res_norm["dcf"]["starter_buy_line"] == f"{exp_norm['zone']['hi']:.2f} 元"
    assert res_norm["dcf"]["heavy_buy_line"] == f"{exp_norm['zone']['lo']:.2f} 元"
    assert "--certainty normal" in r_norm.read_text(encoding="utf-8")


def test_3r_compile_brief_exposes_r1_r2_r3_guidance(tmp_path: Path) -> None:
    import importlib.util

    cr_spec = importlib.util.spec_from_file_location("test_3r_cr_r123", SCRIPTS_DIR / "compile_ring.py")
    assert cr_spec is not None and cr_spec.loader is not None
    cr = importlib.util.module_from_spec(cr_spec)
    cr_spec.loader.exec_module(cr)

    bundle = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    bpath = tmp_path / "b.json"
    bpath.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    dossier = {
        "schema_version": "1.0",
        "meta": {"company": bundle["meta"]["company"], "code": bundle["meta"]["code"], "market": "cn", "currency": "CNY", "period": bundle["meta"]["data_through"]},
        "issues": [],
        "evidence_registry": [],
    }
    dpath = tmp_path / "d.json"
    dpath.write_text(json.dumps(dossier, ensure_ascii=False), encoding="utf-8")
    c_res = cr.compile_ring(bundle_path=bpath, dossier_path=dpath, out_dir=tmp_path / "compiled_r123", period=bundle["meta"]["data_through"])
    assert c_res["ok"] is True
    brief = Path(c_res["brief_path"]).read_text(encoding="utf-8")
    assert '"excess_net_cash": 0' in brief
    assert '"certainty": "auto"' in brief
    assert "Right Price 估值参数填报指引" in brief
    assert "excess_net_cash" in brief
    assert "10 年期国债收益率" in brief


def test_3r_hydrate_r4_sell_floor_and_brief_guidance(tmp_path: Path) -> None:
    import importlib.util

    dossier_core_dir = SKILL_DIR.parent / "invest-shared" / "scripts"
    for p in (str(dossier_core_dir), str(SCRIPTS_DIR)):
        if p not in sys.path:
            sys.path.insert(0, p)
    import dcf_scenario
    import dossier_core

    out_dir = tmp_path / "compiled_r4"
    precalc_dir = out_dir / "precalc"
    precalc_dir.mkdir(parents=True)
    dossier = dossier_core.build_shared_dossier(SAMPLE_BUNDLE, period="FY2026H1")
    dossier_path = out_dir / "dossier.json"
    dossier_path.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")

    summary = {
        "ok": True,
        "company": "示例稳健",
        "code": "600003",
        "market": "cn",
        "currency": "CNY",
        "quote_currency": "CNY",
        "fx_rate": 1.0,
        "amount_unit": "亿",
        "period": "FY2026H1",
        "as_of": "2026-12-13",
        "years": [2025, 2024, 2023, 2022, 2021],
        "ten_year_metrics": {
            "2025": {"revenue_yi": 100.0, "parent_np_yi": 20.0, "ocf_yi": 22.0, "capex_yi": 5.0, "gross_margin_pct": 45.0, "gross_sell_spread_pct": 35.0, "roe_pct": 22.0, "ocf_to_np": 1.1},
        },
        "latest_fy": "2025",
        "latest_fy_metrics": {"revenue_yi": 100.0, "parent_np_yi": 20.0, "ocf_yi": 22.0, "capex_yi": 5.0, "gross_margin_pct": 45.0},
        "latest_close": 380.0,
        "shares_yi": 1.0,
    }
    (precalc_dir / "3r_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    def _mk_j(certainty_val: str) -> str:
        return f"""<!-- BLOCK: meta -->
```json
{{"tier_label": "优秀", "headline": "高质量复利稳健。", "pricing_grade": "A 级（直接提价型）"}}
```
<!-- BLOCK: valuation_params -->
```json
{{"owner_earnings_base": 20.0, "g1": [0.02, 0.04, 0.07], "g2": 0.03, "risk_tier": "core", "rf": 0.045, "certainty": "{certainty_val}", "payout": 0.0}}
```
<!-- BLOCK: summary_table_rows -->
| 1. 存在性（B1） | 核心需求稳定 | ✅ | 营业收入 100.00 亿元 | H1（2026–2027 年） |
<!-- BLOCK: business -->
- **M0 赚钱机制**：主业持续服务高频客户（✅）。
<!-- BLOCK: pricing_power -->
- **B3 提价权（危机压力测试）**：**A 级**。毛利率 45.0% 维持稳健（✅）。
<!-- BLOCK: moat_and_roic -->
- **B4–B5 含金量与复利引擎**：自由现金流稳健，回报超 22%（✅）。
<!-- BLOCK: people -->
- **P1 十年资本配置总账**：持续分红占自由现金流约 45%，股权激励（SBC）摊薄低于 2%（✅）。
<!-- BLOCK: price_narrative -->
理想买入区间 **{{{{dcf.buy_zone}}}}**（中性 {{{{dcf.neutral_ps}}}}），隐含增速 **{{{{dcf.implied_g_10y}}}}**；红线/逻辑坏/高估 **{{{{dcf.sell_extreme}}}}**。
<!-- BLOCK: falsify_rows -->
| H1 | 毛利率 | 连续 2 年低于 36% | FY2027 年报 | 触及红线卖出 |
| H2 | 毛销差 | 连续 2 年跌破 28% | FY2027 年报 | 降级复核 |
| H3 | 净现比 | 连续 2 年低于 0.70 | FY2027 年报 | 联动排雷 |
"""

    for cert_in, cert_exp, deep, std in (("auto", "high", 0.30, 0.20), ("normal", "normal", 0.35, 0.30)):
        jp = tmp_path / f"j_r4_{cert_in}.md"
        rp = tmp_path / f"r_r4_{cert_in}.md"
        jp.write_text(_mk_j(cert_in), encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dossier_path), "--judgment", str(jp), "--out", str(rp), "--run-lint", "--json"],
            capture_output=True, text=True,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        res = json.loads(proc.stdout)
        assert res["ok"] is True
        exp = dcf_scenario.analyze(
            base=20.0, g1s=[0.02, 0.04, 0.07], g2=0.03,
            r=dcf_scenario.risk_tier_rate("core", 0.045),
            years=5, shares=1.0, deep=deep, std=std,
            price=380.0, payout=0.0, rf=0.045, ps_unit="元", certainty=cert_exp,
        )
        low_track = min(exp["irr"]["critical"], exp["irr"]["bubble"])
        assert low_track > exp["per"][1]
        assert res["dcf"]["sell_extreme"] == f"{exp['irr']['critical']:.2f} / {exp['irr']['bubble']:.2f} 元（取低轨 {low_track:.2f} 元）"

    cr_spec = importlib.util.spec_from_file_location("test_3r_cr_r4", SCRIPTS_DIR / "compile_ring.py")
    assert cr_spec is not None and cr_spec.loader is not None
    cr = importlib.util.module_from_spec(cr_spec)
    cr_spec.loader.exec_module(cr)
    bundle = json.loads(SAMPLE_BUNDLE.read_text(encoding="utf-8"))
    bpath = tmp_path / "b_r4.json"
    bpath.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    d_simple = {
        "schema_version": "1.0",
        "meta": {"company": bundle["meta"]["company"], "code": bundle["meta"]["code"], "market": "cn", "currency": "CNY", "period": bundle["meta"]["data_through"]},
        "issues": [],
        "evidence_registry": [],
    }
    dpath = tmp_path / "d_r4.json"
    dpath.write_text(json.dumps(d_simple, ensure_ascii=False), encoding="utf-8")
    c_res = cr.compile_ring(bundle_path=bpath, dossier_path=dpath, out_dir=tmp_path / "compiled_brief_r4", period=bundle["meta"]["data_through"])
    assert c_res["ok"] is True
    brief = Path(c_res["brief_path"]).read_text(encoding="utf-8")
    assert "R4 卖出换仓线" in brief
    assert "1.35×" in brief


def test_3r_hydrate_appendix_reverse_dcf_command_matches_body_under_r1_net_cash(tmp_path: Path) -> None:
    """When excess_net_cash > 0, appendix implied_growth_revalue.py command must pass --excess-net-cash
    and reproduce the exact implied_g_10y reported in the body."""
    out_dir = tmp_path / "compiled_r1_igr"
    precalc = out_dir / "precalc"
    precalc.mkdir(parents=True)
    dossier = {
        "schema_version": "1.0",
        "meta": {"company": "CashRichCo", "code": "000001", "market": "cn", "currency": "CNY", "quote_currency": "CNY", "period": "FY2025", "as_of": "2026-04-01"},
        "issues": [],
        "evidence_registry": [],
    }
    dossier_path = out_dir / "dossier.json"
    dossier_path.write_text(json.dumps(dossier, ensure_ascii=False), encoding="utf-8")
    summary = {
        "company": "CashRichCo",
        "code": "000001",
        "market": "cn",
        "currency": "CNY",
        "quote_currency": "CNY",
        "amount_unit": "亿",
        "period": "FY2025",
        "as_of": "2026-04-01",
        "shares_yi": 10.0,
        "latest_close": 100.0,
        "years": [2025],
        "ten_year_metrics": {"2025": {"revenue_yi": 500.0, "parent_np_yi": 50.0}},
        "latest_fy_metrics": {"revenue_yi": 500.0, "parent_np_yi": 50.0},
    }
    (precalc / "3r_summary.json").write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")

    jp = tmp_path / "j_r1_igr.md"
    jp.write_text(
        """<!-- BLOCK: meta -->
```json
{"tier_label": "优秀", "headline": "富现金测试。", "pricing_grade": "A 级"}
```
<!-- BLOCK: valuation_params -->
```json
{"owner_earnings_base": 50.0, "g1": [0.05, 0.08, 0.11], "g2": 0.03, "risk_tier": "core", "rf": 0.02, "certainty": "auto", "excess_net_cash": 200.0, "payout": 0.50}
```
<!-- BLOCK: price_narrative -->
买入区间 **{{dcf.buy_zone}}**，隐含增速 **{{dcf.implied_g_10y}}**；卖点 **{{dcf.sell_extreme}}**。
""",
        encoding="utf-8",
    )
    rp = tmp_path / "r_r1_igr.md"
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"), "--dossier", str(dossier_path), "--judgment", str(jp), "--out", str(rp), "--json"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    res = json.loads(proc.stdout)
    md = rp.read_text(encoding="utf-8")
    assert "--excess-net-cash 170.00" in md

    import re
    import shlex
    m = re.search(r"python3 scripts/implied_growth_revalue\.py[^\n]+", md)
    assert m is not None
    cmd_args = shlex.split(m.group(0))[2:]
    p_igr = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "implied_growth_revalue.py"), *cmd_args],
        capture_output=True,
        text=True,
    )
    assert p_igr.returncode == 0, p_igr.stderr
    assert res["dcf"]["implied_g_10y"] in p_igr.stdout


def test_run_3r_check_and_fastpath_include_combs_15x_parallel_crosscheck(tmp_path: Path) -> None:
    """2A: run_3r_check keeps 6/6 summary AND prints parallel Combs 15x normalized FCF cross-check."""
    p_chk = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "run_3r_check.py"), str(SAMPLE_BUNDLE)],
        capture_output=True,
        text=True,
    )
    assert p_chk.returncode == 0, p_chk.stderr
    assert "6/6 个核心计算器全部完成" in p_chk.stdout
    assert "[补充] 巴菲特/康姆斯 15x 归一化经营 FCF 交叉校验" in p_chk.stdout

    dossier_core_dir = SKILL_DIR.parent / "invest-shared" / "scripts"
    if str(dossier_core_dir) not in sys.path:
        sys.path.insert(0, str(dossier_core_dir))
    import dossier_core

    out_dir = tmp_path / "compiled_2a"
    out_dir.mkdir()
    dossier = dossier_core.build_shared_dossier(SAMPLE_BUNDLE, period="FY2026H1")
    dossier_path = out_dir / "dossier.json"
    dossier_path.write_text(json.dumps(dossier, ensure_ascii=False, indent=2), encoding="utf-8")

    c_proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "compile_ring.py"),
            "--bundle", str(SAMPLE_BUNDLE),
            "--dossier", str(dossier_path),
            "--out-dir", str(out_dir),
            "--period", "FY2026H1",
            "--json",
        ],
        capture_output=True, text=True,
    )
    assert c_proc.returncode == 0, c_proc.stderr
    summary = json.loads((out_dir / "precalc" / "3r_summary.json").read_text(encoding="utf-8"))
    assert "combs_15x_crosscheck" in summary
    assert summary["combs_15x_crosscheck"]["fair_buy_line_quote"] is not None

    brief = (out_dir / "brief_3r.md").read_text(encoding="utf-8")
    assert "## 巴菲特/康姆斯 15x 周期归一化经营 FCF 并列校验线" in brief
    assert "一次性治愈" in brief or "专利悬崖" in brief
    assert "按人头" in brief or "年度比稿" in brief

    # Inflate DCF owner_earnings_base so DCF fair_ps exceeds normalized 15x FCF ceiling
    jp = tmp_path / "judgment_2a.md"
    jp.write_text(
        """<!-- BLOCK: meta -->
```json
{"tier_label": "合格（标准配置）", "headline": "商业模式稳健，高估值须核对溢价依据。", "pricing_grade": "B 级"}
```
<!-- BLOCK: valuation_params -->
```json
{"owner_earnings_base": 80.0, "g1": [0.06, 0.09, 0.12], "g2": 0.03, "risk_tier": "core", "rf": 0.02, "certainty": "normal", "payout": 0.50, "base_reason": "测试高溢价触发交叉校验。"}
```
<!-- BLOCK: summary_table_rows -->
| 1. 存在性（B1） | 下游核心需求稳态 | ✅ | 十年营收增长 | H1（2026–2027 年） |
| 2. 独占与提价（B2/B3） | 壁垒稳固 | ✅ | 毛利率稳健 | H2（年度监测） |
| 3. 含金量与回报（B4/B5） | 现金流良好 | ✅ | 净现比超 1.0 | H3（2027 年） |
| 4. Right People（P1/P2） | 资本配置清晰 | ✅ | 持续分红 | H4（股东会） |
<!-- BLOCK: business -->
- **M0 赚钱机制**：向核心客户供应高粘性主力产品并收取稳定差价（✅）。
<!-- BLOCK: pricing_power -->
- **B3 提价权（危机压力测试）**：**B 级**。毛利率稳定在 37% 以上（✅）。
<!-- BLOCK: moat_and_roic -->
- **B4–B5 含金量与复利引擎**：自由现金流稳健，无杠杆回报高于 15%（✅）。
<!-- BLOCK: people -->
- **P1 十年资本配置总账**：持续现金分红，股权激励（SBC）稀释可控（✅）。
<!-- BLOCK: price_narrative -->
理想买入区间 **{{dcf.buy_zone}}**，中性每股 {{dcf.neutral_ps}}，隐含增速 {{dcf.implied_g_10y}}，极端高估线 {{dcf.sell_extreme}}。
<!-- BLOCK: falsify_rows -->
| H1 | 毛利率 | 连续 2 年低于 32% | FY2027 年报 | 触及红线卖出 |
| H2 | 自由现金流转化 | 净现比低于 0.70 | FY2027 年报 | 联动排雷 |
| H3 | 资本配置 | 分红回购低于自由现金流 30% | FY2027 年报 | 逻辑坏卖出 |
""",
        encoding="utf-8",
    )
    rp = tmp_path / "report_2a.md"
    hp = subprocess.run(
        [
            sys.executable, str(SCRIPTS_DIR / "hydrate_ring.py"),
            "--dossier", str(dossier_path),
            "--judgment", str(jp),
            "--out", str(rp),
            "--mode", "local",
            "--run-lint",
            "--json",
        ],
        capture_output=True, text=True,
    )
    assert hp.returncode == 0, hp.stdout + hp.stderr
    hres = json.loads(hp.stdout)
    assert hres["failed_codes"] == []
    assert hres["warn_codes"] == []
    md_txt = rp.read_text(encoding="utf-8")
    assert "[康姆斯 15x 交叉校验]" in md_txt
    assert "超出" in md_txt and "护城河溢价理由" in md_txt









