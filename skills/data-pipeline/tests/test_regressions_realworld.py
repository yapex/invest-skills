"""Regression tests distilled from the 2026-12-05 real-symbol runs (A/H/US 六只标的).

每一条都对应一次真实跑数中暴露过的缺陷，断言的是「错误不再发生」，不是实现细节。
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest

from builders._shared import load_bundle_io
from builders.bundle_builder import _financials_order, _map_and_merge_financials
from builders.field_mapper import infer_period_key, map_financials_envelope
from builders.filings_fallback import (
    _filing_kind,
    _pick_filing_for_period,
    build_fallback_patch,
    extract_cn_field_from_text,
    extract_hk_capex_from_text,
    extract_hk_field_from_text,
    extract_hk_interest_bearing_debt_from_text,
    extract_hk_total_shares_from_text,
)
from core.cache import DiskCache
from core.config import load_config
from core.engine import FallbackEngine
from core.protocol import CallerError, Envelope
from core.symbols import canonical_symbol
from core.validator import check_envelope
from providers.registry import DOMAIN_CHAINS, FINANCIALS_CHAINS, financials_chain
from storage.ir_materials import IrMaterialsStore


# ---------------------------------------------------------------------------
# 1. 期间键：非自然财年与「跨文件比较期」元数据
# ---------------------------------------------------------------------------


def test_infer_period_key_honours_authoritative_fy_fp_for_non_calendar_fiscal_year() -> None:
    """苹果 09-26 财年：2026-09-26 的 10-K 必须落 FY2026，而不是被日历映射成 FY2026Q3。"""
    assert (
        infer_period_key(
            "2026-09-26", market="us", fiscal_year_end="09-26", fiscal_calendar="52_53_week",
            fy=2026, fp="FY",
        )
        == "FY2026"
    )
    # 52/53 周漂移 6 天的季末仍应落对季度
    assert (
        infer_period_key(
            "2023-04-01", market="us", fiscal_year_end="09-26", fiscal_calendar="52_53_week",
            fy=2023, fp="Q2",
        )
        == "FY2023Q2"
    )


def test_infer_period_key_rejects_filing_metadata_from_a_later_10q() -> None:
    """10-Q 里的比较期带着申报文件自己的 fy：2024-06-29 不能因此被标成 FY2025Q3。"""
    assert (
        infer_period_key(
            "2024-06-29", market="us", fiscal_year_end="09-26", fiscal_calendar="52_53_week",
            fy=2025, fp="Q3",
        )
        == "FY2024Q3"
    )


def test_infer_period_key_never_guesses_calendar_for_non_calendar_fiscal_year() -> None:
    """财年不是 12-31 时，按自然月猜期间的兜底必须关闭（宁可返回 None 也不编期间键）。"""
    assert infer_period_key("2026-04-01", market="us", fiscal_year_end="05-31") is None
    # 自然年公司不受影响
    assert infer_period_key("2026-04-01", market="cn", fiscal_year_end="12-31") == "FY2026Q1"


# ---------------------------------------------------------------------------
# 2. 多源合并与缓存键
# ---------------------------------------------------------------------------


class _Stub:
    def __init__(self, name: str, payload: dict[str, Any]) -> None:
        self.name = name
        self.payload = payload
        self.calls = 0

    def supports(self, domain: str, symbol: str, **params: Any) -> bool:
        return domain == "financials"

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        self.calls += 1
        return Envelope(
            domain="financials",
            symbol=canonical_symbol(symbol),
            provider=self.name,
            data=self.payload,
            as_of="2026-09-30",
            ccy="CNY",
        )


def _fin_rows(**overrides: Any) -> dict[str, Any]:
    row = {"_date": "2026-09-30", "InfoPublDate": "2026-10-31"}
    row.update(overrides)
    return row


def test_financials_merge_fills_each_other_and_marks_provider() -> None:
    """A 股：westock 缺 TotalAssets、hithink 缺明细，两者按字段合并后都要在包里。"""
    detail = _Stub(
        "westock",
        {
            "income": [_fin_rows(TotalOperatingRevenue=900e6, OperatingRevenue=900e6)],
            "balance": [_fin_rows(SEWithoutMI=400e6)],
            "cashflow": [_fin_rows(NetOperateCashFlow=120e6)],
        },
    )
    totals = _Stub(
        "hithink",
        {
            "income": [_fin_rows(OperatingRevenue=900e6, NetProfit=200e6)],
            "balance": [_fin_rows(TotalAssets=1500e6)],
            "cashflow": [],
        },
    )
    eng = FallbackEngine(
        providers={"westock": detail, "hithink": totals},
        domain_chains={"financials": ["westock", "hithink"]},
        cache=None,
        archive=None,
    )
    pairs = [
        ("westock", detail.fetch("financials", "sh600519")),
        ("hithink", totals.fetch("financials", "sh600519")),
    ]
    fields, _disc, _ends, used = _map_and_merge_financials(
        pairs, market="cn", report_ccy="CNY", fiscal_year_end=None, fiscal_calendar=None, as_of="2026-12-04"
    )
    assert used == ["westock", "hithink"]
    assert fields["total_assets"]["values"]["FY2026Q3"]["value"] == 1500.0
    assert fields["total_assets"]["values"]["FY2026Q3"]["source"]["provider"] == "hithink"
    assert fields["operating_revenue"]["values"]["FY2026Q3"]["source"]["provider"] == "westock"
    assert fields["net_profit"]["values"]["FY2026Q3"]["source"]["provider"] == "hithink"
    # 合并顺序来自注册表，不是调用方随意排列
    assert _financials_order(eng, "sh600519")[:2] == ["westock", "hithink"]


def test_financials_chain_is_market_aware() -> None:
    assert financials_chain("usAAPL")[0] == "sec_xbrl"  # 一手优先
    assert financials_chain("sh600519")[0] == "westock"
    assert financials_chain("hk00700") == ["westock"]
    # DOMAIN_CHAINS 仍保留完整链，供 doctor 与老逻辑使用
    assert DOMAIN_CHAINS["financials"] == list(FINANCIALS_CHAINS["cn"]) or set(
        FINANCIALS_CHAINS["cn"]
    ).issubset(set(DOMAIN_CHAINS["financials"]))


def test_cache_key_separates_provider_chains(tmp_path: Path) -> None:
    """两个不同 provider 链不得共享缓存条目：否则第二个 provider 会读到第一个的包。"""
    cache = DiskCache(tmp_path / "cache")
    env_a = {"domain": "financials", "symbol": "sh600519", "provider": "westock", "data": {}}
    env_b = {"domain": "financials", "symbol": "sh600519", "provider": "hithink", "data": {}}
    cache.save("financials", "sh600519", env_a, years=10, provider="westock")
    cache.save("financials", "sh600519", env_b, years=10, provider="hithink")
    got_a = cache.load("financials", "sh600519", years=10, provider="westock")
    got_b = cache.load("financials", "sh600519", years=10, provider="hithink")
    assert got_a["provider"] == "westock"
    assert got_b["provider"] == "hithink"


def test_cache_key_separates_years(tmp_path: Path) -> None:
    cache = DiskCache(tmp_path / "cache")
    cache.save("financials", "sh600519", {"provider": "x", "data": {}}, years=10, provider="x")
    assert cache.load("financials", "sh600519", years=3, provider="x") is None


# ---------------------------------------------------------------------------
# 3. 引擎：能力不匹配的 provider 直接跳过（不能让整条链崩）
# ---------------------------------------------------------------------------


class _Unsupported:
    name = "cninfo"

    def supports(self, domain: str, symbol: str) -> bool:
        return False

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        raise CallerError("should never be called for an unsupported symbol")


class _Supported:
    name = "hkex"

    def supports(self, domain: str, symbol: str) -> bool:
        return True

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        return Envelope(
            domain="filings",
            symbol=canonical_symbol(symbol),
            provider=self.name,
            data={"kind": "txt", "txt_path": "x.txt"},
            ccy="HKD",
        )


def test_engine_skips_providers_that_do_not_support_the_symbol() -> None:
    eng = FallbackEngine(
        providers={"cninfo": _Unsupported(), "hkex": _Supported()},
        domain_chains={"filings": ["cninfo", "hkex"]},
        cache=None,
        archive=None,
    )
    env = eng.get("filings", "hk00700")
    assert env.provider == "hkex"
    assert "cninfo" not in " ".join(env.degraded_from)


# ---------------------------------------------------------------------------
# 4. 港股结构化字段词表（westock 与 A 股完全不同）
# ---------------------------------------------------------------------------


def _hk_envelope() -> Envelope:
    return Envelope(
        domain="financials",
        symbol="hk00700",
        provider="westock",
        ccy="HKD",
        as_of="2026-09-30",
        data={
            "income": [
                _fin_rows(
                    OperatingIncome=708952e6,
                    OperExpenses=300000e6,
                    EarningBeforeTax=250000e6,
                    EarningAfterTax=212609e6,
                    ProfitToShareholders=207039e6,
                    Tax=-41170e6,
                    SalesExpense=-41187e6,
                    AdministrationExpense=-135929e6,
                    BasicEPS=7.0,
                )
            ],
            "balance": [
                _fin_rows(
                    TotalAssets=2733763e6,
                    TotalLiability=1221748e6,
                    TotalEquity=1512015e6,
                    SeWithoutMinority=1411408e6,
                    TotalAccountReceivable=245254e6,
                    TotalAccountsPayable=368585e6,
                    Cash=269934e6,
                )
            ],
            "cashflow": [_fin_rows(CFO=182559e6, CFI=-142537e6, CFF=70955e6)],
        },
    )


def test_hk_vocabulary_maps_blocking_fields_without_mixing_calibers() -> None:
    fields, _disc, _ends = map_financials_envelope(_hk_envelope(), market="hk", currency="HKD")
    cell = fields["parent_net_profit"]["values"]["FY2026Q3"]
    assert cell["value"] == 207039.0
    assert cell["source"]["field"] == "ProfitToShareholders"
    # 净利润 = EarningAfterTax（含少数股东），不得拿 ProfitToShareholders 冒充
    assert fields["net_profit"]["values"]["FY2026Q3"]["source"]["field"] == "EarningAfterTax"
    assert fields["total_revenue"]["values"]["FY2026Q3"]["value"] == 708952.0
    assert fields["total_profit"]["values"]["FY2026Q3"]["source"]["field"] == "EarningBeforeTax"
    assert fields["income_tax"]["values"]["FY2026Q3"]["value"] == 41170.0  # 归一化为正值
    assert fields["accounts_payable"]["values"]["FY2026Q3"]["value"] == 368585.0
    # 毒字段仍然禁止进应收账款
    assert "accounts_receivable" not in fields


# ---------------------------------------------------------------------------
# 5. 美股单位：westock 三大表以百万美元计
# ---------------------------------------------------------------------------


def test_us_westock_envelope_declares_million_unit_scale() -> None:
    from providers.westock import WestockProvider

    def runner(args: list[str]) -> str:
        stmt = args[args.index("--type") + 1]
        rows: list[dict[str, Any]] = [{"_date": "2026-09-30", "code": "usAAPL"}]
        if stmt == "income":
            rows.append({"_date": "2026-09-30", "code": "usAAPL", "Revenue": 400000.0, "BasicEPS_Q": 2.0})
        elif stmt == "balance":
            rows.append({"_date": "2026-09-30", "code": "usAAPL", "TotalAssets": 383285.0})
        else:
            rows.append({"_date": "2026-09-30", "code": "usAAPL", "CFO": 108807.0})
        return __import__("json").dumps(rows)

    provider = WestockProvider(runner=runner)
    env = provider.fetch("financials", "usAAPL", years=10)
    assert env.data["unit_scale"] == 1e6
    fields, _d, _e = map_financials_envelope(env, market="us", currency="USD", fiscal_year_end="09-30")
    # 383,285（百万美元）→ 383,285 USD_mn，而不是 0.383
    assert fields["total_assets"]["values"]["FY2026"]["value"] == pytest.approx(383285.0)


# ---------------------------------------------------------------------------
# 6. L1 原文兜底：跨行科目、港股词表、单位识别
# ---------------------------------------------------------------------------


def test_cn_multiline_label_and_unit_detection() -> None:
    text = (
        "合并现金流量表\n单位：千元\n"
        "购建固定资产、无形资产和其他长期资\n"
        "\n"
        "产支付的现金\n"
        "11,141,889\n"
        "9,333,000\n"
    )
    hit, err = extract_cn_field_from_text(text, "capital_expenditure", "600519/2025_an.txt")
    assert err is None and hit is not None
    assert hit.value_mn == pytest.approx(11141.889)
    assert hit.source["tier"] == "L1"
    assert hit.source["line"] >= 1


def test_cn_rejects_year_tokens_as_amounts() -> None:
    # 「税金及附加 2025 年度」是附注标题，不是金额；必须跳过它继续找真正的表行
    text = (
        "合并利润表\n单位：元\n"
        "税金及附加 2025 年度 2024 年度\n"
        "税金及附加 1,000,000 900,000\n"
    )
    hit, err = extract_cn_field_from_text(text, "tax_surcharge", "x.txt")
    assert err is None and hit is not None
    assert hit.value_mn == pytest.approx(1.0)


def test_hk_one_cell_per_line_layout_does_not_merge_digits() -> None:
    """安踏式排版：标签、附註号、数值各占一行，18 与 4,616 不能拼成 184,616。"""
    text = (
        "單位：人民幣百萬元\n"
        "流動資產\n"
        "存貨\n"
        "17\n"
        "12,152\n"
        "10,760\n"
        "應收貿易賬款\n"
        "18\n"
        "4,616\n"
        "4,463\n"
    )
    hit, err = extract_hk_field_from_text(text, "accounts_receivable", "02020/2025_an.txt")
    assert err is None and hit is not None
    assert hit.value_mn == 4616.0


def test_hk_debt_dividends_buyback_and_shares_extraction() -> None:
    text = (
        "綜合現金流量表\n單位：人民幣百萬元\n"
        "融資活動現金流量\n"
        "融資活動\n"
        "購回股份所付款項\n"
        "26(g)\n"
        "(1,952)\n"
        "已付本公司股東之股息\n"
        "27\n"
        "(6,585)\n"
        "非流動負債\n"
        "借貸\n"
        "20\n"
        "23,302\n"
        "流動負債\n"
        "借貸\n"
        "20\n"
        "11,532\n"
        "本期其他段落：償還短期借款\n"
        "(121,385)\n"
        "已發行股份總數為 2,796,653,300股。\n"
    )
    debt, err = extract_hk_interest_bearing_debt_from_text(text, "x.txt")
    assert err is None and debt is not None
    assert debt.value_mn == pytest.approx(34834.0)  # 23,302 + 11,532，且不含偿还款项

    div, div_err = extract_hk_field_from_text(text, "dividends_paid", "x.txt")
    assert div_err is None and div is not None and div.value_mn == 6585.0

    bb, bb_err = extract_hk_field_from_text(text, "buyback_paid", "x.txt")
    assert bb_err is None and bb is not None and bb.value_mn == 1952.0

    shares, sh_err = extract_hk_total_shares_from_text(text, "x.txt")
    assert sh_err is None and shares is not None and shares.value_mn == 2796653300.0


def test_hk_capex_two_line_sum_with_one_cell_per_line() -> None:
    text = (
        "投資活動\n單位：人民幣百萬元\n"
        "購買物業、廠房及設備所付款項\n"
        "(1,208)\n"
        "(1,412)\n"
        "支付在建工程款項\n"
        "(1,297)\n"
        "(846)\n"
        "購買無形資產所付款項\n"
        "(145)\n"
        "(133)\n"
    )
    hit, err = extract_hk_capex_from_text(text, "x.txt")
    assert err is None and hit is not None
    assert hit.value_mn == pytest.approx(1353.0)  # 1,208 + 145（在建工程不计入，口径见需求单）


# ---------------------------------------------------------------------------
# 7. 报告期与文件匹配：年报不得冒充季报
# ---------------------------------------------------------------------------


def test_annual_report_is_never_used_for_a_quarterly_period(tmp_path: Path) -> None:
    cdir = tmp_path / "ir" / "sh600519"
    cdir.mkdir(parents=True)
    annual = cdir / "600519_贵州茅台_2025_an.txt"
    annual.write_text(
        "合并现金流量表\n单位：元\n"
        "购建固定资产、无形资产和其他长期资产支付的现金 6,300,000,000.00\n",
        encoding="utf-8",
    )
    store = IrMaterialsStore(tmp_path / "ir")

    assert _pick_filing_for_period(store.find_filings("sh600519"), "FY2025") == annual
    assert _pick_filing_for_period(store.find_filings("sh600519"), "FY2025Q3") is None
    assert _filing_kind("00700_腾讯控股_2025_an.txt") == "FY"
    assert _filing_kind("02020_安踏体育_2026_ir.txt") == "H1"

    patch = build_fallback_patch("sh600519", ["FY2025Q3"], store, "CNY")
    assert patch["fields"] == {}


def test_new_symbol_writes_into_the_canonical_directory(tmp_path: Path) -> None:
    store = IrMaterialsStore(tmp_path / "ir")
    assert store.company_dir("000333").name == "sz000333"
    assert store.company_dir("02020").name == "hk02020"
    # 既有裸目录仍按原位读取
    (tmp_path / "ir" / "600519").mkdir(parents=True)
    assert store.company_dir("600519").name == "600519"


# ---------------------------------------------------------------------------
# 8. 信封校验：显式「没找到」是合法结果
# ---------------------------------------------------------------------------


def test_transcript_not_found_envelope_is_valid() -> None:
    env = Envelope(
        domain="transcript",
        symbol="hk02020",
        provider="transcript",
        data={"kind": "none", "files": [], "period": None},
        ccy="HKD",
        notes=["人工检索指引：..."],
    )
    ok, errs = check_envelope("transcript", env.to_dict())
    assert ok, errs


def test_profile_envelope_requires_a_name() -> None:
    good = Envelope(
        domain="profile",
        symbol="sh600519",
        provider="westock",
        data={"name": "贵州茅台", "industry": "食品饮料"},
        ccy="CNY",
    )
    assert check_envelope("profile", good.to_dict())[0] is True
    bad = Envelope(domain="profile", symbol="sh600519", provider="westock", data={}, ccy="CNY")
    assert check_envelope("profile", bad.to_dict())[0] is False


# ---------------------------------------------------------------------------
# 9. 恒等式派生：只在缺值时补，不覆盖真值
# ---------------------------------------------------------------------------


def test_identity_derivation_fills_only_missing_periods() -> None:
    from builders.bundle_builder import _derive_identity_fields

    fields: dict[str, dict[str, Any]] = {
        "net_profit": {
            "unit": "CNY_mn",
            "cumulative": True,
            "values": {"FY2025": {"value": 103.0, "period_end": "2025-12-31", "source": {"tier": "L2"}}},
        },
        "parent_net_profit": {
            "unit": "CNY_mn",
            "cumulative": True,
            "values": {"FY2025": {"value": 100.0, "period_end": "2025-12-31", "source": {"tier": "L2"}}},
        },
        "minority_interest_income": {
            "unit": "CNY_mn",
            "cumulative": True,
            "values": {"FY2024": {"value": 9.9, "period_end": "2024-12-31", "source": {"tier": "L1"}}},
        },
    }
    notes = _derive_identity_fields(fields)
    assert fields["minority_interest_income"]["values"]["FY2025"]["value"] == 3.0
    assert fields["minority_interest_income"]["values"]["FY2024"]["value"] == 9.9  # 真值不被覆盖
    assert any("minority_interest_income" in n for n in notes)


# ---------------------------------------------------------------------------
# 10. Real-world bug fixes (2026-12-06): year substring, CN Big-4 parser, SEC XBRL
# ---------------------------------------------------------------------------


def test_year_substring_never_matches_stock_code_prefix(tmp_path: Path) -> None:
    """hk02020：股票代码 02020 含 '2020'，不得把 2018 年报或 2025 中报误判为 2020 期。"""
    from builders.filing_fetcher import _pick_pdf_without_txt

    txt_2018 = tmp_path / "02020_安踏体育_2018_an.txt"
    txt_2025_ir = tmp_path / "02020_安踏体育_2025_ir.txt"
    txt_hk_2018 = tmp_path / "hk02020_安踏体育_2018_an.txt"
    txt_bare_2025 = tmp_path / "2025_an.txt"
    for p in (txt_2018, txt_2025_ir, txt_hk_2018, txt_bare_2025):
        p.write_text("綜合損益表", encoding="utf-8")

    assert _pick_filing_for_period([txt_2018], "FY2020") is None
    assert _pick_filing_for_period([txt_hk_2018], "FY2020") is None
    assert _pick_filing_for_period([txt_2025_ir], "FY2020H1") is None
    assert _pick_filing_for_period([txt_bare_2025], "FY2025") == txt_bare_2025

    txt_2020 = tmp_path / "02020_安踏体育_2020_an.txt"
    txt_2020.write_text("綜合損益表", encoding="utf-8")
    assert _pick_filing_for_period([txt_2018, txt_2020], "FY2020") == txt_2020

    pdf_dir = tmp_path / "pdf_only"
    pdf_dir.mkdir()
    pdf_2018 = pdf_dir / "02020_安踏体育_2018_an.pdf"
    pdf_2020 = pdf_dir / "02020_安踏体育_2020_an.pdf"
    pdf_2018.write_bytes(b"%PDF-1.4")
    pdf_2020.write_bytes(b"%PDF-1.4")
    assert _pick_pdf_without_txt([pdf_2018], "FY2020") is None
    assert _pick_pdf_without_txt([pdf_2018, pdf_2020], "FY2020") == pdf_2020


def test_cn_big4_statement_ignores_prose_and_quarterly_summary() -> None:
    """A 股四大所「合并及公司*」报表 + 千元单位 + 中文附注号：拒绝正文 亿 口径与分季度表。"""
    from builders.filings_fallback import PARSER_VERSION

    assert tuple(int(x) for x in PARSER_VERSION.split(".")) >= (2, 6)

    midea_like = (
        "致股东的信\n"
        "公司 2025 年营业总收入4,585 亿元，同比增长 12%。\n"
        "分季度主要财务指标\n"
        "单位：千元\n"
        "营业收入 127,838,538 123,285,176\n"
        "审计报告及财务报表附注\n"
        "在合并日前实现的净利润在合并利润表中单列项目反映。\n"
        "合并及公司资产负债表\n"
        "(除特别注明外，金额单位为人民币千元)\n"
        "货币资金 四(1) 85,247,150 140,410,308\n"
        "应收账款 四(5) 40,450,097 35,798,974\n"
        "存货 四(11) 64,628,834 63,339,188\n"
        "资产总计 608,791,766 604,351,853\n"
        "合并及公司资产负债表(续)\n"
        "合同负债 四(31) 46,993,060 49,254,717\n"
        "负债合计 372,367,543 376,684,462\n"
        "归属于母公司股东权益合计 223,221,305 216,750,057\n"
        "股东权益合计 236,424,223 227,667,391\n"
        "2025 年度合并及公司利润表\n"
        "(除特别注明外，金额单位为人民币千元)\n"
        "一、营业总收入 458,502,407 409,084,266\n"
        "其中：营业收入 四(48),\n"
        "十八(3) 456,451,731 407,149,600\n"
        "减：营业成本 四(48) (335,989,528) (299,584,935)\n"
        "税金及附加 四(50) (2,217,289) (2,119,625)\n"
        "销售费用 四(51) (42,891,490) (38,753,649)\n"
        "管理费用 四(52) (16,092,311) (14,505,864)\n"
        "研发费用 四(53) (17,787,624) (16,232,771)\n"
        "二、营业利润 52,978,773 46,393,752\n"
        "归属于母公司股东的\n"
        "净利润 43,945,411 38,537,237\n"
        "2025 年度合并及公司现金流量表\n"
        "(除特别注明外，金额单位为人民币千元)\n"
        "经营活动产生/(使用)的现金流量净额 53,345,930 60,511,572\n"
        "购建固定资产、无形资产和其他长期资产支付的\n"
        "现金 (11,141,889) (7,839,636)\n"
        "财务报表附注\n"
        "经营活动产生的现金流量净额 9,999,999\n"
    )
    expected = {
        "total_revenue": 458502.407,
        "operating_revenue": 456451.731,
        "operating_cost": 335989.528,
        "sell_expense": 42891.49,
        "admin_expense": 16092.311,
        "rd_expense": 17787.624,
        "operating_profit": 52978.773,
        "parent_net_profit": 43945.411,
        "cash_and_equivalents": 85247.15,
        "accounts_receivable": 40450.097,
        "contract_liab": 46993.06,
        "total_assets": 608791.766,
        "parent_equity": 223221.305,
        "total_equity": 236424.223,
        "operating_cash_flow": 53345.93,
        "capital_expenditure": 11141.889,
    }
    for fname, exp in expected.items():
        hit, err = extract_cn_field_from_text(midea_like, fname, "sz000333/000333_美的集团_2025_an.txt")
        assert err is None and hit is not None, f"{fname} failed: {err}"
        assert hit.value_mn == pytest.approx(exp, rel=1e-5), f"{fname}: got {hit.value_mn} != {exp}"


def test_sec_xbrl_earliest_disclosed_at_and_us_derived_operating_profit() -> None:
    """usNKE：比较期 filed 不得覆盖历史首发披露日；缺 OperatingIncomeLoss 时用毛利减 SG&A 推导营业利润。"""
    from builders.bundle_builder import _derive_operating_profit
    from providers.sec_xbrl import INCOME_SPECS, _extract_table

    facts = {
        "us-gaap": {
            "NetIncomeLoss": {
                "units": {
                    "USD": [
                        {
                            "start": "2023-06-01",
                            "end": "2024-05-31",
                            "val": 5_700_000_000,
                            "form": "10-K",
                            "filed": "2024-07-25",
                            "fy": 2024,
                            "fp": "FY",
                        },
                        # Comparative column inside FY2026 10-K filed two years later (slight restatement)
                        {
                            "start": "2023-06-01",
                            "end": "2024-05-31",
                            "val": 5_710_000_000,
                            "form": "10-K",
                            "filed": "2026-07-15",
                            "fy": 2026,
                            "fp": "FY",
                        },
                    ]
                }
            }
        }
    }
    rows, ccy = _extract_table(facts, INCOME_SPECS, "usNKE", is_instant=False)
    assert ccy == "USD" and len(rows) == 1
    assert rows[0]["NetIncome"] == 5_710_000_000.0  # value uses latest restated filing
    assert rows[0]["filed"] == "2026-07-15"  # latest filing provenance preserved
    assert rows[0]["disclosed_at"] == "2024-07-25"  # point-in-time first disclosure date

    _flds, disclosures, _pes = map_financials_envelope(
        Envelope(domain="financials", symbol="usNKE", provider="sec_xbrl", data={"income": rows}, as_of="2026-10-02", ccy="USD"),
        market="us",
        currency="USD",
        fiscal_year_end="05-31",
        as_of="2026-10-02",
    )
    assert disclosures["FY2024"] == "2024-07-25"

    # Derived operating_profit when OperatingIncomeLoss is omitted
    fields: dict[str, dict[str, Any]] = {
        "gross_profit": {
            "unit": "USD_mn",
            "cumulative": True,
            "values": {
                "FY2025": {"value": 19790.0, "period_end": "2025-05-31", "source": {"tier": "L1", "provider": "sec_xbrl"}},
                "FY2024": {"value": 22887.0, "period_end": "2024-05-31", "source": {"tier": "L1", "provider": "sec_xbrl"}},
            },
        },
        "sga_expense": {
            "unit": "USD_mn",
            "cumulative": True,
            "values": {
                "FY2025": {"value": 16088.0, "period_end": "2025-05-31", "source": {"tier": "L1", "provider": "sec_xbrl"}},
                "FY2024": {"value": 16576.0, "period_end": "2024-05-31", "source": {"tier": "L1", "provider": "sec_xbrl"}},
            },
        },
        "rd_expense": {
            "unit": "USD_mn",
            "cumulative": True,
            "values": {
                "FY2024": {"value": 100.0, "period_end": "2024-05-31", "source": {"tier": "L1", "provider": "sec_xbrl"}},
            },
        },
        "operating_profit": {
            "unit": "USD_mn",
            "cumulative": True,
            "values": {
                "FY2024": {"value": 6500.0, "period_end": "2024-05-31", "source": {"tier": "L1", "provider": "sec_xbrl"}},
            },
        },
    }
    note = _derive_operating_profit(fields, "us")
    assert note is not None
    assert fields["operating_profit"]["values"]["FY2025"]["value"] == 3702.0
    assert fields["operating_profit"]["values"]["FY2025"]["source"]["derived"] == "gross_profit - sga_expense"
    assert fields["operating_profit"]["values"]["FY2024"]["value"] == 6500.0  # reported value never overwritten
