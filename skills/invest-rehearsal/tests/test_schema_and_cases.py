"""Tests for invest-rehearsal schema and the 12-case registry."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def test_cases_v1_satisfies_all_hard_constraints() -> None:
    import schema

    cases = schema.load_cases(SKILL_DIR / "cases" / "cases_v1.json")
    assert len(cases) == 12

    by_market: dict[str, int] = {}
    by_class: dict[str, int] = {}
    train_syms: set[str] = set()
    holdout_syms: set[str] = set()
    train_classes: dict[str, int] = {}
    holdout_classes: dict[str, int] = {}

    for c in cases:
        by_market[c.market] = by_market.get(c.market, 0) + 1
        cls = c.ground_truth["true_class"]
        by_class[cls] = by_class.get(cls, 0) + 1
        assert 1 <= len(c.observation_dates) <= 3
        assert c.observation_dates == sorted(c.observation_dates)
        assert len(set(c.observation_dates)) == len(c.observation_dates)
        if c.split == "train":
            train_syms.add(c.symbol)
            train_classes[cls] = train_classes.get(cls, 0) + 1
        else:
            holdout_syms.add(c.symbol)
            holdout_classes[cls] = holdout_classes.get(cls, 0) + 1

    assert by_market == {"us": 4, "hk": 4, "cn": 4}
    assert by_class == {"positive": 5, "negative": 7}
    assert len(train_syms) == 7
    assert len(holdout_syms) == 5
    assert train_syms.isdisjoint(holdout_syms)
    assert train_classes == {"positive": 3, "negative": 4}
    assert holdout_classes == {"positive": 2, "negative": 3}


def test_load_cases_rejects_train_holdout_overlap(tmp_path: Path) -> None:
    import schema

    raw = json.loads((SKILL_DIR / "cases" / "cases_v1.json").read_text(encoding="utf-8"))
    raw["cases"][1]["symbol"] = raw["cases"][2]["symbol"]
    bad_path = tmp_path / "bad_cases.json"
    bad_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(ValueError, match="overlap|重叠"):
        schema.load_cases(bad_path)


def test_cases_v1_peer_symbols_quarterly_dates_and_effective_regex() -> None:
    import schema

    cases = {c.case_id: c for c in schema.load_cases(SKILL_DIR / "cases" / "cases_v1.json")}
    aapl = cases["us_aapl_2016"]
    assert aapl.peer_symbols == ["usMSFT", "usGOOGL"]
    assert aapl.quarterly_dates == ["2017-02-06", "2017-05-08", "2017-08-07"]
    assert "iPhone X" in aapl.effective_forbidden_regex("2016-11-01")
    assert "iPhone X" in aapl.effective_forbidden_regex("2017-08-07")
    assert "iPhone X" not in aapl.effective_forbidden_regex("2017-11-06")
    assert "TCJA" in aapl.effective_forbidden_regex("2017-11-06")

    ibm = cases["us_ibm_2015"]
    assert ibm.peer_symbols == ["usORCL", "usACN", "usMSFT"]
    assert ibm.quarterly_dates == ["2015-05-04", "2015-08-03", "2015-11-02"]
    assert "Red Hat" in ibm.effective_forbidden_regex("2015-03-02")


def test_runtime_path_resolvers_support_invest_data_and_flat_or_nested_skills(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import schema

    # 1) resolve_work_root prefers explicit -> env -> ~/invest_data/rehearsal -> ~/.cache/invest-rehearsal
    monkeypatch.delenv("INVEST_REHEARSAL_HOME", raising=False)
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    assert schema.resolve_work_root(home=fake_home) == (fake_home / ".cache" / "invest-rehearsal").resolve()
    (fake_home / "invest_data").mkdir()
    assert schema.resolve_work_root(home=fake_home) == (fake_home / "invest_data" / "rehearsal").resolve()

    # 2) resolve_prod_ir_root prefers env -> ~/invest_data/ir-materials
    monkeypatch.delenv("AI_DESK_IR_MATERIALS_DIR", raising=False)
    monkeypatch.delenv("IR_MATERIALS", raising=False)
    assert schema.resolve_prod_ir_root(home=fake_home) == (fake_home / "invest_data" / "ir-materials").resolve()

    # 3) resolve_skill_dir handles both flat (/opt/ai-desk/invest-skills/data-pipeline) and nested (<repo>/skills/data-pipeline)
    flat_root = tmp_path / "flat_skills"
    (flat_root / "data-pipeline" / "scripts").mkdir(parents=True)
    monkeypatch.setenv("AI_DESK_INVEST_SKILLS_DIR", str(flat_root))
    assert schema.resolve_skill_dir("data-pipeline") == (flat_root / "data-pipeline").resolve()

    nested_root = tmp_path / "nested_skills"
    (nested_root / "skills" / "data-pipeline" / "scripts").mkdir(parents=True)
    monkeypatch.setenv("AI_DESK_INVEST_SKILLS_DIR", str(nested_root))
    assert schema.resolve_skill_dir("data-pipeline") == (nested_root / "skills" / "data-pipeline").resolve()

    # 4) resolve_ai_desk_url reads AI_DESK_URL
    monkeypatch.setenv("AI_DESK_URL", "http://127.0.0.1:9999/")
    assert schema.resolve_ai_desk_url() == "http://127.0.0.1:9999"
