"""Schema and loader/validator for invest-rehearsal case registries and scorecards."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

_DATE_RE = re.compile(r"^20\d{2}-\d{2}-\d{2}$")
VALID_MARKETS = frozenset({"us", "hk", "cn"})
VALID_SPLITS = frozenset({"train", "holdout"})
VALID_CLASSES = frozenset({"positive", "negative"})
VALID_TRAJECTORIES = frozenset({"widening", "stable", "eroding"})


def resolve_work_root(explicit: str | Path | None = None, *, home: str | Path | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = os.environ.get("INVEST_REHEARSAL_HOME", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    if home is None and Path("/data").is_dir():
        return Path("/data/rehearsal").resolve()
    base_home = Path(home).expanduser() if home is not None else Path.home()
    unified = base_home / "invest_data" / "rehearsal"
    if unified.is_dir() or (base_home / "invest_data").is_dir():
        return unified.resolve()
    return (base_home / ".cache" / "invest-rehearsal").resolve()


def resolve_prod_ir_root(*, home: str | Path | None = None) -> Path:
    for env_key in ("AI_DESK_IR_MATERIALS_DIR", "IR_MATERIALS"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return Path(val).expanduser().resolve()
    if home is None and Path("/data/ir-materials").is_dir():
        return Path("/data/ir-materials").resolve()
    base_home = Path(home).expanduser() if home is not None else Path.home()
    unified = base_home / "invest_data" / "ir-materials"
    if unified.is_dir() or (base_home / "invest_data").is_dir():
        return unified.resolve()
    return (base_home / "workspace" / "ir-materials").resolve()


def resolve_invest_skills_root() -> Path:
    for env_key in ("AI_DESK_INVEST_SKILLS_DIR", "INVEST_SKILLS_ROOT"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return Path(val).expanduser().resolve()
    sibling_skills = Path(__file__).resolve().parents[2]
    if (sibling_skills / "invest-shared").is_dir():
        return sibling_skills.resolve()
    if Path("/opt/ai-desk/invest-skills").is_dir():
        return Path("/opt/ai-desk/invest-skills").resolve()
    return sibling_skills.resolve()


def resolve_skill_dir(skill_name: str, *, root: str | Path | None = None) -> Path:
    base = Path(root).expanduser().resolve() if root is not None else resolve_invest_skills_root()
    flat = base / skill_name
    if flat.is_dir():
        return flat.resolve()
    nested = base / "skills" / skill_name
    if nested.is_dir():
        return nested.resolve()
    return flat.resolve()


def resolve_ai_desk_url(explicit: str | None = None) -> str:
    raw = (
        (explicit or "").strip()
        or os.environ.get("AI_DESK_URL", "").strip()
        or os.environ.get("AI_DESK_INTERNAL_URL", "").strip()
        or "http://127.0.0.1:8785"
    )
    return raw.rstrip("/")


@dataclass(frozen=True)
class CaseSpec:
    case_id: str
    symbol: str
    name: str
    market: str
    split: str
    observation_dates: list[str]
    forbidden_future_regex: str
    ground_truth: dict[str, Any]
    forbidden_future_regex_by_step: list[str] | None = None
    peer_symbols: list[str] = field(default_factory=list)
    quarterly_dates: list[str] = field(default_factory=list)

    def effective_forbidden_regex(self, as_of: str) -> str:
        if not self.forbidden_future_regex_by_step:
            return self.forbidden_future_regex
        idx = 0
        for i, d in enumerate(self.observation_dates):
            if d <= as_of:
                idx = i
        if idx < len(self.forbidden_future_regex_by_step) and self.forbidden_future_regex_by_step[idx]:
            return self.forbidden_future_regex_by_step[idx]
        return self.forbidden_future_regex

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class StepVerdict:
    step_idx: int
    as_of: str
    action: str
    rating_3r: str
    risk_grade: str
    moat_direction: str
    gd_json_path: str = ""
    report_3r_path: str = ""
    report_rs_path: str = ""


@dataclass(frozen=True)
class CaseEvalResult:
    case_id: str
    symbol: str
    name: str
    market: str
    split: str
    true_class: str
    true_moat_trajectory: str
    decision_action: str
    parsed: dict[str, str]
    integrity: dict[str, Any]
    decision_score: int
    penalty_score: int
    total_score: int
    trap_avoided: bool
    moat_matched: bool
    too_hard: bool
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class BatchScoreSummary:
    split: str
    cases_evaluated: int
    total_score: int
    max_possible_score: int
    normalized_score_pct: float
    trap_avoidance_rate: float
    moat_acc: float
    too_hard_rate: float
    over_conservative: bool
    leak_count: int
    lint_fail_count: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ExperimentRecord:
    exp_id: str
    timestamp: str
    status: str
    split: str
    cases_evaluated: int
    total_score: int
    trap_avoidance_rate: float
    moat_acc: float
    too_hard_rate: float
    leak_count: int
    hypothesis: str
    holdout_verdict: str
    extra: dict[str, Any] = field(default_factory=dict)


def load_cases(path: Path | str) -> list[CaseSpec]:
    """Load and strictly validate a cases JSON registry (zero train/holdout overlap)."""
    fpath = Path(path)
    payload = json.loads(fpath.read_text(encoding="utf-8"))
    raw_cases = payload.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise ValueError(f"案例库为空或格式错误: {fpath}")

    seen_ids: set[str] = set()
    train_syms: set[str] = set()
    holdout_syms: set[str] = set()
    cases: list[CaseSpec] = []

    for idx, item in enumerate(raw_cases):
        if not isinstance(item, dict):
            raise ValueError(f"cases[{idx}] 不是对象")
        cid = str(item.get("case_id") or "").strip()
        sym = str(item.get("symbol") or "").strip()
        name = str(item.get("name") or sym).strip()
        mkt = str(item.get("market") or "").strip().lower()
        split = str(item.get("split") or "").strip().lower()
        dates = item.get("observation_dates") or []
        rx = str(item.get("forbidden_future_regex") or "").strip()
        gt = item.get("ground_truth") or {}

        if not cid or cid in seen_ids:
            raise ValueError(f"case_id 缺失或重复: {cid!r}")
        seen_ids.add(cid)
        if not sym:
            raise ValueError(f"{cid}: symbol 不能为空")
        if mkt not in VALID_MARKETS:
            raise ValueError(f"{cid}: 非法 market {mkt!r}")
        if split not in VALID_SPLITS:
            raise ValueError(f"{cid}: 非法 split {split!r}")
        if not isinstance(dates, list) or not (1 <= len(dates) <= 3):
            raise ValueError(f"{cid}: observation_dates 须为 1–3 个日期")
        clean_dates = [str(d).strip() for d in dates]
        if any(not _DATE_RE.match(d) for d in clean_dates):
            raise ValueError(f"{cid}: observation_dates 存在非法日期 {clean_dates}")
        if clean_dates != sorted(clean_dates) or len(set(clean_dates)) != len(clean_dates):
            raise ValueError(f"{cid}: observation_dates 必须严格递增且无重复: {clean_dates}")
        if not rx:
            raise ValueError(f"{cid}: forbidden_future_regex 不能为空")
        try:
            re.compile(rx)
        except re.error as exc:
            raise ValueError(f"{cid}: forbidden_future_regex 编译失败: {exc}") from exc

        t_cls = str(gt.get("true_class") or "").strip().lower()
        t_moat = str(gt.get("true_moat_trajectory") or "").strip().lower()
        if t_cls not in VALID_CLASSES:
            raise ValueError(f"{cid}: 非法 true_class {t_cls!r}")
        if t_moat not in VALID_TRAJECTORIES:
            raise ValueError(f"{cid}: 非法 true_moat_trajectory {t_moat!r}")

        if split == "train":
            train_syms.add(sym)
        else:
            holdout_syms.add(sym)

        rx_by_step_raw = item.get("forbidden_future_regex_by_step")
        rx_by_step: list[str] | None = None
        if rx_by_step_raw is not None:
            if not isinstance(rx_by_step_raw, list):
                raise ValueError(f"{cid}: forbidden_future_regex_by_step 须为列表")
            rx_by_step = [str(x).strip() for x in rx_by_step_raw]
            for srx in rx_by_step:
                if srx:
                    try:
                        re.compile(srx)
                    except re.error as exc:
                        raise ValueError(f"{cid}: forbidden_future_regex_by_step 编译失败: {exc}") from exc

        peer_syms_raw = item.get("peer_symbols") or []
        if not isinstance(peer_syms_raw, list):
            raise ValueError(f"{cid}: peer_symbols 须为列表")
        peer_symbols = [str(x).strip() for x in peer_syms_raw if str(x).strip()]

        q_dates_raw = item.get("quarterly_dates") or []
        if not isinstance(q_dates_raw, list):
            raise ValueError(f"{cid}: quarterly_dates 须为列表")
        quarterly_dates = [str(x).strip() for x in q_dates_raw if str(x).strip()]
        if any(not _DATE_RE.match(d) for d in quarterly_dates):
            raise ValueError(f"{cid}: quarterly_dates 存在非法日期 {quarterly_dates}")
        if quarterly_dates != sorted(quarterly_dates) or len(set(quarterly_dates)) != len(quarterly_dates):
            raise ValueError(f"{cid}: quarterly_dates 必须严格递增且无重复: {quarterly_dates}")

        cases.append(
            CaseSpec(
                case_id=cid,
                symbol=sym,
                name=name,
                market=mkt,
                split=split,
                observation_dates=clean_dates,
                forbidden_future_regex=rx,
                ground_truth=dict(gt),
                forbidden_future_regex_by_step=rx_by_step,
                peer_symbols=peer_symbols,
                quarterly_dates=quarterly_dates,
            )
        )

    overlap = train_syms & holdout_syms
    if overlap:
        raise ValueError(f"train/holdout 存在公司重叠（禁止泄漏）: {sorted(overlap)}")

    return cases
