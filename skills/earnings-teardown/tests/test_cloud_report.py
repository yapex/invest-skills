"""云端稿交付形态：lint_report 支持手算台账与 calc_verify.py 实算留痕双正证据，并检验 Q1–Q3 与 H7 实质门。"""
import re
import subprocess
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_DIR / "scripts" / "lint_report.py"
SAMPLE = SKILL_DIR / "examples" / "cloud-report-sample.md"


def run(md, *extra):
    return subprocess.run([sys.executable, str(SCRIPT), "--md", str(md), *extra],
                          capture_output=True, text=True)


def test_cloud_sample_passes_lint_with_ledger():
    proc = run(SAMPLE)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PASS  F3" in proc.stdout
    for code in ("H1", "H3", "H4", "H5", "H7", "Q1", "Q2", "Q3", "W1"):
        assert f"PASS  {code}" in proc.stdout, proc.stdout
    assert "手算台账" in SAMPLE.read_text(encoding="utf-8")


def test_cloud_sample_is_really_script_free_in_sources_section():
    """样例走手算台账示范路径，「六、资料链接与自算留痕」节不得出现 *.py。"""
    text = SAMPLE.read_text(encoding="utf-8")
    sec = text.split("## 六、")[1]
    assert ".py" not in sec


def test_cloud_mode_rejects_bare_script_claim_without_formula(tmp_path):
    """仅声称执行 calc_verify.py 但缺少可复核算式 → 云端模式必须 FAIL 并点名脚本。"""
    text = SAMPLE.read_text(encoding="utf-8")
    head, _ = text.split("## 六、", 1)
    bad = head + "## 六、资料链接与自算留痕\n\n- 自算：`python3 scripts/calc_verify.py bundle.json`\n"
    p = tmp_path / "bad.md"
    p.write_text(bad, encoding="utf-8")
    proc = run(p)
    assert proc.returncode == 1
    assert "F3" in proc.stdout and "calc_verify.py" in proc.stdout


def test_cloud_mode_accepts_calc_verify_with_formula(tmp_path):
    """实跑 calc_verify.py：命令（含输入 JSON）+ 可复核算式 → PASS。"""
    text = SAMPLE.read_text(encoding="utf-8")
    head, _ = text.split("## 六、", 1)
    good = (
        head
        + "## 六、资料链接与自算留痕\n\n"
        + "- 命令：`python3 scripts/calc_verify.py raw_inputs.json --period FY2026Q3`\n"
        + "- 算式：毛利率 = (100.00 - 62.00) / 100.00 = 38.00%\n"
    )
    p = tmp_path / "good.md"
    p.write_text(good, encoding="utf-8")
    proc = run(p)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "PASS  F3" in proc.stdout


def test_cloud_sample_substance_gates_catch_tampered_drafts(tmp_path):
    """破坏任一实质门（Q1 单季数字 / Q2 一手出处 / Q3 沉默闭环 / H7 量化阈值）均须 exit 1。"""
    base = SAMPLE.read_text(encoding="utf-8")

    # 1) 替换正文所有单季尺度关键词 → 仅 Q1 FAIL
    no_sq = re.sub(r"单季|(?<![0-9A-Za-z])Q[1-4](?![0-9])", "当期", base)
    p1 = tmp_path / "no_sq.md"
    p1.write_text(no_sq, encoding="utf-8")
    r1 = run(p1)
    assert r1.returncode == 1 and "FAIL  Q1" in r1.stdout

    # 1b) 去掉经营 TTM 尺度（仅留估值节 TTM PE）→ Q1 FAIL
    body_part, val_part = base.split("## 四、估值快照", 1)
    no_ttm = re.sub(r"TTM|近\s*4\s*季|滚动", "累计", body_part) + "## 四、估值快照" + val_part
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

    # 3) 沉默节写裸「数据不足」→ Q3 FAIL
    lazy_q3 = base.split("### 5.2")[0] + "### 5.2 沉默登记与未答之问\n\n| 问题 | 原因 | 建议 |\n|---|---|---|\n| 成本 | 数据不足 | 等年报 |\n\n## 六、" + base.split("## 六、", 1)[1]
    p3 = tmp_path / "lazy_q3.md"
    p3.write_text(lazy_q3, encoding="utf-8")
    r3 = run(p3)
    assert r3.returncode == 1 and "FAIL  Q3" in r3.stdout

    # 4) 证伪表全改为空话（无量化阈值）→ H7 FAIL
    vague_h7 = (
        base.split("### 5.1")[0]
        + "### 5.1 判断—证伪对照表\n\n| 判断 | 量化作废条件 | 观察时点 |\n|---|---|---|\n"
        + "| 1 | 若需求意外转暖 | 明年 |\n| 2 | 若成本明显改善 | 明年 |\n| 3 | 若现金流显著变差 | 下季报 |\n\n"
        + "### 5.2"
        + base.split("### 5.2", 1)[1]
    )
    p4 = tmp_path / "vague_h7.md"
    p4.write_text(vague_h7, encoding="utf-8")
    r4 = run(p4)
    assert r4.returncode == 1 and "FAIL  H7" in r4.stdout
