"""invest-shared 三大下沉引擎独立单测：path_checker / market_base / report_lint（Python 3.10 兼容）。"""
import json
import re
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import market_base  # noqa: E402
import path_checker  # noqa: E402
import report_lint  # noqa: E402


# ─────────────────────────── path_checker.py ───────────────────────────

def test_path_checker_collect_paths_captures_all_groups_and_skips_placeholders():
    text = (
        "参见 ../invest-shared/data-bundle.md、../../invest-shared/standard-fields.json、"
        "data-requirements.md、../data-requirements.md、markets/cn/requirements.md、"
        "references/rules.md、adapters/heavy-asset-g3.md、templates/report.md、scripts/run.py、calculators/calc.py、"
        "examples/sample.json、tests/test_a.py、cases/a.md、profiles/p.md、"
        "误写 shared/attribution-protocol.md、占位 scripts/<x>.py 和 templates/{y}.md"
    )
    got = path_checker.collect_paths(text)
    expected = [
        "../../invest-shared/standard-fields.json",
        "../data-requirements.md",
        "../invest-shared/data-bundle.md",
        "adapters/heavy-asset-g3.md",
        "calculators/calc.py",
        "cases/a.md",
        "data-requirements.md",
        "examples/sample.json",
        "markets/cn/requirements.md",
        "profiles/p.md",
        "references/rules.md",
        "scripts/run.py",
        "shared/attribution-protocol.md",
        "templates/report.md",
        "tests/test_a.py",
    ]
    assert got == expected

    custom_re = re.compile(r"custom/[\w.-]+\.txt")
    assert path_checker.collect_paths("custom/a.txt scripts/b.py custom/<x>.txt", path_re=custom_re) == [
        "custom/a.txt"
    ]


def test_path_checker_resolve_base_prefers_doc_dir_then_skill_dir(tmp_path):
    skill_dir = tmp_path / "demo-skill"
    (skill_dir / "markets" / "cn").mkdir(parents=True)
    (skill_dir / "references").mkdir(parents=True)
    doc = skill_dir / "markets" / "cn" / "requirements.md"
    doc.write_text("", encoding="utf-8")
    root_req = skill_dir / "data-requirements.md"
    root_req.write_text("", encoding="utf-8")
    ref_doc = skill_dir / "references" / "guide.md"
    ref_doc.write_text("", encoding="utf-8")

    # 相对子目录文档存在的路径 → 优先按 doc_path.parent 解析
    assert path_checker.resolve_base("../../data-requirements.md", skill_dir, doc_path=doc) == root_req.resolve()
    # 相对子目录文档不存在、但相对 skill_dir 存在 → 回退 skill_dir
    assert path_checker.resolve_base("references/guide.md", skill_dir, doc_path=doc) == ref_doc.resolve()
    # doc_path=None → 直接按 skill_dir 解析
    assert path_checker.resolve_base("data-requirements.md", skill_dir) == root_req.resolve()


def test_path_checker_check_file_and_run_cli(tmp_path, capsys):
    skill_dir = tmp_path / "demo-skill"
    (skill_dir / "scripts").mkdir(parents=True)
    (skill_dir / "scripts" / "ok.py").write_text("# ok\n", encoding="utf-8")
    skill_md = skill_dir / "SKILL.md"
    skill_md.write_text("scripts/ok.py\nscripts/miss.py\nscripts/ignored.py\n", encoding="utf-8")
    sub_md = skill_dir / "data-requirements.md"
    sub_md.write_text("scripts/ok.py\n", encoding="utf-8")

    # allowed_missing 生效，未在白名单的 miss 报错
    ok_cnt, miss_cnt = path_checker.check_file(
        skill_md, skill_dir, label="SKILL.md", allowed_missing=("scripts/ignored.py",)
    )
    assert (ok_cnt, miss_cnt) == (1, 1)
    out = capsys.readouterr().out
    assert "OK  SKILL.md: scripts/ok.py" in out
    assert "MISS SKILL.md: scripts/miss.py" in out

    # --all-docs 遇到缺失文档也记 MISS 并 exit 1
    code = path_checker.run_cli(
        skill_dir,
        all_docs=("SKILL.md", "data-requirements.md", "missing.md"),
        allowed_missing=("scripts/ignored.py",),
        argv=["--all-docs"],
    )
    assert code == 1
    out2 = capsys.readouterr().out
    assert "MISS missing.md (文档不存在)" in out2
    assert "SUMMARY: OK=2 MISS=2" in out2

    # 全合规时 exit 0
    skill_md.write_text("scripts/ok.py\n", encoding="utf-8")
    code_ok = path_checker.run_cli(
        skill_dir,
        all_docs=("SKILL.md", "data-requirements.md"),
        argv=["--all-docs"],
    )
    assert code_ok == 0
    assert "SUMMARY: OK=2 MISS=0" in capsys.readouterr().out


# ─────────────────────────── market_base.py ───────────────────────────

DEMO_SPECS = {
    "cn": {"market": "cn", "require_fiscal_year_end": False, "requirements_relpath": "markets/cn/requirements.md"},
    "hk": {"market": "hk", "require_fiscal_year_end": False, "requirements_relpath": "markets/hk/requirements.md"},
    "us": {"market": "us", "require_fiscal_year_end": True, "requirements_relpath": "markets/us/requirements.md"},
}


def test_market_base_pure_helpers(tmp_path):
    assert market_base.SUPPORTED_MARKETS == ("cn", "hk", "us")
    assert market_base.normalize_market(None) == "cn"
    assert market_base.normalize_market("  HK ") == "hk"
    assert market_base.normalize_market("", default="us") == "us"

    assert market_base.get_market_spec(DEMO_SPECS, " US ")["market"] == "us"
    with pytest.raises(ValueError, match="不支持的市场"):
        market_base.get_market_spec(DEMO_SPECS, "jp")

    assert market_base.requirements_path_for(tmp_path, DEMO_SPECS, "hk") == (
        tmp_path / "markets" / "hk" / "requirements.md"
    )

    assert market_base.currency_unit_suffix("CNY") == "亿"
    assert market_base.currency_unit_suffix("") == "亿"
    assert market_base.currency_unit_suffix(None) == "亿"
    assert market_base.currency_unit_suffix("usd") == "亿 USD"
    assert market_base.currency_unit_suffix("HKD") == "亿 HKD"

    assert market_base.infer_market_from_code("600519") == "cn"
    assert market_base.infer_market_from_code("SH600519") == "cn"
    assert market_base.infer_market_from_code("00700") == "hk"
    assert market_base.infer_market_from_code("00700.HK") == "hk"
    assert market_base.infer_market_from_code("hk00700") == "hk"
    assert market_base.infer_market_from_code("AAPL") == "us"
    assert market_base.infer_market_from_code("usBRK.B") == "us"
    assert market_base.infer_market_from_code("") is None
    assert market_base.infer_market_from_code(None) is None


def test_market_base_run_validate_market_validation_errors(tmp_path, capsys):
    skill_dir = tmp_path / "skill"
    skill_dir.mkdir()

    # 1) 文件不存在 → exit 1
    assert market_base.run_validate_market(
        skill_dir, "demo", DEMO_SPECS, lambda: SCRIPTS_DIR, argv=[str(tmp_path / "nope.json")]
    ) == 1
    assert "找不到数据包文件" in capsys.readouterr().err

    # 2) 非法 JSON → exit 1
    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{bad", encoding="utf-8")
    assert market_base.run_validate_market(
        skill_dir, "demo", DEMO_SPECS, lambda: SCRIPTS_DIR, argv=[str(bad_json)]
    ) == 1
    assert "读取数据包 JSON 失败" in capsys.readouterr().err

    # 3) 缺 meta.market / 未知市场 → exit 1
    no_mkt = tmp_path / "no_mkt.json"
    no_mkt.write_text(json.dumps({"meta": {}}), encoding="utf-8")
    assert market_base.run_validate_market(
        skill_dir, "demo", DEMO_SPECS, lambda: SCRIPTS_DIR, argv=[str(no_mkt)]
    ) == 1
    assert "meta.market" in capsys.readouterr().err

    bad_mkt = tmp_path / "bad_mkt.json"
    bad_mkt.write_text(json.dumps({"meta": {"market": "jp"}}), encoding="utf-8")
    assert market_base.run_validate_market(
        skill_dir, "demo", DEMO_SPECS, lambda: SCRIPTS_DIR, argv=[str(bad_mkt)]
    ) == 1
    assert "不支持的市场" in capsys.readouterr().err

    # 4) us 缺 fiscal_year_end → exit 1
    us_no_fye = tmp_path / "us_no_fye.json"
    us_no_fye.write_text(json.dumps({"meta": {"market": "us"}}), encoding="utf-8")
    assert market_base.run_validate_market(
        skill_dir, "demo", DEMO_SPECS, lambda: SCRIPTS_DIR, argv=[str(us_no_fye)]
    ) == 1
    assert "fiscal_year_end" in capsys.readouterr().err

    # 5) 缺 validate_bundle.py 或 shared_scripts_dir_fn 抛 RuntimeError → exit 2 且 stderr 含 INVEST_SHARED_HOME
    cn_ok = tmp_path / "cn.json"
    cn_ok.write_text(json.dumps({"meta": {"market": "cn"}}), encoding="utf-8")
    empty_shared = tmp_path / "empty_shared"
    empty_shared.mkdir()
    assert market_base.run_validate_market(
        skill_dir, "demo", DEMO_SPECS, lambda: empty_shared, argv=[str(cn_ok)]
    ) == 2
    assert "INVEST_SHARED_HOME" in capsys.readouterr().err

    def raise_missing():
        raise RuntimeError("请设置 INVEST_SHARED_HOME")

    assert market_base.run_validate_market(
        skill_dir, "demo", DEMO_SPECS, raise_missing, argv=[str(cn_ok)]
    ) == 2
    assert "INVEST_SHARED_HOME" in capsys.readouterr().err


def test_market_base_run_validate_market_forwards_requirements_and_extra(tmp_path):
    skill_dir = tmp_path / "skill"
    req = skill_dir / "markets" / "us" / "requirements.md"
    req.parent.mkdir(parents=True)
    req.write_text("# dummy\n", encoding="utf-8")

    fake_shared = tmp_path / "shared"
    fake_shared.mkdir()
    capture_file = tmp_path / "captured.json"
    (fake_shared / "validate_bundle.py").write_text(
        "import json, sys\n"
        f"open({str(capture_file)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )

    bundle = tmp_path / "us.json"
    bundle.write_text(json.dumps({"meta": {"market": "us", "fiscal_year_end": "09-27"}}), encoding="utf-8")
    code = market_base.run_validate_market(
        skill_dir,
        "demo",
        DEMO_SPECS,
        lambda: fake_shared,
        argv=[str(bundle), "--json", "--strict"],
    )
    assert code == 0
    argv_seen = json.loads(capture_file.read_text(encoding="utf-8"))
    assert argv_seen == [str(bundle), "--requirements", str(req), "--json", "--strict"]


# ─────────────────────────── report_lint.py ───────────────────────────

def test_report_lint_markdown_helpers():
    assert report_lint.strip_parens("营收（含税）100 USD (est)") == "营收100 USD "

    lines = [
        "# 报告标题",
        "## 一、概览",
        "正文",
        "### 1.1 子节",
        "子内容",
        "## 附录：估值计算与复核留痕",
        "| 指标 | 数值 |",
        "| --- | --- |",
        "| PE | 12.0 |",
        "| PB | 2.1 |",
        "## 结束",
    ]
    si, sj = report_lint.find_heading_section(lines, re.compile(r"概览"))
    assert (si, sj) == (1, 5)
    assert report_lint.find_heading_section(lines, re.compile(r"不存在")) == (-1, -1)

    vi, vj = report_lint.find_heading_section(lines, re.compile(r"附录"))
    assert report_lint.count_table_data_rows(lines[vi + 1:vj]) == 2
    assert report_lint.PYSCRIPT_RE.findall("运行 scripts/calc_verify.py 与 dcf.py") == [
        "scripts/calc_verify.py",
        "dcf.py",
    ]


def test_report_lint_load_and_format_and_cli(tmp_path, capsys):
    mod_file = tmp_path / "my_assert.py"
    mod_file.write_text("TAG = 'ok'\n", encoding="utf-8")
    loaded = report_lint.load_assertions_module(mod_file, "_test_shared_engines_assert")
    assert loaded.TAG == "ok"
    assert report_lint.load_assertions_module(mod_file, "_test_shared_engines_assert") is loaded

    results = [
        ("T1", "PASS", "ok desc"),
        ("F2", "WARN", "缺 emoji"),
        ("V1", "SKIP", "已跳过"),
    ]
    text, code = report_lint.format_lint_results(results, as_json=False)
    assert code == 0
    assert "PASS  T1\n" in text
    assert "WARN  F2 缺 emoji" in text
    assert "LINT: PASS=1 FAIL=0 SKIP=1 WARN=1 exit=0" in text

    fail_text, fail_code = report_lint.format_lint_results(
        results + [("S1", "FAIL", "违例")], as_json=True
    )
    assert fail_code == 1
    parsed = json.loads(fail_text)
    assert [x["code"] for x in parsed] == ["T1", "F2", "V1", "S1"]

    # run_lint_cli: mode 分支与 charts 分支
    md = tmp_path / "r.md"
    md.write_text("# hi\n", encoding="utf-8")
    seen_calls = []

    def check_mode(txt, mode="cloud"):
        seen_calls.append((txt, mode))
        return [("S1", "PASS", "ok")]

    assert report_lint.run_lint_cli(check_mode, "demo", with_mode=True, argv=["--md", str(md), "--mode", "local"]) == 0
    assert seen_calls[-1][1] == "local"
    assert "LINT: PASS=1 FAIL=0 SKIP=0 exit=0" in capsys.readouterr().out

    charts = tmp_path / "CHARTS-demo.md"
    charts.write_text("- 图\n", encoding="utf-8")

    def check_charts(txt, charts_exists, skip_fieldwork=False, **kwargs):
        seen_calls.append((charts_exists, skip_fieldwork, kwargs["charts_optional"], kwargs["h8_mode"]))
        return [("F2", "PASS" if charts_exists else "FAIL", "ok")]

    assert report_lint.run_lint_cli(
        check_charts,
        "demo-et",
        with_mode=False,
        with_charts=True,
        argv=["--md", str(md), "--skip-fieldwork"],
    ) == 0
    assert seen_calls[-1] == (True, True, True, "skip")
    capsys.readouterr()


def test_triage_check_exit_code_escalates_on_two_doubts():
    import triage_check

    assert triage_check._exit_code([], []) == 0
    assert triage_check._exit_code([], [("疑点", "R2", 1, "x")]) == 0
    assert triage_check._exit_code([], [("疑点", "R2", 1, "x"), ("疑点", "R4", 2, "y")]) == 1
    assert triage_check._exit_code([("硬伤", "R1", 1, "x")], []) == 2
    assert triage_check._exit_code(
        [("硬伤", "R1", 1, "x")],
        [("疑点", "R2", 1, "x"), ("疑点", "R4", 2, "y")],
    ) == 3


# ─────────────────────────── 术语缩写与内部编号首现扫描 ───────────────────────────

def test_scan_unexplained_abbreviations_catches_bare_delayed_unpaired_and_ids():
    md = "\n".join([
        "# 测试公司 2026Q3 拆解",
        "",
        "核心指标：DSO 106.1 天，SAMR 调查，HTM 理财，RevPAR 承压，TTM 利润 100 亿，OCF 80 亿，FCF 60 亿，YoY +5%，QoQ +2%。",
        "前文写股权激励费用 12 亿元（未配缩写）。后面突然出现 9M SBC 为 12 亿元。",
        "图1 副标题：CT-03 与 CT-007 及 R066 指标表现。",
        "后续第 40 行才补写应收账款周转天数（DSO）106.1 天。",
    ])
    hits = report_lint.scan_unexplained_abbreviations(md, is_html=False)
    tokens = {h["token"]: h for h in hits}
    for tok in ("DSO", "SAMR", "HTM", "RevPAR", "TTM", "OCF", "FCF", "YoY", "QoQ", "SBC"):
        assert tok in tokens, f"未检出裸缩写 {tok}: {hits}"
        assert tokens[tok]["kind"] == "abbr"
    assert tokens["DSO"]["line"] == 3  # 延后在第 6 行补释义仍必须报错在第 3 行
    assert tokens["SBC"]["line"] == 4
    for tid in ("CT-03", "CT-007", "R066"):
        assert tid in tokens, f"未检出内部编号 {tid}: {hits}"
        assert tokens[tid]["kind"] == "internal_id"
        assert tokens[tid]["line"] == 5


def test_scan_unexplained_abbreviations_allows_glossed_and_exempt_tokens():
    md = "\n".join([
        "# 测试公司 2026Q3 拆解",
        "",
        "应收账款周转天数（DSO）为 106.1 天；后续正文再次提及 DSO 回落不重复告警。",
        "近 4 季滚动（TTM）营业收入 132 亿元；此后 TTM 水位保持稳健。",
        "非通用会计准则（Non-GAAP）净利润 20 亿元，股权激励费用（SBC）12 亿元。",
        "遵循 ASC-606 与 IFRS-16 准则，参考 FY-2026、20-F、10-Q；币种 CNY/HKD/USD；来源【L1】【L3-核】。",
        "台账跟踪编号 CT-03 用于跟踪后续兑现。",
        "详见 https://example.com/DSO/CT-03 或 report_DSO.txt。",
        "```python",
        "DSO = 100  # CT-99 inside fenced code",
        "```",
        "",
        "## 六、资料链接与自算留痕",
        "- 原文文件：09961_SAMR_RevPAR.txt，含 HTM 与 CT-08。",
        "",
        "## 免责声明",
        "- 注：FCF 与 OCF 仅为口径缩写。",
    ])
    hits = report_lint.scan_unexplained_abbreviations(md, is_html=False)
    assert hits == [], f"合法首现释义或豁免场景出现误报: {hits}"


def test_scan_unexplained_abbreviations_html_and_cli(tmp_path):
    import subprocess

    html = "\n".join([
        "<!DOCTYPE html><html><head><title>DSO</title>",
        "<style>.dso { content: \"DSO\"; } /* CT-99 */</style>",
        "<script>const sbc = 'SBC';</script>",
        "</head><body>",
        "<div class='kpi'>DSO 106.1 天</div>",
        "<table><tr><td>应收账款周转天数（DSO）</td><td>106.1</td></tr></table>",
        "<svg><text>CT-03 趋势图</text></svg>",
        "<h2>六、资料链接与自算留痕</h2>",
        "<p>SAMR_2026Q3.txt 中的 HTM 与 RevPAR 记录。</p>",
        "</body></html>",
    ])
    hits = report_lint.scan_unexplained_abbreviations(html, is_html=True)
    by_tok = {h["token"]: h for h in hits}
    assert "DSO" in by_tok and by_tok["DSO"]["line"] == 5
    assert "CT-03" in by_tok and by_tok["CT-03"]["line"] == 7
    assert "SAMR" not in by_tok
    assert "HTM" not in by_tok
    assert "SBC" not in by_tok

    html_file = tmp_path / "sample.html"
    html_file.write_text(html, encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / "report_lint.py"), "--check-abbr", str(html_file), "--json"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert {row["token"] for row in payload} == {"DSO", "CT-03"}


def test_check_w1_abbreviations_pass_warn_and_html_mode():
    clean_events = []
    report_lint.check_w1_abbreviations(
        "# 报告\n\n应收账款周转天数（DSO）106 天。\n",
        lambda st, code, desc: clean_events.append((code, st, desc)),
        is_html=False,
        code="W1",
    )
    assert clean_events == [("W1", "PASS", "常见英文缩写与内部编号首现释义规范（0 处裸现）")]

    # HTML PASS 带 HTML 前缀；超过 12 处命中附 "等共 N 处" 截断提示
    html_clean = []
    report_lint.check_w1_abbreviations(
        "<html><body><p>自由现金流（FCF）稳定。</p></body></html>",
        lambda st, code, desc: html_clean.append((code, st, desc)),
        is_html=True,
        code="W1-HTML",
    )
    assert html_clean == [("W1-HTML", "PASS", "HTML 常见英文缩写与内部编号首现释义规范（0 处裸现）")]

    many_tokens = " ".join([
        "DSO", "DIO", "DPO", "TTM", "OCF", "FCF", "SBC",
        "HTM", "RevPAR", "SAMR", "EBITDA", "EBIT", "CapEx", "CT-03",
    ])
    warn_events = []
    report_lint.check_w1_abbreviations(
        f"<p>{many_tokens}</p>",
        lambda st, code, desc: warn_events.append((code, st, desc)),
        is_html=True,
        code="W1",
    )
    assert len(warn_events) == 1
    code, st, desc = warn_events[0]
    assert code == "W1" and st == "WARN"
    assert "检出 14 处" in desc
    assert "等共 14 处" in desc


def test_run_lint_cli_with_html_standalone_combined_and_missing_args(tmp_path, capsys):
    md = tmp_path / "r.md"
    md.write_text("# 报告\n\n自由现金流（FCF）健康。\n", encoding="utf-8")
    bad_html = tmp_path / "bad.html"
    bad_html.write_text(
        "<html><body><div class='kpi'>DSO 88 天</div><svg><text>CT-03 指标</text></svg></body></html>",
        encoding="utf-8",
    )

    def fake_check(txt, mode="cloud"):
        return [("S1", "PASS", f"ok:{mode}")]

    # 1) 独立 --html -> W1 WARN, exit 0
    rc_only_html = report_lint.run_lint_cli(
        fake_check,
        "demo",
        with_mode=True,
        with_html=True,
        argv=["--html", str(bad_html), "--json"],
    )
    assert rc_only_html == 0
    rows_only = json.loads(capsys.readouterr().out)
    assert [r["code"] for r in rows_only] == ["W1"]
    assert rows_only[0]["status"] == "WARN"
    assert "DSO@L1" in rows_only[0]["desc"] and "CT-03@L1" in rows_only[0]["desc"]

    # 2) --md + --html -> 业务断言 + W1-HTML
    rc_both = report_lint.run_lint_cli(
        fake_check,
        "demo",
        with_mode=True,
        with_html=True,
        argv=["--md", str(md), "--html", str(bad_html), "--mode", "local", "--json"],
    )
    assert rc_both == 0
    rows_both = json.loads(capsys.readouterr().out)
    assert [(r["code"], r["status"]) for r in rows_both] == [("S1", "PASS"), ("W1-HTML", "WARN")]

    # 3) 既无 --md 也无 --html -> argparse 退出码 2
    with pytest.raises(SystemExit) as exc:
        report_lint.run_lint_cli(fake_check, "demo", with_mode=True, with_html=True, argv=[])
    assert exc.value.code == 2


