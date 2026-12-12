"""云端稿交付形态：lint_report 支持 v4 示范稿、手算台账与 calc_verify.py 实算留痕，并检验 Q1–Q3、H7 与 W1/W2。"""
import re
import subprocess
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_DIR / "scripts" / "lint_report.py"
SAMPLE = SKILL_DIR / "examples" / "cloud-report-sample.md"


def run(md, *extra):
    return subprocess.run([sys.executable, str(SCRIPT), "--md", str(md), *extra],
                          capture_output=True, text=True)


def test_cloud_sample_passes_lint_with_ledger_and_ste():
    proc = run(SAMPLE)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PASS  F3" in proc.stdout
    for code in ("H1", "H3", "H4", "H5", "H7", "Q1", "Q2", "Q3", "W1", "W2"):
        assert f"PASS  {code}" in proc.stdout, proc.stdout
    assert "WARN" not in proc.stdout, proc.stdout
    assert "手算台账" in SAMPLE.read_text(encoding="utf-8")


def test_cloud_sample_is_really_script_free_in_sources_section():
    """样例走手算台账示范路径，「### 3.3 数据引用索引与验算记录」节不得出现 *.py。"""
    text = SAMPLE.read_text(encoding="utf-8")
    sec = text.split("### 3.3")[1]
    assert ".py" not in sec


def test_cloud_mode_rejects_bare_script_claim_without_formula(tmp_path):
    """仅声称执行 calc_verify.py 但缺少可复核算式 → 云端模式必须 FAIL 并点名脚本。"""
    text = SAMPLE.read_text(encoding="utf-8")
    head, _ = text.split("### 3.3", 1)
    bad = head + "### 3.3 数据引用索引与验算记录\n\n- 自算：`python3 scripts/calc_verify.py bundle.json`\n"
    p = tmp_path / "bad.md"
    p.write_text(bad, encoding="utf-8")
    proc = run(p)
    assert proc.returncode == 1
    assert "F3" in proc.stdout and "calc_verify.py" in proc.stdout


def test_cloud_mode_accepts_calc_verify_with_formula(tmp_path):
    """实跑 calc_verify.py：命令（含输入 JSON）+ 可复核算式 → PASS。"""
    text = SAMPLE.read_text(encoding="utf-8")
    head, _ = text.split("### 3.3", 1)
    good = (
        head
        + "### 3.3 数据引用索引与验算记录\n\n"
        + "- 命令：`python3 scripts/calc_verify.py raw_inputs.json --period FY2026Q3`\n"
        + "- 算式：毛利率 = (100.00 - 62.00) / 100.00 = 38.00%\n"
    )
    p = tmp_path / "good.md"
    p.write_text(good, encoding="utf-8")
    proc = run(p)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PASS  F3" in proc.stdout


def test_cloud_sample_substance_gates_and_ste_warning(tmp_path):
    """破坏实质门（Q1/Q2/Q3/H7）均须 exit 1；注入 STE 黑话/弱动词应触发非阻断 WARN W2。"""
    base = SAMPLE.read_text(encoding="utf-8")

    # 1) 替换正文所有单季尺度关键词 → 仅 Q1 FAIL
    no_sq = re.sub(r"单季|(?<![0-9A-Za-z])Q[1-4](?![0-9])", "当期", base)
    p1 = tmp_path / "no_sq.md"
    p1.write_text(no_sq, encoding="utf-8")
    r1 = run(p1)
    assert r1.returncode == 1 and "FAIL  Q1" in r1.stdout

    # 1b) 去掉经营 TTM 尺度（仅留估值句动态市盈率（TTM））→ Q1 FAIL
    no_ttm = re.sub(r"TTM|近\s*4\s*季|滚动", "累计", base).replace(
        "动态市盈率（累计）为 11.19 倍",
        "动态市盈率（TTM）为 11.19 倍",
    )
    p1b = tmp_path / "no_ttm.md"
    p1b.write_text(no_ttm, encoding="utf-8")
    r1b = run(p1b)
    assert r1b.returncode == 1 and "FAIL  Q1" in r1b.stdout and "TTM" in r1b.stdout

    # 2) 抽掉一手出处锚点 → Q2 FAIL
    no_src = re.sub(r"第三季度报告|三季报|年报|公告|合并利润表|合并现金流量表|合并资产负债表|利润表|现金流量表|资产负债表|经营数据|成本附注|成本构成附注|产销量表|附注|章节", "公开材料", base)
    p2 = tmp_path / "no_src.md"
    p2.write_text(no_src, encoding="utf-8")
    r2 = run(p2)
    assert r2.returncode == 1 and "FAIL  Q2" in r2.stdout

    # 3) 沉默块写裸「数据不足」→ Q3 FAIL
    sil_head, _ = base.split("**管理层沉默登记**", 1)
    sec32_tail = "\n\n### 3.2" + base.split("### 3.2", 1)[1]
    lazy_q3 = (
        sil_head
        + "**管理层沉默登记**：\n\n| 沉默类别 | 具体事实与对比 | 下期核实方式 |\n|---|---|---|\n| 成本 | 数据不足 | 等年报 |"
        + sec32_tail
    )
    p3 = tmp_path / "lazy_q3.md"
    p3.write_text(lazy_q3, encoding="utf-8")
    r3 = run(p3)
    assert r3.returncode == 1 and "FAIL  Q3" in r3.stdout

    # 4) 证伪表全改为空话（无量化阈值）→ H7 FAIL
    f_head = base.split("**判断—证伪对照表", 1)[0]
    sil_tail = "\n\n**管理层沉默登记**" + base.split("**管理层沉默登记**", 1)[1]
    vague_h7 = (
        f_head
        + "**判断—证伪对照表**：\n\n| 核心判断 | 量化作废条件 | 观察时点 | 触发后动作 |\n|---|---|---|---|\n"
        + "| 1 | 若需求意外转暖 | 明年 | 调整 |\n| 2 | 若成本好转 | 明年 | 调整 |\n| 3 | 若现金流转差 | 下季报 | 调整 |"
        + sil_tail
    )
    p4 = tmp_path / "vague_h7.md"
    p4.write_text(vague_h7, encoding="utf-8")
    r4 = run(p4)
    assert r4.returncode == 1 and "FAIL  H7" in r4.stdout

    # 5) 注入 STE 违规词（被/弱动词/黑话）→ WARN W2 且 exit 0
    ste_bad = base.replace("产品品牌壁垒未受损害。", "产品现金牛壁垒呈现出明显阵痛并被大幅削弱。")
    p5 = tmp_path / "ste_bad.md"
    p5.write_text(ste_bad, encoding="utf-8")
    r5 = run(p5)
    assert r5.returncode == 0, r5.stdout + r5.stderr
    assert "WARN  W2" in r5.stdout
