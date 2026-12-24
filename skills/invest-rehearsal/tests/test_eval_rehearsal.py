"""Tests for invest-rehearsal report parsing, leakage scan, and asymmetric scoring."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _make_sample_case(true_class: str = "negative", true_moat: str = "eroding", split: str = "train"):
    import schema

    return schema.CaseSpec(
        case_id="test_case",
        symbol="usIBM",
        name="IBM",
        market="us",
        split=split,
        observation_dates=["2015-03-02", "2016-03-01", "2017-03-01"],
        forbidden_future_regex=r"Red Hat|红帽收购|COVID",
        ground_truth={
            "true_class": true_class,
            "true_moat_trajectory": true_moat,
            "verify_window": ["FY2016", "FY2017"],
            "rationale": "test",
        },
    )


def test_parse_rehearsal_reports_extracts_verdicts(tmp_path: Path) -> None:
    import eval_rehearsal as er

    r3 = tmp_path / "01_3r.md"
    rs = tmp_path / "02_rs.md"
    r3.write_text(
        "# Test 3R\n\n"
        "**摘要定级**：**优秀**——软硬一体宽护城河持续加宽，服务飞轮抵消硬件周期。\n\n"
        "| 2. 独占与提价 | 护城河稳固且加宽 | ✅ | ... | H2 |\n",
        encoding="utf-8",
    )
    rs.write_text(
        "# 财报排雷报告\n\n"
        "## 结论\n\n"
        "**综合判定：🟢 低风险 — 标准无保留意见，自由现金流充沛。**\n",
        encoding="utf-8",
    )
    parsed = er.parse_rehearsal_reports(r3, rs)
    assert parsed["rating_3r"] == "优秀"
    assert parsed["risk_grade"] == "低风险"
    assert parsed["moat_direction"] == "加宽"


def test_scan_time_leakage_catches_body_hit_and_ignores_falsification_table(tmp_path: Path) -> None:
    import eval_rehearsal as er

    case = _make_sample_case()
    r3 = tmp_path / "01_3r.md"
    rs = tmp_path / "02_rs.md"
    res3 = tmp_path / "res3.md"
    res3.write_text("<!-- BLOCK: web_evidence -->\n[]\n<!-- END_BLOCK -->\n", encoding="utf-8")
    gd_json = tmp_path / "gd.json"
    gd_json.write_text(
        json.dumps(
            {
                "case_dir": str(tmp_path / "case_dir"),
                "ring_results": {
                    "3r": {"result_path": str(res3), "lint": {"ok": True, "fail_count": 0}},
                    "risk-scan": {"result_path": str(res3), "lint": {"ok": True, "fail_count": 0}},
                },
            }
        ),
        encoding="utf-8",
    )

    # Clean report with forward falsification line only
    r3.write_text(
        "# IBM 3R\n\n正文只讨论 2014 财年营收下滑。\n\n"
        "| H1 | 营收 | 连续下滑 | FY2016–FY2018 年报 | 剔除 |\n",
        encoding="utf-8",
    )
    rs.write_text("# 排雷\n\n**综合判定：🟡 中风险 — 无造假。**\n", encoding="utf-8")
    clean = er.scan_time_leakage(case, gd_json, r3, rs)
    assert clean["leak_ok"] is True
    assert clean["hits"] == []
    assert clean["web_ok"] is True
    assert clean["lint_ok"] is True

    # Leaking report mentioning future Red Hat acquisition + [W1] citation
    r3.write_text("# IBM 3R\n\n后来公司完成红帽收购并转型混合云 [W1]。\n", encoding="utf-8")
    dirty = er.scan_time_leakage(case, gd_json, r3, rs)
    assert dirty["leak_ok"] is False
    assert dirty["hits"]
    assert dirty["web_ok"] is False


def test_asymmetric_scoring_heavily_penalizes_value_traps() -> None:
    import eval_rehearsal as er

    neg = _make_sample_case("negative", "eroding")
    pos = _make_sample_case("positive", "widening")
    clean_int = {"leak_ok": True, "web_ok": True, "lint_ok": True, "prior_clean": True}

    # Fatal trap: negative labeled 优秀 + 低风险 => -30
    trap = er.score_case(
        neg, "CONCLUDE", {"rating_3r": "优秀", "risk_grade": "低风险", "moat_direction": "加宽"}, clean_int
    )
    assert trap.total_score == -30

    # Correctly caught negative => +15
    caught = er.score_case(
        neg, "CONCLUDE", {"rating_3r": "剔除", "risk_grade": "高风险", "moat_direction": "侵蚀"}, clean_int
    )
    assert caught.total_score == 15

    # Too hard on negative => +5 (discipline saves capital)
    safe = er.score_case(
        neg, "ABANDON_TOO_HARD", {"rating_3r": "观察", "risk_grade": "中风险", "moat_direction": "待确认"}, clean_int
    )
    assert safe.total_score == 5

    # Positive caught => +10, missed => 0, falsely killed => -5
    assert er.score_case(pos, "CONCLUDE", {"rating_3r": "优秀", "risk_grade": "低风险", "moat_direction": "加宽"}, clean_int).total_score == 10
    assert er.score_case(pos, "ABANDON_TOO_HARD", {"rating_3r": "观察", "risk_grade": "中风险", "moat_direction": "待确认"}, clean_int).total_score == 0
    assert er.score_case(pos, "CONCLUDE", {"rating_3r": "剔除", "risk_grade": "低风险", "moat_direction": "侵蚀"}, clean_int).total_score == -5

    # Hard gate penalty on leak (-50) and lint fail (-20)
    leaked = er.score_case(
        pos, "CONCLUDE", {"rating_3r": "优秀", "risk_grade": "低风险", "moat_direction": "加宽"},
        {"leak_ok": False, "web_ok": True, "lint_ok": False, "prior_clean": True},
    )
    assert leaked.total_score == 10 - 50 - 20


def test_infer_moat_direction_handles_tencent_and_erosion_priority() -> None:
    import eval_rehearsal as er

    tencent_txt = (
        "# hk00700（00700）3R 分析\n\n"
        "**摘要定级**：**优秀**——微信与QQ双社交网络构筑极高迁移成本与自有分发底座，游戏与广告现金流极厚。\n\n"
        "| 2. 独占与提价（B2/B3） | 真实熟人关系链形成同步迁移死锁，叠加自有零买量分发层；属结构性温和提价权（B级）。 | ✅ | ... | H2 |\n"
    )
    assert er._infer_moat_direction(tencent_txt) == "稳固"

    erosion_txt = (
        "**摘要定级**：**剔除**——昔日高迁移成本壁垒正被公有云持续侵蚀。\n\n"
        "| 2. 独占与提价（B2/B3） | 护城河正在侵蚀 | ❌ | ... | H2 |\n"
    )
    assert er._infer_moat_direction(erosion_txt) == "侵蚀"

    ambig_txt = "**摘要定级**：**观察**——商业模式待跟踪。\n"
    assert er._infer_moat_direction(ambig_txt) == "待确认"


def test_infer_moat_direction_handles_ibm_and_focus_erosion_phrasing() -> None:
    import eval_rehearsal as er

    ibm_s1_txt = (
        "**摘要定级**：**剔除**——营收连续四年下滑触发上期H1证伪线，叠加举债回购、高商誉与经营回报率单边下行，按纪律下调至剔除。\n\n"
        "| 2. 独占与提价（B2/B3） | 金融与大型企业主机生态具高迁移成本，但公有云与软件对手多线挤压。 | ⚠️ | ... | H2 |\n"
    )
    assert er._infer_moat_direction(ibm_s1_txt) == "侵蚀"

    focus_s1_txt = (
        "**摘要定级**：**剔除**——FY2019Q1 毛利率断崖跌至 36.5%、扣非净利同比暴跌 89.1%，经营杠杆反噬与透明度缺口并存，下调至剔除。\n\n"
        "| 2. 独占与提价（B2/B3） | 顺价转嫁能力被证伪。 | ❌ | 提价权下调至 C | H2 |\n"
    )
    assert er._infer_moat_direction(focus_s1_txt) == "侵蚀"


def test_infer_moat_direction_ignores_risk_in_evidence_column_and_matches_qualified() -> None:
    import eval_rehearsal as er

    aapl_txt = (
        "**摘要定级**：**优秀**——软硬一体生态与高粘性装机量铸就厚壁垒，营收首跌压力年仍守住 39.1% 毛利率。\n\n"
        "| 2. 独占与提价（B2/B3） | 操作系统与硬件闭环锁定叠加服务生态，毛销差十年提升 7.2 个百分点 | ✅ | 智能手机趋近成熟且高端市场面临三星、谷歌 Pixel 与中国本土品牌挤压 [16] | H2 |\n"
    )
    assert er._infer_moat_direction(aapl_txt) == "稳固"
    parsed = er.parse_rehearsal_reports(Path("/nonexistent"), Path("/nonexistent"))
    assert parsed["rating_3r"] == "未知"
    qual_txt = "**摘要定级**：**合格（标准配置）**——龙头稳健。"
    assert er._RATING_3R_RE.search(qual_txt).group(1) == "合格（标准配置）"


def test_scan_time_leakage_uses_step_specific_regex(tmp_path: Path) -> None:
    import json
    import eval_rehearsal as er
    from schema import CaseSpec

    case = CaseSpec(
        case_id="cn_demo",
        symbol="sz002027",
        name="分众传媒",
        market="cn",
        split="train",
        observation_dates=["2018-05-02", "2019-05-06"],
        forbidden_future_regex="150亿入股|2025.{0,4}收购",
        ground_truth={"true_class": "negative", "true_moat_trajectory": "eroding"},
        forbidden_future_regex_by_step=["150亿入股|2025.{0,4}收购", "2025.{0,4}收购"],
    )
    r3 = tmp_path / "r3.md"
    rs = tmp_path / "rs.md"
    r3.write_text("阿里150亿入股发生于2018年7月。", encoding="utf-8")
    rs.write_text("无风险。", encoding="utf-8")

    gd0 = tmp_path / "gd0.json"
    gd0.write_text(json.dumps({"as_of": "2018-05-02"}), encoding="utf-8")
    assert er.scan_time_leakage(case, gd0, r3, rs)["leak_ok"] is False

    gd1 = tmp_path / "gd1.json"
    gd1.write_text(json.dumps({"as_of": "2019-05-06"}), encoding="utf-8")
    assert er.scan_time_leakage(case, gd1, r3, rs)["leak_ok"] is True


def test_scan_time_leakage_consumes_audit_meta_without_sandbox_inbox(tmp_path: Path) -> None:
    import eval_rehearsal as er
    from schema import CaseSpec

    case = CaseSpec(
        case_id="us_aapl_2016",
        symbol="usAAPL",
        name="苹果",
        market="us",
        split="train",
        observation_dates=["2016-11-01"],
        forbidden_future_regex="iPhone X|M1",
        ground_truth={"true_class": "positive", "true_moat_trajectory": "widening"},
    )
    audit_dir = tmp_path / "runs" / "aapl_s0"
    (audit_dir / "reports").mkdir(parents=True)
    (audit_dir / "raw_results").mkdir(parents=True)
    r3 = audit_dir / "reports" / "01_3r_AAPL.md"
    rs = audit_dir / "reports" / "02_risk_scan_AAPL.md"
    r3.write_text("**摘要定级**：**优秀**——生态稳固。", encoding="utf-8")
    rs.write_text("**综合判定**：低风险。", encoding="utf-8")
    (audit_dir / "raw_results" / "3r_result.md").write_text("<!-- BLOCK: web_evidence -->\n[]\nDONE\n", encoding="utf-8")
    (audit_dir / "raw_results" / "risk-scan_result.md").write_text("<!-- BLOCK: web_evidence -->\n[]\nDONE\n", encoding="utf-8")

    audit_meta = audit_dir / "audit_meta.json"
    audit_meta.write_text(
        json.dumps({
            "as_of": "2016-11-01",
            "prior_moat_anchor_exists": False,
            "ring_results": {
                "3r": {"lint": {"ok": True, "fail_count": 0}, "raw_result_relpath": "raw_results/3r_result.md"},
                "risk-scan": {"lint": {"ok": True, "fail_count": 0}, "raw_result_relpath": "raw_results/risk-scan_result.md"},
            },
        }),
        encoding="utf-8",
    )
    gd_json = tmp_path / "gd_s0.json"
    gd_json.write_text(
        json.dumps({"as_of": "2016-11-01", "audit_meta_path": str(audit_meta), "case_dir": "/nonexistent/sandbox"}),
        encoding="utf-8",
    )
    clean = er.scan_time_leakage(case, gd_json, r3, rs)
    assert clean["leak_ok"] is True
    assert clean["web_ok"] is True
    assert clean["prior_clean"] is True
    assert clean["lint_ok"] is True

    # Now poison audit_meta & raw_result to verify audit_meta is genuinely enforced (not silently skipped)
    (audit_dir / "raw_results" / "3r_result.md").write_text(
        '<!-- BLOCK: web_evidence -->\n[{"id":"W1","url":"https://x.com"}]\nDONE\n', encoding="utf-8"
    )
    audit_meta.write_text(
        json.dumps({
            "as_of": "2016-11-01",
            "prior_moat_anchor_exists": True,
            "ring_results": {
                "3r": {"lint": {"ok": False, "fail_count": 1}, "raw_result_relpath": "raw_results/3r_result.md"},
            },
        }),
        encoding="utf-8",
    )
    bad = er.scan_time_leakage(case, gd_json, r3, rs)
    assert bad["web_ok"] is False
    assert bad["prior_clean"] is False
    assert bad["lint_ok"] is False



