"""End-to-end 3-market (CN / HK / US) tests for unified compile_dossier -> escalation -> hydrate_report pipeline."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

SHARED_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = SHARED_DIR / "scripts"
SKILLS_ROOT = SHARED_DIR.parent
SAMPLE_RS = SKILLS_ROOT / "risk-scan" / "examples" / "sample-bundle.json"
SAMPLE_ET = SKILLS_ROOT / "earnings-teardown" / "examples" / "sample-bundle.json"
SAMPLE_3R = SKILLS_ROOT / "3r-framework" / "examples" / "sample-bundle.json"


def _make_market_bundle(market: str, tmp_path: Path) -> tuple[Path, Path, Path]:
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    import bundle_io

    rs = bundle_io.load_bundle(SAMPLE_RS)
    et = bundle_io.load_bundle(SAMPLE_ET)
    r3 = bundle_io.load_bundle(SAMPLE_3R)
    merged = bundle_io.merge_bundles(bundle_io.merge_bundles(rs, et), r3)
    raw = json.dumps(merged, ensure_ascii=False)
    if market == "hk":
        raw = raw.replace("CNY", "HKD")
    elif market == "us":
        raw = raw.replace("CNY", "USD")
    b = copy.deepcopy(json.loads(raw))
    meta = b["meta"]
    meta["market"] = market
    meta["data_through"] = "FY2026Q3"
    if market == "cn":
        meta["company"] = "示例茅台"
        meta["code"] = "600519"
        meta["currency"] = "CNY"
        meta["quote_currency"] = "CNY"
    elif market == "hk":
        meta["company"] = "示例腾讯"
        meta["code"] = "00700"
        meta["currency"] = "HKD"
        meta["quote_currency"] = "HKD"
    elif market == "us":
        meta["company"] = "示例谷歌"
        meta["code"] = "GOOGL"
        meta["currency"] = "USD"
        meta["quote_currency"] = "USD"
        meta["fiscal_year_end"] = "12-31"
        fields = b["fields"]
        sell_vals = (fields.pop("sell_expense", {}) or {}).get("values") or {}
        admin_vals = (fields.pop("admin_expense", {}) or {}).get("values") or {}
        fields.pop("tax_surcharge", None)
        sga_vals = {}
        for p in set(sell_vals) | set(admin_vals):
            sv = (sell_vals.get(p) or {}).get("value")
            av = (admin_vals.get(p) or {}).get("value")
            if sv is not None or av is not None:
                ref = sell_vals.get(p) or admin_vals.get(p)
                sga_vals[p] = {
                    "value": round(float(sv or 0.0) + float(av or 0.0), 4),
                    "period_end": ref["period_end"],
                    "source": {
                        "tier": "L1",
                        "anchor": "section",
                        "file": "sec_edgar/10-Q/2026-10-30",
                        "section": "Income Statement",
                        "quote": "Selling, general and administrative",
                    },
                }
        fields["sga_expense"] = {"unit": "USD_mn", "cumulative": True, "values": sga_vals}
        # Derive gross_profit using total_revenue - operating_cost (US uses total_revenue)
        if "gross_profit" not in fields and "total_revenue" in fields and "operating_cost" in fields:
            rev_vals = fields["total_revenue"]["values"]
            cost_vals = fields["operating_cost"]["values"]
            gp_vals = {}
            for p, rc in rev_vals.items():
                cc = cost_vals.get(p)
                if rc.get("value") is not None and cc and cc.get("value") is not None:
                    gp_vals[p] = {
                        "value": round(float(rc["value"]) - float(cc["value"]), 4),
                        "period_end": rc["period_end"],
                        "source": {"tier": "L1", "anchor": "section", "file": "sec_edgar/10-Q/2026-10-30", "section": "Income Statement", "quote": "Gross profit derived"},
                    }
            fields["gross_profit"] = {"unit": "USD_mn", "cumulative": True, "values": gp_vals}

    bpath = tmp_path / f"{market}_bundle.json"
    bpath.write_text(json.dumps(b, ensure_ascii=False, indent=2), encoding="utf-8")

    mat_dir = tmp_path / f"{market}_materials"
    tr_dir = mat_dir / "transcripts"
    tr_dir.mkdir(parents=True)
    (mat_dir / f"{meta['code']}_2025_an.txt").write_text(
        "\n".join([
            "Form 10-K Annual Report 审计报告 标准无保留意见",
            "Note 8. Commitments and Contingencies / 重大承诺事项：表外采购承诺 12 亿。",
            "Consolidated Statements of Income 合并利润表：营业收入与营业成本稳定。",
            "Note 19. Special Reserve Disclosure：专项储备明细 0.8 亿。",
        ]),
        encoding="utf-8",
    )
    (tr_dir / "2026Q3_transcript.md").write_text(
        f"# {meta['code']} 2026Q3 transcript\n"
        "来源: Official IR / Earnings Call\n"
        "URL: https://example.com/ir/2026q3\n"
        "拉取日: 2026-12-13\n"
        "层级: L1\n\n"
        "Prepared Remarks\nManagement confirmed steady Q3 demand.\n"
        "Questions and Answers\nCapEx guidance remains aligned with long-term ROI.\n",
        encoding="utf-8",
    )

    mpath = tmp_path / f"{market}_manifest.json"
    mpath.write_text(
        json.dumps({"events": {"notices": [{"title": "2026Q3 季度报告公告", "date": "2026-10-30"}], "risks": []}}),
        encoding="utf-8",
    )
    return bpath, mpath, mat_dir


@pytest.mark.parametrize("market", ["cn", "hk", "us"])
def test_e2e_compile_escalate_hydrate_and_cross_ring_all_three_markets(tmp_path: Path, market: str) -> None:
    bpath, mpath, mat_dir = _make_market_bundle(market, tmp_path)
    out_dir = tmp_path / f"compiled_{market}"

    t0 = time.monotonic()
    c_proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "compile_dossier.py"),
            "--bundle",
            str(bpath),
            "--manifest",
            str(mpath),
            "--materials-dir",
            str(mat_dir),
            "--period",
            "FY2026Q3",
            "--out-dir",
            str(out_dir),
            "--rings",
            "3r,risk-scan,teardown",
            "--json",
        ],
        capture_output=True,
        text=True,
    )
    elapsed = time.monotonic() - t0
    assert c_proc.returncode == 0, f"[{market}] stderr={c_proc.stderr}\nstdout={c_proc.stdout}"
    c_res = json.loads(c_proc.stdout)
    assert c_res["ok"] is True, c_res
    assert elapsed < 5.0, f"compile_dossier took too long: {elapsed:.2f}s"
    assert (out_dir / "dossier.md").stat().st_size <= 26_000
    assert (out_dir / "brief_3r.md").is_file()
    assert (out_dir / "brief_risk-scan.md").is_file()
    assert (out_dir / "brief_teardown.md").is_file()

    # Escalate bounded 1-round evidence lookup
    req_file = tmp_path / f"{market}_need.json"
    req_file.write_text(
        json.dumps([{"file": f"{json.loads(bpath.read_text())['meta']['code']}_2025_an.txt", "query_or_section": "Special Reserve", "reason": "check reserve"}]),
        encoding="utf-8",
    )
    esc_proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "compile_dossier.py"),
            "--out-dir",
            str(out_dir),
            "--resolve-evidence",
            str(req_file),
            "--json",
        ],
        capture_output=True,
        text=True,
    )
    assert esc_proc.returncode == 0, esc_proc.stderr
    assert json.loads(esc_proc.stdout)["added_count"] == 1

    # Hydrate all 3 rings via invest-shared unified CLI with --run-lint --mode local
    # Reuse minimal valid judgments
    j_3r = tmp_path / f"{market}_j3r.md"
    j_3r.write_text(
        """<!-- BLOCK: meta -->
```json
{"tier_label": "合格（标准配置）", "headline": "十年增长稳健，无一票否决。", "pricing_grade": "B 级（结构升级型）"}
```
<!-- BLOCK: valuation_params -->
```json
{"owner_earnings_base": 18.0, "g1": [0.05, 0.08, 0.11], "g2": 0.03, "risk_tier": "core", "rf": 0.02, "certainty": "normal", "payout": 0.45, "base_reason": "常态化股东盈余 18.0 亿。"}
```
<!-- BLOCK: summary_table_rows -->
| 1. 存在性（B1） | 核心需求稳定 | ✅ | 十年增长平稳 | H1（2026–2027 年） |
| 2. 独占与提价（B2/B3） | 壁垒稳固与 B 级提价权 | ✅ | 毛利率与毛销差稳步上行 | H2（年度监测） |
| 3. 含金量与回报（B4/B5） | 高净现比与资本回报 | ✅ | 净现比大于 1.0 | H3（2027 年） |
| 4. Right People（P1/P2） | 资本配置清晰 | ✅ | 分红与留存回报合理 | H4（年度股东会） |
<!-- BLOCK: business -->
- **M0 赚钱机制**：向客户提供高粘性核心产品与服务，不依赖单一宏观变量（✅）。
- **B1 需求长青与抹掉测试**：十年收入向上，短期无法被对手无缝补位（✅）。
- **B2 护城河战史与鱼塘份额**：长期竞争下守住核心份额（✅）。
<!-- BLOCK: pricing_power -->
- **B3 提价权（危机压力测试）**：**B 级（结构升级型）**。毛利率与毛销差十年保持平稳向上，销售及管理费用可控（✅）。
<!-- BLOCK: moat_and_roic -->
- **B4–B5 含金量与复利引擎**：十年自由现金流充足，无杠杆回报高于 15%（✅）。
- **B6 侵蚀因子**：关注竞争加剧对毛利率的潜在压力（⚠️）。
<!-- BLOCK: people -->
- **P1 十年资本配置总账**：持续分红占自由现金流超 40%，股权激励（SBC）可控，留存 1 元创造超 1 元市值（✅）。
- **P2 诚信与利益一致三红线**：无资金占用，战略承诺兑现度高（✅）。
<!-- BLOCK: price_narrative -->
理想买入区间 **{{dcf.buy_zone}}**（中性 {{dcf.neutral_ps}}，悲观 {{dcf.pess_ps}}，乐观 {{dcf.opt_ps}}），现价隐含增速 **{{dcf.implied_g_10y}}**；红线触发即止损，逻辑坏触发退出，极端高估卖出线 **{{dcf.sell_extreme}}**。
<!-- BLOCK: falsify_rows -->
| H1 | 毛利率 | 连续 2 年低于 32% | FY2026–FY2027 年报 | 红线卖出 |
| H2 | 毛销差与费率 | 毛销差低于 25% | FY2027 年报 | 降仓复核 |
| H3 | 净现比 | 连续 2 年低于 0.70 | FY2027 年报 | 联动排雷 |
""",
        encoding="utf-8",
    )

    j_risk = tmp_path / f"{market}_jrisk.md"
    j_risk.write_text(
        """<!-- BLOCK: meta -->
```json
{"risk_tier": "🟢 低风险", "headline": "十年营收复合增速 9.2%，收现比大于 1.0，硬伤全绿，偿债稳健。"}
```
<!-- BLOCK: conclusion_bullets -->
- ✅ **硬伤红灯与公告全量扫描**：六项硬伤全数通过，报告期全部公告标题已扫描，无留置或立案。（审计与公告）
- ✅ **核心财务印证**：十年营收复合增速 9.2%，净现比高于 1.0，利息保障充裕。（核心财务）
- ❓ **主要关注点 / 排险跟踪**：跟踪下期资本开支转固进度。（资产跟踪）
<!-- BLOCK: unexcluded_doubt -->
本期核心科目与报告期公告齐全，无因缺数降级项。
<!-- BLOCK: l0_section -->
**节首总判**：六项硬伤均无触发。

- ✅ **审计意见为标准无保留。** 连续多年标准无保留意见。（审计报告）
- ✅ **审计机构连续稳定。** 近三年无异常换所。（审计内控）
- ✅ **大股东股权质押安全。** 质押比例低于红线。（股权质押）
- ✅ **独立董事无公开质疑或反对票。** 审议表决正常。（公司治理）
- ✅ **核心财务与董秘岗位稳定（已全量扫描报告期公告标题）。** 无留置或异常离职。（公告全表）
- ✅ **无监管立案、处罚或市场禁入记录。** 无重大监管处罚。（监管记录）

**节尾结论**：硬伤项全面通过。
<!-- BLOCK: signals_lead -->
十年财务与利润结构稳健。
<!-- BLOCK: signals_bullets -->
- ✅ **利润质量与四分法正常。** 核心利润占优且毛利率平稳。（利润质量）
- ✅ **货币资金与存贷结构健康。** 现金充裕且负债温和。（存贷结构）
- ✅ **应收、存货与资产结构无虚胖。** 周转平稳。（资产结构）
- ✅ **收现回款与分红覆盖扎实。** 自由现金流覆盖分红。（回款分红）
- ✅ **未触发高危组合预警。** 交叉信号正常。（组合体检）
<!-- BLOCK: signals_tail -->
未见利润或资产异常。
<!-- BLOCK: penetration_lead -->
主业造血与偿债防线稳健。
<!-- BLOCK: penetration_bullets -->
- ✅ **主业利润变现比达标。** 核心利润获现率高于 1.0。（利润变现）
- ✅ **上下游资金占用能力清晰。** 营运占款保持正向优势。（资金占用）
- ✅ **现金流肖像稳健。** 经营现金流覆盖投入与分红。（现金肖像）
- ✅ **归属结构匹配，无体外藏亏迹象。** 少数股东权益与损益匹配。（权益归属）
- ✅ **母子公司资金往来清晰。** 无异常资金占用。（母子公司）
- ✅ **排险偿债安全垫充裕。** 速动比率与现金比率健康。（偿债能力）
<!-- BLOCK: penetration_tail -->
流动性与偿债指标稳健。
<!-- BLOCK: premises_lead -->
三大前提均获实证支持。
<!-- BLOCK: premises_bullets -->
- ✅ **利润为真：符合。** 现金流与利润匹配。
- ✅ **利润可持续：符合。** 十年增长与毛利率平稳。
- ✅ **无需大量再投入：符合。** 资本开支占比温和。
<!-- BLOCK: falsify_rows -->
| 净现比 | 连续 2 年低于 0.70 | 2026–2027 年报 | 降级重审 |
| 现金比率 | 跌破 0.50 且负债率超 45% | 2027 年报 | 触发偿债复核 |
<!-- BLOCK: evidence_rows -->
| 审计与公告 | ✅ 通过 | 标准无保留意见 | 2025 年报审计报告节 L1 |
| 财务附注 | ✅ 通过 | 承诺与三表正常 | 2025 年报附注 L2 |
""",
        encoding="utf-8",
    )

    j_td = tmp_path / f"{market}_jtd.md"
    j_td.write_text(
        """<!-- BLOCK: meta -->
```json
{"dynamic_lens": "主业收入、毛利率与自由现金流", "verdict_summary": "公司主业保持增长。护城河稳固。现金流转化稳健。"}
```
<!-- BLOCK: core_overview -->
单季营业收入同比增长，毛利率稳步上行 [1]。近 4 季滚动（TTM）营业收入与自由现金流维持正向表现 [2]。
<!-- BLOCK: issues_list -->
1. **议题一（最高优先级｜主业增长与利润率）**：Q3 单季营收同比增长 5.4%，毛利率稳步上行，核心利润维持稳定。
2. **议题二（次高优先级｜现金流与资本开支）**：Q3 经营活动现金流同比增长 5.4%，自由现金流保持正向。
<!-- BLOCK: open_question -->
季报未拆分细项毛利，将在下期年报附注核验。
<!-- BLOCK: issues_detail -->
### 1.1 议题一：主业增长与利润率

**异动起点**。Q3 单季营收与毛利率同比同步提升。

**核查路径与假设检验**。核查产品结构与费用率两项假设。

- **假设 A（高毛利业务推动毛利率上行）→ 已证实。** 利润表显示毛利增速快于营收 [1]。

**分层判断与护城河含义**。
- **L1 财报实锤层**：三表证实营收与毛利率同步改善 [1]。
- **L2/L3 推论与披露缺口**：业绩会支持需求稳健结论 [2]。
- **对护城河的实质影响**：主业竞争壁垒稳固。

> **延伸关注点（暂未展开，可按需追问）**：
> 1. **细项拆分**：关注下期年报附注。

### 1.2 议题二：现金流与资本开支

**异动起点**。Q3 经营活动现金流高于净利润，自由现金流充足。

**核查路径与假设检验**。核查回款与开支节奏。

- **假设 A（回款节奏保持稳定）→ 已证实。** 现金流量表显示回款表现稳健 [1]。

**分层判断与护城河含义**。
- **L1 财报实锤层**：现金流量表证实自由现金流为正 [1]。
- **L2/L3 推论与披露缺口**：资本开支节奏合理。
- **对护城河的实质影响**：现金回笼能力稳固。

> **延伸关注点（暂未展开，可按需追问）**：
> 1. **资本开支计划**：关注后续年度预算。

<!-- BLOCK: baseline_and_valuation -->
- **常规业务支柱**。常规业务保持增长，近 4 季滚动（TTM）稳定 [1]。
- **费用控制与权益归属**。费用率保持温和，权益归属结构一致。
- **资本开支与资产安全**。净现金充足，流动性安全。
- **当前估值参考**：按当前收盘价与总股本计算市值与市盈率（PE），仅供客观对照，不构成买卖建议。

**已核实、影响不大的次要波动（确认全表已查明，不占用正文篇幅）**：
1. **利息收入微调**。随现金规模变化，不影响主业判断。
<!-- BLOCK: falsify_rows -->
| 1. 主业盈利能力 | 连续两季毛利率跌破 32% | FY2026 年报 | 重估盈利判断 |
| 2. 现金流转化 | 连续两季经营现金流低于净利 0.80 倍 | FY2026 年报 | 重估回款质量 |
<!-- BLOCK: silence_rows -->
| 口径切换 | 本期无 | 下期年报核实 |
<!-- BLOCK: prior_tracking -->
1. **上期费用跟踪**。本期费用平稳，下期继续观察。
""",
        encoding="utf-8",
    )

    out_reports = {}
    for ring, jpath in (("3r", j_3r), ("risk-scan", j_risk), ("teardown", j_td)):
        out_md = tmp_path / f"{market}_{ring}.md"
        h_proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "hydrate_report.py"),
                "--ring",
                ring,
                "--dossier",
                str(out_dir / "dossier.json"),
                "--judgment",
                str(jpath),
                "--out",
                str(out_md),
                "--mode",
                "local",
                "--run-lint",
                "--json",
            ],
            capture_output=True,
            text=True,
        )
        assert h_proc.returncode == 0, f"[{market}/{ring}] stderr={h_proc.stderr}\nstdout={h_proc.stdout}"
        res = json.loads(h_proc.stdout)
        assert res["ok"] is True, f"[{market}/{ring}] {res}"
        assert res["failed_codes"] == [], f"[{market}/{ring}] {res['lint']}"
        assert res["warn_codes"] == [], f"[{market}/{ring}] {res['lint']}"
        out_reports[ring] = out_md

    # Cross-ring check
    cr_proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPTS_DIR / "hydrate_report.py"),
            "--check-cross-ring",
            "--3r-report",
            str(out_reports["3r"]),
            "--risk-report",
            str(out_reports["risk-scan"]),
            "--teardown-report",
            str(out_reports["teardown"]),
            "--json",
        ],
        capture_output=True,
        text=True,
    )
    assert cr_proc.returncode == 0, cr_proc.stderr
    assert json.loads(cr_proc.stdout)["has_blocking_conflict"] is False
