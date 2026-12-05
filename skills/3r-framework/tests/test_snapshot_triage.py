"""3R snapshot_3r / triage 测试——全部走 tmp_path + 数据包形态 fixture，不写真实快照库、不打线上接口。

路径一律基于 Path(__file__) 相对定位（skill 目录 = parents[1]）；triage 的最新财报期来自 bundle.meta.data_through，
公告全表是随包非标量材料（JSON 数组 [{"time","title"}]）。
"""
import importlib.util
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
SNAP = SKILL_DIR / "scripts" / "snapshot_3r.py"
TRIAGE = SKILL_DIR / "scripts" / "triage.py"
SKILL_MD = SKILL_DIR / "SKILL.md"

CURRENT_VERSION = re.search(r'^version:\s*"?([^"\n]+)', SKILL_MD.read_text(encoding="utf-8"), re.M).group(1)


# ---------- helpers ----------

def run(script, *args):
    return subprocess.run([sys.executable, str(script), *map(str, args)],
                          capture_output=True, text=True)


def both(p):
    return p.stdout + p.stderr


def snap(*args):
    return run(SNAP, *args)


def snapshot_doc(**over):
    doc = {
        "schema_version": "1.0",
        "status": "final",
        "code": "hk00700",
        "name": "腾讯控股",
        "skill_version": CURRENT_VERSION,
        "archived_at": "2026-10-31T12:00:00",
        "basis": {"period": "2026H1", "price_date": "2026-10-30", "fx_to_cny": 0.92},
        "report": {"md_path": None, "eo_slug": None},
        "price_model": {"owner_earnings_base": None, "discount_rate": None, "params": {}},
        "volatile": {"price": None, "ccy": None, "mkt_cap": None,
                     "pe_pct_10y": None, "implied_g": None, "buy_zone": None},
        "refresh_log": [],
    }
    doc.update(over)
    return doc


def put_snapshot(db_root, code="hk00700", **over):
    p = Path(db_root) / code / "snapshots" / "snapshot_3r.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(snapshot_doc(code=code, **over), ensure_ascii=False, indent=2),
                 encoding="utf-8")
    return p


def bundle(code="hk00700", data_through="2026H1", periods=()):
    """最小数据包：meta.data_through + 一条字段的期间键（triage 取两者较大者作最新财报期）。"""
    src = {"tier": "L2", "provider": "fixture"}
    keys = sorted({data_through, *periods})
    return {
        "schema_version": "1.0",
        "meta": {"company": "fixture", "code": code, "market": "hk" if code.startswith("hk") else "cn",
                 "currency": "HKD" if code.startswith("hk") else "CNY", "data_through": data_through, "as_of": "2026-11-15"},
        "fields": {"parent_net_profit": {"unit": "HKD" if code.startswith("hk") else "CNY", "cumulative": True,
                                          "values": {k: {"value": 1.0, "source": src} for k in keys}}},
        "market_series": {},
        "issues": [],
    }


def put_fixtures(dirpath, data_through="2026H1", periods=(), notices=(), code="hk00700"):
    """写 bundle.json + notices.json（随包公告全表），返回 (bundle 路径, 公告全表路径)。"""
    d = Path(dirpath)
    d.mkdir(parents=True, exist_ok=True)
    bp, np_ = d / "bundle.json", d / "notices.json"
    bp.write_text(json.dumps(bundle(code, data_through, periods), ensure_ascii=False), encoding="utf-8")
    np_.write_text(json.dumps(list(notices), ensure_ascii=False), encoding="utf-8")
    return bp, np_


def triage(*args):
    p = run(TRIAGE, *args)
    assert p.returncode == 0, both(p)
    return json.loads(p.stdout)


def load_triage():
    spec = importlib.util.spec_from_file_location("triage_under_test", TRIAGE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------- snapshot：init ----------

def test_init_creates_full_template(tmp_path):
    db = tmp_path / "db"
    p = snap("init", "hk00700", "--name", "腾讯控股", "--period", "2026H1",
             "--price-date", "2026-10-30", "--fx-to-cny", "0.92", "--db-root", db)
    assert p.returncode == 0, both(p)
    f = db / "hk00700" / "snapshots" / "snapshot_3r.json"
    doc = json.loads(f.read_text(encoding="utf-8"))
    assert list(doc) == ["schema_version", "status", "code", "name", "skill_version",
                         "archived_at", "basis", "report", "price_model", "volatile", "refresh_log"]
    assert doc["schema_version"] == "1.0"
    assert doc["status"] == "draft"
    assert doc["code"] == "hk00700" and doc["name"] == "腾讯控股"
    assert doc["skill_version"] == CURRENT_VERSION
    assert re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", doc["archived_at"])
    assert doc["basis"] == {"period": "2026H1", "price_date": "2026-10-30", "fx_to_cny": 0.92}
    assert doc["report"] == {"md_path": None, "eo_slug": None}
    assert doc["price_model"] == {"owner_earnings_base": None, "discount_rate": None, "params": {}}
    assert doc["volatile"] == {"price": None, "ccy": None, "mkt_cap": None,
                              "pe_pct_10y": None, "implied_g": None, "buy_zone": None}
    assert doc["refresh_log"] == []


def test_init_refuses_overwrite_without_force(tmp_path):
    db = tmp_path / "db"
    args = ("init", "hk00700", "--name", "腾讯控股", "--period", "2026H1",
            "--price-date", "2026-10-30", "--db-root", db)
    assert snap(*args).returncode == 0
    p = snap(*args)
    assert p.returncode == 2
    assert "已存在" in both(p)
    # 原文件未被改动
    assert json.loads((db / "hk00700" / "snapshots" / "snapshot_3r.json").read_text())["status"] == "draft"
    assert snap(*args, "--force").returncode == 0


def test_db_root_is_required_no_machine_default(tmp_path):
    """不再内置本机快照库路径：缺 --db-root 直接 argparse 报错（exit 2），不写到任何默认目录。"""
    p = snap("validate", "hk00700")
    assert p.returncode == 2 and "--db-root" in p.stderr
    q = snap("validate", "hk00700", "--db-root", tmp_path / "empty")
    assert q.returncode == 1 and "快照不存在" in both(q)   # 目录为空 → 快照不存在，不碰任何默认目录


# ---------- snapshot：validate ----------

def test_validate_ok(tmp_path):
    db = tmp_path / "db"
    put_snapshot(db)
    p = snap("validate", "hk00700", "--db-root", db)
    assert p.returncode == 0, both(p)
    assert "OK" in p.stdout


def _validate_with(tmp_path, **over):
    db = tmp_path / "db"
    put_snapshot(db, **over)
    return snap("validate", "hk00700", "--db-root", db)


def test_validate_bad_period(tmp_path):
    p = _validate_with(tmp_path, basis={"period": "2026H2", "price_date": "2026-10-30", "fx_to_cny": None})
    assert p.returncode == 1
    assert "period" in both(p)


def test_validate_bad_status(tmp_path):
    p = _validate_with(tmp_path, status="done")
    assert p.returncode == 1
    assert "status" in both(p)


def test_validate_bad_archived_at(tmp_path):
    p = _validate_with(tmp_path, archived_at="2026/10/31 12:00")
    assert p.returncode == 1
    assert "archived_at" in both(p)


def test_validate_bad_price_date_and_fx(tmp_path):
    p = _validate_with(tmp_path, basis={"period": "2026H1", "price_date": "2026-1-3", "fx_to_cny": 20.5})
    assert p.returncode == 1
    msg = both(p)
    assert "price_date" in msg and "fx_to_cny" in msg


def test_validate_missing_sections_and_bad_refresh_log(tmp_path):
    db = tmp_path / "db"
    doc = snapshot_doc()
    del doc["price_model"]
    doc["refresh_log"] = [{"date": "2026-11-01", "price": 600.0}]  # 缺 pe_pct
    f = db / "hk00700" / "snapshots" / "snapshot_3r.json"
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    p = snap("validate", "hk00700", "--db-root", db)
    assert p.returncode == 1
    msg = both(p)
    assert "price_model" in msg and "pe_pct" in msg


def test_validate_missing_file(tmp_path):
    p = snap("validate", "hk00700", "--db-root", tmp_path / "empty")
    assert p.returncode == 1


# ---------- snapshot：refresh / set-final / show ----------

def test_refresh_updates_volatile_and_appends_log(tmp_path):
    db = tmp_path / "db"
    snap("init", "hk00700", "--name", "腾讯控股", "--period", "2026H1",
         "--price-date", "2026-10-30", "--db-root", db)
    p = snap("refresh", "hk00700", "--price", "620.5", "--pe-pct", "78.2",
             "--implied-g", "0.12", "--fx-to-cny", "0.93", "--note", "三季报后", "--db-root", db)
    assert p.returncode == 0, both(p)
    doc = json.loads((db / "hk00700" / "snapshots" / "snapshot_3r.json").read_text(encoding="utf-8"))
    assert doc["volatile"]["price"] == 620.5
    assert doc["volatile"]["pe_pct_10y"] == 78.2
    assert doc["volatile"]["implied_g"] == 0.12
    assert doc["basis"]["fx_to_cny"] == 0.93
    assert len(doc["refresh_log"]) == 1
    row = doc["refresh_log"][0]
    assert row["date"] == date.today().isoformat()
    assert row["price"] == 620.5 and row["pe_pct"] == 78.2 and row["note"] == "三季报后"


def test_set_final_gate_and_success(tmp_path):
    db = tmp_path / "db"
    put_snapshot(db, status="draft", basis={"period": "", "price_date": "2026-10-30", "fx_to_cny": None})
    p = snap("set-final", "hk00700", "--db-root", db)
    assert p.returncode == 1
    assert json.loads((db / "hk00700" / "snapshots" / "snapshot_3r.json").read_text())["status"] == "draft"

    put_snapshot(db, status="draft")
    assert snap("set-final", "hk00700", "--db-root", db).returncode == 0
    assert json.loads((db / "hk00700" / "snapshots" / "snapshot_3r.json").read_text())["status"] == "final"


def test_show_summary(tmp_path):
    db = tmp_path / "db"
    put_snapshot(db, status="draft")
    p = snap("show", "hk00700", "--db-root", db)
    assert p.returncode == 0, both(p)
    msg = both(p)
    for token in ("hk00700", "腾讯控股", "draft", "2026H1", "refresh_log"):
        assert token in msg


# ---------- triage：路径判定 ----------

def test_triage_no_snapshot_is_full(tmp_path):
    db, fx = tmp_path / "db", tmp_path / "fx"
    b, n = put_fixtures(fx)
    out = triage(b, "--db-root", db, "--events-file", n)
    assert out["path"] == "FULL"
    assert out["snapshot"]["found"] is False
    assert out["latest_period"] == "2026H1"
    assert out["ticker"] == "00700.HK"


def test_triage_draft_snapshot_is_full(tmp_path):
    db, fx = tmp_path / "db", tmp_path / "fx"
    put_snapshot(db, status="draft")
    b, n = put_fixtures(fx)
    out = triage(b, "--db-root", db, "--events-file", n)
    assert out["path"] == "FULL"
    assert out["snapshot"]["found"] is True
    assert out["snapshot"]["status"] == "draft"


def test_triage_skill_version_mismatch_is_reverdict(tmp_path):
    db, fx = tmp_path / "db", tmp_path / "fx"
    put_snapshot(db, skill_version="0.0.1")
    b, n = put_fixtures(fx)
    out = triage(b, "--db-root", db, "--events-file", n)
    assert out["path"] == "REVERDICT"
    assert out["skill_version"] == {"snapshot": "0.0.1", "current": CURRENT_VERSION, "match": False}


def test_triage_new_period_is_increment(tmp_path):
    db, fx = tmp_path / "db", tmp_path / "fx"
    put_snapshot(db, basis={"period": "2025H1", "price_date": "2026-03-31", "fx_to_cny": None})
    b, n = put_fixtures(fx, data_through="2026Q1", periods=("2025FY",))
    out = triage(b, "--db-root", db, "--events-file", n)
    assert out["latest_period"] == "2026Q1"
    assert out["path"] == "INCREMENT"


def test_triage_new_annual_period_beats_half_year(tmp_path):
    """2025FY 是 2025H1 之后的期——普通字符串比较会判错（'F'<'H'），按年+期序比较。"""
    db, fx = tmp_path / "db", tmp_path / "fx"
    put_snapshot(db, basis={"period": "2025H1", "price_date": "2026-03-31", "fx_to_cny": None})
    b, n = put_fixtures(fx, data_through="2025FY")
    out = triage(b, "--db-root", db, "--events-file", n)
    assert out["latest_period"] == "2025FY"
    assert out["path"] == "INCREMENT"


def test_triage_period_key_aliases_and_max_of_meta_and_fields(tmp_path):
    """包内 Q2/Q4/H2 写法归一为 H1/FY，兼容 FY2025 标准年报键并拒绝非法键；最新期 = max(meta.data_through, 字段期间键)。"""
    t = load_triage()
    assert t.norm_period("2026Q2") == "2026H1" and t.norm_period("2025Q4") == "2025FY" and t.norm_period("2025H2") == "2025FY"
    assert t.norm_period("FY2025") == "2025FY" and t.norm_period("FY2026Q2") == "2026H1"
    assert t.norm_period("2026H1") == "2026H1" and t.norm_period("bad") is None
    assert t.norm_period("FY2025FY") is None
    assert t.period_key("FY2025") == (2025, 3) and t.period_key("FY2025FY") is None
    b = bundle(data_through="2025FY", periods=("2026Q2",))
    assert t.latest_period(b) == "2026H1"
    assert t.latest_period({"meta": {}, "fields": {}}) is None


def test_triage_fy2025_annual_bundle_hits_fast(tmp_path):
    """纯 FY2025 年报包 + basis.period='FY2025' 必须命中 FAST，不得误判 latest_period=None 降级 FULL。"""
    db, fx = tmp_path / "db", tmp_path / "fx"
    put_snapshot(db, basis={"period": "FY2025", "price_date": "2026-03-31", "fx_to_cny": 0.92})
    b, n = put_fixtures(fx, data_through="FY2025", periods=("FY2025",),
                         notices=[{"title": "舊公告", "time": "2026-03-01 08:00:00"}])
    out = triage(b, "--db-root", db, "--events-file", n)
    assert out["latest_period"] == "2025FY"
    assert out["path"] == "FAST"


def test_triage_same_period_no_events_is_fast(tmp_path):
    db, fx = tmp_path / "db", tmp_path / "fx"
    put_snapshot(db)
    b, n = put_fixtures(fx, notices=[{"title": "舊公告", "time": "2026-10-01 08:00:00"}])
    out = triage(b, "--db-root", db, "--events-file", n)
    assert out["latest_period"] == "2026H1"
    assert out["path"] == "FAST"
    assert out["events"] == []
    assert any("quote" in a for a in out["next_actions"])
    assert any("pe_percentile.py" in a for a in out["next_actions"])
    assert any("refresh" in a for a in out["next_actions"])
    assert out["errors"] == []


def test_triage_events_classified(tmp_path):
    db, fx = tmp_path / "db", tmp_path / "fx"
    put_snapshot(db)
    notices = [
        {"title": "截至二零二六年九月三十日止之季度更新", "time": "2026-11-05 16:30:00"},
        {"title": "股份購回報告", "time": "2026-11-06 08:00:00"},
        {"title": "須予披露交易：收購目標公司股權", "time": "2026-11-07 08:00:00"},
        {"title": "獨立非執行董事辭任", "time": "2026-11-08 08:00:00"},
        {"title": "監管機構調查通知", "time": "2026-11-09 08:00:00"},
        {"title": "更改公司秘書", "time": "2026-11-10 08:00:00"},
        {"title": "舊公告：業績", "time": "2026-10-01 08:00:00"},
    ]
    b, n = put_fixtures(fx, notices=notices)
    out = triage(b, "--db-root", db, "--events-file", n)
    assert out["path"] == "FAST"
    got = {e["title"]: e["category"] for e in out["events"]}
    assert "舊公告：業績" not in got  # archived_at 之前的不算
    assert got == {
        "截至二零二六年九月三十日止之季度更新": "财报类",
        "股份購回報告": "回购类",
        "須予披露交易：收購目標公司股權": "资本运作类",
        "獨立非執行董事辭任": "人事类",
        "監管機構調查通知": "监管风险类",
        "更改公司秘書": "其他",
    }
    assert all(e["date"] and e["title"] and e["category"] for e in out["events"])
    assert any("事件" in a for a in out["next_actions"])


def test_triage_without_events_file_reports_gap_but_still_fast(tmp_path):
    """公告全表是随包材料：没给就不扫事件（errors 提示），路径仍按期次判。"""
    db, fx = tmp_path / "db", tmp_path / "fx"
    put_snapshot(db)
    b, _ = put_fixtures(fx)
    out = triage(b, "--db-root", db)
    assert out["path"] == "FAST" and out["events"] == []
    assert any("events" in e and "公告全表" in e for e in out["errors"])
    p = run(TRIAGE, b, "--db-root", db, "--events-file", fx / "missing.json", "--pretty")
    assert p.returncode == 0
    assert any("公告全表读取失败" in e for e in json.loads(p.stdout)["errors"])


def test_next_actions_per_path(tmp_path):
    db, fx = tmp_path / "db", tmp_path / "fx"
    b, n = put_fixtures(fx)
    put_snapshot(db)  # FAST
    fast = triage(b, "--db-root", db, "--events-file", n)["next_actions"]
    assert any("snapshot_3r.py refresh" in a for a in fast)

    put_snapshot(db, basis={"period": "2025H1", "price_date": "2026-03-31", "fx_to_cny": None})
    b, n = put_fixtures(fx, data_through="2026Q1")
    inc = triage(b, "--db-root", db, "--events-file", n)["next_actions"]
    assert any("earnings-teardown" in a for a in inc)

    put_snapshot(db, skill_version="0.0.1")
    rev = triage(b, "--db-root", db, "--events-file", n)["next_actions"]
    assert any("判卷" in a for a in rev)

    b2, n2 = put_fixtures(fx, code="hk88888")
    full = triage(b2, "--db-root", db, "--events-file", n2)["next_actions"]   # 无快照 → FULL
    assert any("SKILL.md" in a for a in full)
    assert any("snapshot_3r.py init" in a for a in full)
    assert all("uv run" not in a and "invest/" not in a for a in full + fast + inc + rev)   # 命令全是相对路径、零取数命令


# ---------- triage：symbol 映射 + 故障降级 ----------

def test_symbol_mapping():
    t = load_triage()
    assert t.symbol_for("hk00700") == "00700.HK"
    assert t.symbol_for("sh600519") == "600519"
    assert t.symbol_for("sz000858") == "000858"
    assert t.symbol_for("bj430047") == "430047"
    assert t.symbol_for("usAAPL") == "AAPL"
    assert t.symbol_for("600519") == "600519"


def test_triage_bundle_missing_degrades_to_full(tmp_path):
    """bundle.json 缺失 → 不崩、latest_period None、路径降级 FULL、errors 说明原因。"""
    db, fx = tmp_path / "db", tmp_path / "fx"
    put_snapshot(db)
    b, n = put_fixtures(fx)
    b.unlink()
    t = load_triage()
    out = t.build_report(str(b), db, str(n))
    assert out["latest_period"] is None
    assert out["path"] == "FULL"
    assert any("bundle" in e and "读取失败" in e for e in out["errors"])


def test_triage_bundle_bad_json_degrades_to_full(tmp_path):
    db, fx = tmp_path / "db", tmp_path / "fx"
    put_snapshot(db)
    b, n = put_fixtures(fx)
    b.write_text("{not json", encoding="utf-8")
    t = load_triage()
    out = t.build_report(str(b), db, str(n))
    assert out["path"] == "FULL" and any("解析失败" in e for e in out["errors"])


def test_triage_symbol_passed_to_loader(tmp_path):
    db, fx = tmp_path / "db", tmp_path / "fx"
    put_snapshot(db, code="sh600519", name="贵州茅台")
    b, n = put_fixtures(fx, code="sh600519")
    out = triage(b, "--db-root", db, "--events-file", n)
    assert out["path"] == "FAST"
    assert out["code"] == "sh600519"


# ---------- canonical 代码归一化（跨模块目录衔接；内置实现，不再依赖数据管线） ----------

def test_init_normalizes_bare_codes(tmp_path):
    """裸码/异形码 init 一律落盘到 canonical 目录，JSON code 存规范形。"""
    db = tmp_path / "db"
    cases = [("600660", "sh600660"), ("00700.HK", "hk00700"), ("aapl", "usAAPL")]
    for raw, canon in cases:
        p = snap("init", raw, "--name", "测试", "--period", "2026H1",
                 "--price-date", "2026-10-30", "--db-root", db)
        assert p.returncode == 0, f"{raw}: {both(p)}"
        f = db / canon / "snapshots" / "snapshot_3r.json"
        assert f.exists(), f"{raw} 应落盘到 {canon}"
        assert json.loads(f.read_text(encoding="utf-8"))["code"] == canon
        assert not (db / raw).exists(), f"{raw} 不应生成非规范目录"


def test_canonical_symbol_rules():
    sys.path.insert(0, str(SNAP.parent))
    import snapshot_3r
    cs = snapshot_3r.canonical_symbol
    assert cs("000858") == "sz000858" and cs("430047") == "bj430047" and cs("00700") == "hk00700"
    assert cs("sh600519") == "sh600519" and cs("hk00700") == "hk00700" and cs("usAAPL") == "usAAPL" and cs("usBRK.B") == "usBRK.B"
    for bad in ("", "600519.HK", "sh12", "hk0070012", "沪600519"):
        try:
            cs(bad)
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} 应抛 ValueError")
    assert snapshot_3r.normalize_code("600519") == "sh600519"
    assert snapshot_3r.normalize_code(" 沪600519 ") == "沪600519"     # 无法识别：安全回退原串 strip，不崩溃


def test_triage_bare_codes_hit_canonical_snapshot(tmp_path):
    """triage 的包内 meta.code 是裸码也要命中 canonical 目录里的 final 快照，不得误判 FULL。"""
    db, fx = tmp_path / "db", tmp_path / "fx"
    put_snapshot(db, code="sh600660")
    put_snapshot(db, code="hk00700")
    for raw, canon in (("600660", "sh600660"), ("00700", "hk00700")):
        b, n = put_fixtures(fx, code=raw)
        out = triage(b, "--db-root", db, "--events-file", n)
        assert out["snapshot"]["found"] is True, f"{raw} 未命中快照"
        assert out["path"] == "FAST", f"{raw} 应为 FAST（命中 {canon}）"
        assert out["code"] == canon


def test_legacy_dir_fallback_reads_and_warns(tmp_path):
    """历史非规范目录：读兼容 + stderr 告警；写仍走 canonical 目录。"""
    db = tmp_path / "db"
    put_snapshot(db, code="600660")
    p = snap("show", "600660", "--db-root", db)
    assert p.returncode == 0, both(p)
    assert "sh600660" in p.stdout
    assert "非规范目录" in p.stderr and "sh600660" in p.stderr

    q = snap("init", "600660", "--name", "测试", "--period", "2026H1",
             "--price-date", "2026-10-30", "--db-root", db)
    assert q.returncode == 0, both(q)
    assert (db / "sh600660" / "snapshots" / "snapshot_3r.json").exists()


def test_triage_legacy_dir_fallback(tmp_path):
    db, fx = tmp_path / "db", tmp_path / "fx"
    put_snapshot(db, code="600660")
    b, n = put_fixtures(fx, code="600660")
    p = run(TRIAGE, b, "--db-root", db, "--events-file", n)
    assert p.returncode == 0, both(p)
    out = json.loads(p.stdout)
    assert out["snapshot"]["found"] is True
    assert out["path"] == "FAST"
    assert out["code"] == "sh600660"
    assert "非规范目录" in p.stderr
    assert any("非规范目录" in e for e in out["errors"])


def test_validate_fx_range_allows_usd_rejects_out_of_range(tmp_path):
    """美元汇率 USDCNY≈7 必须放行；负数 / 0 / >=20 仍拦截。"""
    db = tmp_path / "db"
    put_snapshot(db, code="usAAPL",
                 basis={"period": "2026H1", "price_date": "2026-10-30", "fx_to_cny": 7.2})
    p = snap("validate", "usAAPL", "--db-root", db)
    assert p.returncode == 0, both(p)
    for bad in (-1, 0, 20, 25):
        put_snapshot(db, code="usAAPL",
                     basis={"period": "2026H1", "price_date": "2026-10-30", "fx_to_cny": bad})
        r = snap("validate", "usAAPL", "--db-root", db)
        assert r.returncode == 1, f"fx={bad} 应被拦截"
        assert "fx_to_cny" in both(r)
