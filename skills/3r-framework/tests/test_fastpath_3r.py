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
