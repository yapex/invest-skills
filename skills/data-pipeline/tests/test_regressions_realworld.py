"""Regression tests distilled from the 2026-12-05 real-symbol runs (A/H/US 六只标的).

每一条都对应一次真实跑数中暴露过的缺陷，断言的是「错误不再发生」，不是实现细节。
"""

from __future__ import annotations

from datetime import date
import json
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


def test_detect_filing_currency_prefers_hkd_unit_clause_over_broad_rmb_mentions() -> None:
    from builders.filings_fallback import detect_filing_currency

    text = (
        "（除另有註明外，於本公告中的財務數字均以港元為單位）\n"
        "滬深港通北向交易人民幣2,124億元。\n"
        "雙櫃台人民幣計價股份與人民幣債券結算量持續上升。\n"
        "人民幣外匯期貨成交量創新高，人民幣存款增加。\n"
    )
    assert detect_filing_currency(text) == "HKD"


def test_hkex_q3_statement_header_unit_scale_detected_as_million() -> None:
    from builders.filings_fallback import _UNIT_ANY_RE, _scale_of_unit_match

    header = "| | 截至2026年9月30日止九個月百萬元 | 截至2025年9月30日止九個月百萬元 |"
    match = _UNIT_ANY_RE.search(header)
    assert match is not None
    assert _scale_of_unit_match(match) == 1e6


def test_derive_identity_fields_prefers_operating_revenue_and_marks_derived_true() -> None:
    from builders.bundle_builder import _derive_identity_fields

    fields: dict[str, dict[str, Any]] = {
        "total_revenue": {
            "unit": "CNY_mn",
            "cumulative": True,
            "values": {
                "FY2026Q3": {
                    "value": 133283.6525,
                    "period_end": "2026-09-30",
                    "source": {"tier": "L1", "file": "600519_q3.txt", "line": 605},
                }
            },
        },
        "operating_revenue": {
            "unit": "CNY_mn",
            "cumulative": True,
            "values": {
                "FY2026Q3": {
                    "value": 130970.7436,
                    "period_end": "2026-09-30",
                    "source": {"tier": "L1", "file": "600519_q3.txt", "line": 608},
                }
            },
        },
        "operating_cost": {
            "unit": "CNY_mn",
            "cumulative": True,
            "values": {
                "FY2026Q3": {
                    "value": 13645.7189,
                    "period_end": "2026-09-30",
                    "source": {"tier": "L1", "file": "600519_q3.txt", "line": 619},
                }
            },
        },
    }
    derived = _derive_identity_fields(fields)
    assert any("operating_revenue - operating_cost" in d for d in derived)
    cell = fields["gross_profit"]["values"]["FY2026Q3"]
    assert cell["value"] == pytest.approx(117325.0247, abs=1e-4)
    assert cell["derived"] is True
    assert cell["source"]["derived"] == "operating_revenue - operating_cost"


def test_hk_vertical_section_totals_pick_current_col_and_ignore_page_numbers() -> None:
    from builders.filings_fallback import _compact, _extract_hk_section_total_from_doc

    lines = [
        "簡明綜合財務狀況表",
        "於二零二六年九月三十日",
        "未經審核",
        "經審核",
        "二零二六年",
        "二零二五年",
        "九月三十日",
        "十二月三十一日",
        "附註",
        "人民幣百萬元",
        "人民幣百萬元",
        "資產",
        "非流動資產",
        " 物業、設備及器材",
        "242,500",
        "149,905",
        " 定期存款",
        "41,215",
        "70,302",
        " ",
        "1,638,573",
        "1,443,526",
        " ",
        "流動資產",
        " 存貨",
        "727",
        "530",
        " 現金及現金等價物",
        "231,717",
        "141,041",
        " ",
        "708,144",
        "595,460",
        " ",
        "資產總額",
        "2,346,717",
        "2,038,986",
        "負債",
        "非流動負債",
        " 借款",
        "291,379",
        "208,369",
        " 遞延收入",
        "1,994",
        "2,210",
        " ",
        "385,170",
        "330,190",
        "",
        "二零二五年年報",
        "133",
        "簡明綜合財務狀況表",
        "於二零二五年十二月三十一日",
        "2025",
        "2024",
        "附註",
        "人民幣百萬元",
        "人民幣百萬元",
        "流動負債",
        " 應付賬款",
        "199,176",
        "121,127",
        " 遞延收入",
        "129,400",
        "110,309",
        " ",
        "543,416",
        "412,751",
        " ",
        "負債總額",
        "1,048,773",
        "797,921",
    ]
    doc = _compact(lines, is_markdown=False)
    expected = {
        "non_current_assets": (1_638_573.0, "1,638,573"),
        "current_assets": (708_144.0, "708,144"),
        "non_current_liabilities": (385_170.0, "385,170"),
        "current_liabilities": (543_416.0, "543,416"),
    }
    for field, (want_val, want_tok) in expected.items():
        hit, err = _extract_hk_section_total_from_doc(doc, field, "hk00700/2026_q3.txt")
        assert err is None and hit is not None, (field, err)
        assert hit.value_mn == pytest.approx(want_val), (field, hit.value_mn, want_val)
        want_line = lines.index(want_tok) + 1
        assert hit.source["line"] == want_line, (field, hit.source["line"], want_line)


def test_hk_section_total_rejects_summary_table_and_unsubtotaled_vertical_section() -> None:
    from builders.filings_fallback import _compact, _extract_hk_section_total_from_doc

    summary_lines = [
        "綜合財務狀況表",
        "（百萬元）",
        "非流動資產",
        "33,554",
        "28,053",
        "24,977",
        "23,573",
        "24,235",
        "23,413",
        "23,856",
        "20,165",
        "19,586",
        "19,508",
        "流動資產",
        "547,221",
        "353,576",
        "316,202",
        "382,478",
        "375,069",
        "375,693",
        "255,195",
        "235,783",
        "298,018",
        "227,810",
        "流動負債",
        "(518,875) (324,525) (286,511) (352,948) (345,964) (346,334) (230,937) (213,581) (278,566) (210,688)",
        "非流動負債",
        "(3,171)",
        "(2,697)",
        "(2,872)",
        "(3,004)",
        "(3,430)",
        "(3,536)",
        "(3,613)",
        "(1,464)",
        "(1,663)",
        "(4,246)",
        "股本權益總額",
        "58,729",
    ]
    summary_doc = _compact(summary_lines, is_markdown=False)
    for field in ("non_current_assets", "current_assets", "current_liabilities", "non_current_liabilities"):
        hit, _err = _extract_hk_section_total_from_doc(summary_doc, field, "hk00388/2025_an.txt")
        assert hit is None, (field, hit)

    unsubtotaled_lines = [
        "綜合財務狀況表",
        "於二零二五年十二月三十一日",
        "人民幣百萬元",
        "非流動資產",
        " 物業、設備及器材",
        "50,000",
        "40,000",
        " 商譽",
        "10,000",
        "9,000",
        "流動資產",
        " 存貨",
        "500",
        "400",
        "資產總額",
        "60,500",
        "49,400",
    ]
    unsub_doc = _compact(unsubtotaled_lines, is_markdown=False)
    hit_nca, _err_nca = _extract_hk_section_total_from_doc(unsub_doc, "non_current_assets", "hk00001/2025_an.txt")
    assert hit_nca is None, hit_nca


def test_hk_vertical_5col_and_4col_cumulative_interest_and_accrual_capex() -> None:
    from builders.filings_fallback import extract_hk_field_from_text

    q3_lines = [
        "其他財務資料",
        "未經審核",
        "未經審核",
        "截至下列日期止三個月",
        "截至下列日期止九個月",
        "二零二六年",
        "九月三十日",
        "二零二六年",
        "六月三十日",
        "二零二五年",
        "九月三十日",
        "二零二六年",
        "九月三十日",
        "二零二五年",
        "九月三十日",
        "（人民幣百萬元，另有指明者除外）",
        "EBITDA (a)",
        "79,439",
        "85,776",
        "80,357",
        "249,382",
        "233,641",
        "利息及相關開支",
        "3,672",
        "3,212",
        "3,206",
        "10,018",
        "10,133",
        "資本開支(d)",
        "81,433",
        "52,784",
        "12,983",
        "166,153",
        "59,566",
    ]
    q3_text = "\n".join(q3_lines)
    hit_ie, err_ie = extract_hk_field_from_text(q3_text, "interest_expense", "hk00700/2026_q3.txt")
    assert err_ie is None and hit_ie is not None, err_ie
    assert hit_ie.value_mn == pytest.approx(10_018.0)
    assert hit_ie.source["line"] == q3_lines.index("10,018") + 1

    hit_cap, err_cap = extract_hk_field_from_text(q3_text, "capital_expenditure_accrual", "hk00700/2026_q3.txt")
    assert err_cap is None and hit_cap is not None, err_cap
    assert hit_cap.value_mn == pytest.approx(166_153.0)
    assert hit_cap.source["line"] == q3_lines.index("166,153") + 1

    an_lines = [
        "其他財務資料",
        "未經審核",
        "截至下列日期止三個月",
        "截至下列日期止年度",
        "二零二五年",
        "十二月三十一日",
        "二零二五年",
        "九月三十日",
        "二零二四年",
        "十二月三十一日",
        "二零二五年",
        "十二月三十一日",
        "二零二四年",
        "十二月三十一日",
        "（人民幣百萬元，另有指明者除外）",
        "利息及相關開支",
        "3,323",
        "3,206",
        "3,340",
        "13,456",
        "12,447",
    ]
    hit_an, err_an = extract_hk_field_from_text("\n".join(an_lines), "interest_expense", "hk00700/2025_an.txt")
    assert err_an is None and hit_an is not None, err_an
    assert hit_an.value_mn == pytest.approx(13_456.0)

    ir_lines = [
        "10 財務成本",
        "未經審核",
        "未經審核",
        "截至六月三十日止三個月",
        "截至六月三十日止六個月",
        "二零二六年",
        "二零二五年",
        "二零二六年",
        "二零二五年",
        "人民幣百萬元人民幣百萬元人民幣百萬元人民幣百萬元",
        "利息及相關開支",
        "3,212",
        "3,541",
        "6,346",
        "6,927",
    ]
    hit_ir, err_ir = extract_hk_field_from_text("\n".join(ir_lines), "interest_expense", "hk00700/2026_ir.txt")
    assert err_ir is None and hit_ir is not None, err_ir
    assert hit_ir.value_mn == pytest.approx(6_346.0)


def test_hk_usgaap_vertical_q3_mda_pct_table_and_english_prose_interest_expense() -> None:
    from builders.filings_fallback import extract_hk_field_from_text

    # Scenario A: 09961 vertical 4-col Q3 IS (>60 lines between split header and 利息支出)
    q3_lines = [
        "攜程集團有限公司",
        "未經審核綜合利潤╱（虧損）表",
        "（除股份及每股數據外，以百萬元列示）",
        "截至2025年",
        "9月30日",
        "止3個月",
        "截至2026年",
        "6月30日",
        "止3個月",
        "截至2026年",
        "9月30日",
        "止3個月",
        "截至2026年",
        "9月30日",
        "止3個月",
        "人民幣",
        "人民幣",
        "人民幣",
        "美元",
        "（百萬元）",
        "（百萬元）",
        "（百萬元）",
        "（百萬元）",
        "淨營業收入合計",
        "18,338",
        "15,663",
        "19,253",
        "2,872",
        "營業成本",
        "(3,359)",
        "(3,160)",
        "(3,646)",
        "(544)",
    ]
    for i in range(15):
        q3_lines.extend([f"營業費用項目{i}", "100", "110", "120", "17"])
    q3_lines.extend([
        "利息支出",
        "(183)",
        "(117)",
        "(93)",
        "(14)",
        "其他收入╱（支出）",
        "17,032",
        "(1,199)",
        "152",
        "23",
    ])
    hit_q3, err_q3 = extract_hk_field_from_text("\n".join(q3_lines), "interest_expense", "hk09961/2026_q3.txt")
    assert err_q3 is None and hit_q3 is not None, err_q3
    assert hit_q3.value_mn == pytest.approx(93.0)
    assert hit_q3.is_single_quarter is True

    # Scenario B: MD&A table with alternating % columns before audited income statement
    mda_md = "\n".join([
        "## 經營業績",
        "下表載列所示期間我們綜合營運報表概要(按絕對金額及佔收入合計的百分比列示）。",
        "截至12月31日止年度",
        "<table><tr><td></td><td colspan=\"2\">2023年</td><td colspan=\"2\">2024年</td><td colspan=\"3\">2025年</td></tr>"
        "<tr><td></td><td>人民幣</td><td>%</td><td>人民幣</td><td>%</td><td>人民幣</td><td>美元</td><td>%</td></tr>"
        "<tr><td></td><td></td><td></td><td>(百萬元，百分比除外)</td><td></td><td></td><td></td><td></td></tr>"
        "<tr><td>利息支出</td><td>(2,067)</td><td>(5)</td><td>(1,735)</td><td>(3)</td><td>(849)</td><td>(121)</td><td>(1)</td></tr></table>",
        "香港，2026年4月28日",
        "攜程集團有限公司",
        "## 綜合利潤及全面利潤表截至2023年、2024年及2025年12月31日止年度(除股份及每股數據外，以百萬元列示)",
        "<table><tr><td></td><td>2023年</td><td>2024年</td><td>2025年</td><td>2025年</td></tr>"
        "<tr><td></td><td>人民幣</td><td>人民幣</td><td>人民幣</td><td>美元</td></tr>"
        "<tr><td>收入合計</td><td>44,562</td><td>53,377</td><td>62,510</td><td>8,939</td></tr>"
        "<tr><td>營業成本</td><td>(8,121)</td><td>(9,975)</td><td>(12,122)</td><td>(1,733)</td></tr>"
        "<tr><td>利息支出</td><td>(2,067)</td><td>(1,735)</td><td>(849)</td><td>(121)</td></tr></table>",
    ])
    hit_mda, err_mda = extract_hk_field_from_text(mda_md, "interest_expense", "hk09961/2025_an.md")
    assert err_mda is None and hit_mda is not None, err_mda
    assert hit_mda.value_mn == pytest.approx(849.0)

    # Scenario C: English narrative paragraph before English income statement table
    en_md = "\n".join([
        "Interest Expense",
        "",
        "Interest expense decreased by 16% to RMB1.7 billion (US$238 million) in 2024 from RMB2.1 billion in 2023.",
        "",
        "## Consolidated Statements of Income",
        "For the years ended December 31, 2022, 2023 and 2024",
        "(in millions)",
        "| | 2022 RMB | 2023 RMB | 2024 RMB | 2024 USD |",
        "| --- | --- | --- | --- | --- |",
        "| Total revenues | 20,055 | 44,562 | 53,377 | 7,312 |",
        "| Cost of revenues | (4,513) | (8,121) | (9,975) | (1,366) |",
        "| Interest expense | (1,514) | (2,067) | (1,735) | (238) |",
    ])
    hit_en, err_en = extract_hk_field_from_text(en_md, "interest_expense", "hk09961/TCOM_2024_an.md")
    assert err_en is None and hit_en is not None, err_en
    assert hit_en.value_mn == pytest.approx(1_735.0)


def test_hk_bs_multi_sum_vertical_ascending_col_and_nil_dash() -> None:
    from builders.filings_fallback import extract_hk_field_from_text

    text = "\n".join([
        "未經審核綜合資產負債表",
        "（除股份及每股數據外，以百萬元列示）",
        "2025年",
        "12月31日",
        "2026年",
        "9月30日",
        "2026年",
        "9月30日",
        "人民幣",
        "人民幣",
        "美元",
        "（百萬元）",
        "（百萬元）",
        "（百萬元）",
        "資產",
        "非流動資產",
        "預付款項",
        "10,000",
        "15,000",
        "2,100",
        "流動資產",
        "預付款項",
        "–",
        "5,000",
        "700",
        "資產總額",
        "200,000",
        "220,000",
        "31,000",
        "流動負債",
        "負債總額",
        "100,000",
        "110,000",
        "15,500",
    ])
    hit, err = extract_hk_field_from_text(text, "prepayment", "hk09961/2026_q3.txt")
    assert err is None and hit is not None, err
    assert hit.value_mn == pytest.approx(20_000.0)


def test_parser_version_bumped_for_hk_column_alignment_fix() -> None:
    from builders.filings_fallback import PARSER_VERSION

    assert tuple(int(x) for x in PARSER_VERSION.split(".")) >= (2, 15)


def test_cn_finance_subitems_other_income_buyback_and_fin_sub_extraction(
    tmp_path: Path,
) -> None:
    """Moutai-pattern CN filings:
    - other_income extracted cleanly from 合并利润表
    - interest_income & interest_expense extracted STRICTLY below 财务费用 (never top-level fin-sub lines)
    - 2018 blank current-column 其中：利息费用 (val in prev col via line gaps) -> 0.0 (asserted_zero)
    - 2019 blank both columns 其中：利息费用 -> 0.0 (asserted_zero)
    - 2021 single val in current col (symmetric gaps) -> 13.5299M
    - buyback_paid extracted from 现金流量表附注 支付的其他与筹资活动有关的现金 (and 0.0 when table lacks buyback)
    - fin_sub_supplemental carries exact signed 4 OCF adjustment items matching calc_fin_sub_ocf
    """
    from builders.filings_fallback import PARSER_VERSION, build_fallback_patch
    from storage.ir_materials import IrMaterialsStore

    assert tuple(int(x) for x in PARSER_VERSION.split(".")) >= (2, 16)

    ir = IrMaterialsStore(tmp_path / "ir")
    cdir = ir.company_dir("sh600519")
    cdir.mkdir(parents=True, exist_ok=True)

    # 2018 annual: 其中：利息费用 has prev-col value only (gap_before=2, gap_after=0) -> current=0.0
    (cdir / "600519_贵州茅台_2018_an.txt").write_text(
        "单位：元 币种：人民币\n"
        "合并利润表\n"
        "利息收入\n28\n3,559,634,363.70\n2,844,310,646.33\n"
        "利息支出\n28\n136,317,779.84\n135,187,797.06\n"
        "财务费用\n33\n-3,521,209.23\n-55,722,346.19\n"
        "其中：利息费用\n\n\n880,974.99\n"
        "利息收入\n\n14,410,823.72\n60,687,396.93\n"
        "加：其他收益\n35\n9,634,135.00\n\n"
        "三、营业利润\n51,342,987,700.00\n38,940,007,500.00\n",
        encoding="utf-8",
    )
    # 2021 annual: 其中：利息费用 has current-col value only (gap_before=1, gap_after=1) -> 13.5299M
    (cdir / "600519_贵州茅台_2021_an.txt").write_text(
        "单位：元 币种：人民币\n"
        "合并利润表\n"
        "利息收入\n36\n3,274,123,720.13\n3,077,859,584.49\n"
        "利息支出\n36\n173,897,197.98\n111,128,537.31\n"
        "财务费用\n41\n-934,523,406.02\n-234,610,582.44\n"
        "其中：利息费用\n\n13,529,867.76\n\n"
        "利息收入\n\n944,578,412.02\n278,697,733.32\n"
        "加：其他收益\n42\n20,515,911.19\n13,138,152.69\n"
        "三、营业利润\n74,750,880,800.00\n66,635,079,900.00\n"
        "支付的其他与筹资活动有关的现金\n√适用 □不适用\n"
        "单位：元 币种：人民币\n项目\n本期发生额\n上期发生额\n"
        "偿还租赁负债支付的金额\n110,478,781.87\n122,315,261.93\n"
        "合计\n110,478,781.87\n122,315,261.93\n",
        encoding="utf-8",
    )
    # 2025 annual: both columns blank avoided, note buyback 6,120.58M, fin-sub BS/CF items
    (cdir / "600519_贵州茅台_2025_an.txt").write_text(
        "单位：元 币种：人民币\n"
        "合并资产负债表\n"
        "拆出资金\n2\n99,096,188,059.75\n127,187,293,298.17\n"
        "买入返售金融资产\n9\n8,879,708,146.97\n7,220,310,691.10\n"
        "发放贷款和垫款\n13\n1,553,536,744.78\n2,381,228,475.45\n"
        "吸收存款及同业存放\n30\n18,038,383,776.30\n23,102,858,820.97\n"
        "合并利润表\n"
        "利息收入\n45\n3,216,069,376.12\n3,244,917,681.91\n"
        "利息支出\n45\n175,775,959.12\n105,127,802.03\n"
        "财务费用\n50\n-815,240,284.72\n-1,470,219,863.34\n"
        "其中：利息费用\n28,734,948.29\n14,474,584.09\n"
        "利息收入\n842,988,240.60\n1,476,991,223.18\n"
        "加：其他收益\n51\n28,531,529.30\n21,229,466.81\n"
        "三、营业利润\n110,000,000,000.00\n100,000,000,000.00\n"
        "合并现金流量表\n"
        "客户存款和同业存放款项净增加额\n-774,901,684.37\n-8,659,745,768.25\n"
        "收取利息、手续费及佣金的现金\n2,273,962,213.44\n2,171,830,654.51\n"
        "客户贷款及垫款净增加额\n-1,177,564,668.21\n358,885,355.55\n"
        "存放中央银行和同业款项净增加额\n-22,715,439,598.84\n12,507,272,127.36\n"
        "拆出资金净增加额\n200,000,000.00\n-2,100,000,000.00\n"
        "支付利息、手续费及佣金的现金\n122,430,459.75\n90,000,000.00\n"
        "经营活动产生的现金流量净额\n84,059,000,000.00\n70,000,000,000.00\n"
        "支付的其他与筹资活动有关的现金\n√适用□不适用\n"
        "单位：元\n币种：人民币\n项目\n本期发生额\n上期发生额\n"
        "偿还租赁负债支付的金额\n61,769,291.33\n110,478,781.87\n"
        "回购股票支付的金额\n6,120,578,572.09\n\n"
        "其他\n3,000,000.00\n6,000,000.00\n"
        "合计\n6,185,347,863.42\n116,478,781.87\n",
        encoding="utf-8",
    )
    # 2026Q3: no note table for buyback (must NOT fabricate 0 or grab total);
    # reverse_repo_assets blank in current col -> must NOT grab prev 8,879.7M
    (cdir / "600519_贵州茅台_2026_q3.txt").write_text(
        "单位：元 币种：人民币\n"
        "合并资产负债表\n"
        "卖出回购金融资产款\n123,456.00\n0.00\n"
        "买入返售金融资产\n\n\n8,879,708,146.97\n"
        "存货\n61,390,820,964.46\n61,427,421,796.18\n"
        "吸收存款及同业存放\n17,272,307,944.65\n18,038,383,776.30\n"
        "合并现金流量表\n"
        "回购业务资金净增加额\n\n\n"
        "支付其他与筹资活动有关的现金\n2,910,685,034.76\n6,031,207,701.59\n",
        encoding="utf-8",
    )

    patch = build_fallback_patch("sh600519", ["FY2018", "FY2021", "FY2025", "FY2026Q3"], ir, "CNY")
    flds = patch["fields"]
    # other_income
    assert flds["other_income"]["values"]["FY2018"]["value"] == pytest.approx(9.6341, rel=1e-3)
    assert flds["other_income"]["values"]["FY2025"]["value"] == pytest.approx(28.5315, rel=1e-3)
    # interest_income strictly from 财务费用 sub-section (NOT top-level 3,216M / 3,559M!)
    assert flds["interest_income"]["values"]["FY2018"]["value"] == pytest.approx(14.4108, rel=1e-3)
    assert flds["interest_income"]["values"]["FY2021"]["value"] == pytest.approx(944.5784, rel=1e-3)
    assert flds["interest_income"]["values"]["FY2025"]["value"] == pytest.approx(842.9882, rel=1e-3)
    # interest_expense with blank/prev-col gap handling
    assert flds["interest_expense"]["values"]["FY2018"]["value"] == 0.0
    assert flds["interest_expense"]["values"]["FY2018"]["asserted_zero"] is True
    assert flds["interest_expense"]["values"]["FY2021"]["value"] == pytest.approx(13.5299, rel=1e-3)
    assert flds["interest_expense"]["values"]["FY2025"]["value"] == pytest.approx(28.7349, rel=1e-3)
    # buyback_paid from note (and absent for Q3 without note, 0.0 for 2021 note without buyback line)
    assert flds["buyback_paid"]["values"]["FY2021"]["value"] == 0.0
    assert flds["buyback_paid"]["values"]["FY2021"]["asserted_zero"] is True
    assert flds["buyback_paid"]["values"]["FY2025"]["value"] == pytest.approx(6120.5786, rel=1e-3)
    assert "FY2026Q3" not in (flds.get("buyback_paid") or {}).get("values", {})
    # fin_sub_supplemental
    fin_sub = patch.get("_fin_sub_supplemental") or {}
    fs25 = fin_sub["FY2025"]
    assert fs25["customer_deposits_net"] == pytest.approx(-774.9017, rel=1e-3)
    assert fs25["customer_loans_net"] == pytest.approx(-1177.5647, rel=1e-3)
    assert fs25["central_bank_deposits_net"] == pytest.approx(-22715.4396, rel=1e-3)
    assert fs25["interbank_lending_net"] == pytest.approx(200.0, rel=1e-3)
    assert fs25["fin_sub_interest_income"] == pytest.approx(3216.0694, rel=1e-3)
    assert fs25["fin_sub_interest_expense"] == pytest.approx(175.7760, rel=1e-3)
    assert fs25["absorbed_deposits"] == pytest.approx(18038.3838, rel=1e-3)
    assert fs25["lending_funds"] == pytest.approx(99096.1881, rel=1e-3)
    # Q3 blank current reverse_repo_assets must NOT grab prev-col 8,879.7M
    fs26q3 = fin_sub["FY2026Q3"]
    assert fs26q3.get("reverse_repo_assets") in (None, 0.0)


def test_cn_fin_sub_guards_hithink_interest_expense_and_audits_disclosures_drift(
    tmp_path: Path,
) -> None:
    """1) When L1 fin_sub_supplemental detects a financial subsidiary, hithink L2 InterestExpense
       must be stripped so financial-subsidiary interest never contaminates core-profit expense.
    2) InvestDbStore.read_inventory merges bare-code (600519/) and canonical (sh600519/) dirs,
       and audit_disclosures_line_drift detects line-number drift read-only without editing files.
    """
    from builders.companion import audit_disclosures_line_drift
    from storage.invest_db import InvestDbStore
    from storage.ir_materials import IrMaterialsStore

    ir = IrMaterialsStore(tmp_path / "ir")
    db = InvestDbStore(tmp_path / "db")

    # Bare code dir has bundles; canonical dir has disclosures
    bdir = tmp_path / "db" / "600519" / "bundles"
    bdir.mkdir(parents=True, exist_ok=True)
    (bdir / "FY2025.json").write_text("{}", encoding="utf-8")

    ddir = tmp_path / "db" / "sh600519" / "disclosures"
    ddir.mkdir(parents=True, exist_ok=True)
    disc_file = ddir / "2025FY.json"
    disc_orig = json.dumps(
        {
            "period": "2025FY",
            "source": "~/workspace/ir-materials/sh600519/600519_贵州茅台_2025_an.txt",
            "segments_by_grade": {
                "_loc": "L20-30 主营业务分产品情况（单位：元）",
                "茅台酒": {"rev": 146499906480.49},
            },
        },
        ensure_ascii=False,
    )
    disc_file.write_text(disc_orig, encoding="utf-8")

    cdir = ir.company_dir("sh600519")
    cdir.mkdir(parents=True, exist_ok=True)
    # Place anchor at line 10 (drift = -10 vs declared L20)
    lines = ["填充行"] * 9 + ["主营业务分产品情况 146,499,906,480.49"] + ["尾行"] * 30
    (cdir / "600519_贵州茅台_2025_an.txt").write_text("\n".join(lines), encoding="utf-8")

    inv = db.read_inventory("sh600519")
    assert "FY2025.json" in inv["bundles"]
    assert "2025FY.json" in inv["disclosures"]

    audit = audit_disclosures_line_drift(db, ir, "sh600519")
    assert len(audit) == 1
    assert audit[0]["status"] == "drifted"
    assert audit[0]["entries"][0]["drift"] == -10
    assert audit[0]["entries"][0]["actual_line"] == 10
    # Strict read-only invariant: disclosures file must remain byte-for-byte untouched
    assert disc_file.read_text(encoding="utf-8") == disc_orig

    # build_bundle guard: fin-sub company strips hithink L2 interest_expense, keeps L1 (incl. 0.0)
    from builders.bundle_builder import build_bundle

    (cdir / "600519_贵州茅台_2025_an.txt").write_text(
        "\n".join(
            [
                "填充行",
            ]
            * 9
            + [
                "主营业务分产品情况 146,499,906,480.49",
                "单位：元 币种：人民币",
                "合并资产负债表",
                "吸收存款及同业存放\n18,038,383,776.30\n23,102,858,820.97",
                "合并利润表",
                "利息支出\n175,775,959.12\n105,127,802.03",
                "财务费用\n-815,240,284.72\n-1,470,219,863.34",
                "其中：利息费用\n28,734,948.29\n14,474,584.09",
                "利息收入\n842,988,240.60\n1,476,991,223.18",
                "合并现金流量表",
                "客户存款和同业存放款项净增加额\n-774,901,684.37\n-8,659,745,768.25",
                "客户贷款及垫款净增加额\n-1,177,564,668.21\n358,885,355.55",
                "存放中央银行和同业款项净增加额\n-22,715,439,598.84\n12,507,272,127.36",
                "拆出资金净增加额\n200,000,000.00\n-2,100,000,000.00",
                "经营活动产生的现金流量净额\n84,059,000,000.00\n70,000,000,000.00",
            ]
        ),
        encoding="utf-8",
    )
    (cdir / "600519_贵州茅台_2024_an.txt").write_text(
        "单位：元 币种：人民币\n"
        "合并利润表\n"
        "利息支出\n105,127,802.03\n99,000,000.00\n"
        "财务费用\n-1,470,219,863.34\n-1,200,000,000.00\n"
        "其中：利息费用\n\n\n\n"
        "利息收入\n1,476,991,223.18\n1,200,000,000.00\n",
        encoding="utf-8",
    )

    hithink_fin_sub = {
        "income": [
            {
                "_date": "2023-12-31",
                "InfoPublDate": "2024-04-02",
                "OperatingRevenue": 147_000e6,
                "NPParentCompanyOwners": 74_700e6,
                "InterestExpense": 99_000_000.0,
            },
            {
                "_date": "2024-12-31",
                "InfoPublDate": "2025-04-02",
                "OperatingRevenue": 170_000e6,
                "NPParentCompanyOwners": 86_000e6,
                "InterestExpense": 105_127_802.03,
            },
            {
                "_date": "2025-12-31",
                "InfoPublDate": "2026-04-02",
                "OperatingRevenue": 180_000e6,
                "NPParentCompanyOwners": 90_000e6,
                "InterestExpense": 175_775_959.12,
            },
        ],
        "balance": [{"_date": "2025-12-31", "TotalAssets": 300_000e6}],
        "cashflow": [{"_date": "2025-12-31", "NetOperateCashFlow": 84_059e6}],
    }
    cfg = load_config(ir_root=tmp_path / "ir", db_root=tmp_path / "db", cache_dir=tmp_path / "cache")
    eng_fin = FallbackEngine(
        providers={"hithink": _Stub("hithink", hithink_fin_sub)},
        domain_chains={"financials": ["hithink"]},
        cache=None,
        archive=None,
    )
    bundle_fin, manifest_fin, _ = build_bundle(
        "sh600519",
        target="risk-scan",
        engine=eng_fin,
        config=cfg,
        ir_store=ir,
        db_store=db,
        fallback_filings=True,
        save_db=False,
    )
    ie_vals = (bundle_fin["fields"].get("interest_expense") or {}).get("values") or {}
    assert "FY2023" not in ie_vals  # hithink L2 stripped when L1 has no FY2023 filing
    assert ie_vals["FY2024"]["value"] == 0.0
    assert ie_vals["FY2024"]["source"]["tier"] == "L1"
    assert ie_vals["FY2025"]["value"] == pytest.approx(28.7349, rel=1e-3)
    assert ie_vals["FY2025"]["source"]["tier"] == "L1"
    assert "FY2025" in (manifest_fin.get("fin_sub_supplemental") or {})
    assert not any(
        w.get("field") == "interest_expense" and str(w.get("l2_provider") or "").lower() == "hithink"
        for w in (manifest_fin.get("reconciliation_warnings") or [])
    )
    assert any(d.get("status") == "drifted" for d in (manifest_fin.get("disclosure_line_audit") or []))
    assert disc_file.read_text(encoding="utf-8") == disc_orig

    # Non-fin-sub company: hithink L2 interest_expense must be preserved untouched
    non_fin_cdir = ir.company_dir("sh600001")
    non_fin_cdir.mkdir(parents=True, exist_ok=True)
    (non_fin_cdir / "600001_示例公司_2025_an.txt").write_text(
        "单位：元 币种：人民币\n"
        "合并利润表\n"
        "营业收入\n10,000,000,000.00\n9,000,000,000.00\n"
        "财务费用\n100,000,000.00\n90,000,000.00\n",
        encoding="utf-8",
    )
    hithink_non_fin = {
        "income": [
            {
                "_date": "2025-12-31",
                "InfoPublDate": "2026-04-02",
                "OperatingRevenue": 10_000e6,
                "NPParentCompanyOwners": 1_000e6,
                "InterestExpense": 50_000_000.0,
            }
        ],
        "balance": [{"_date": "2025-12-31", "TotalAssets": 20_000e6}],
        "cashflow": [{"_date": "2025-12-31", "NetOperateCashFlow": 1_500e6}],
    }
    eng_non = FallbackEngine(
        providers={"hithink": _Stub("hithink", hithink_non_fin)},
        domain_chains={"financials": ["hithink"]},
        cache=None,
        archive=None,
    )
    bundle_non, manifest_non, _ = build_bundle(
        "sh600001",
        target="risk-scan",
        engine=eng_non,
        config=cfg,
        ir_store=ir,
        db_store=db,
        fallback_filings=True,
        save_db=False,
    )
    assert bundle_non["fields"]["interest_expense"]["values"]["FY2025"]["value"] == pytest.approx(50.0)
    assert bundle_non["fields"]["interest_expense"]["values"]["FY2025"]["source"]["provider"] == "hithink"
    assert not manifest_non.get("fin_sub_supplemental")


def test_hk_section_total_handles_dense_layout_and_multi_level_note_refs() -> None:
    """P1-1 回归：港股 2019/2020 无空行版面下，剥离前导纯整数附注号并识别 5(c)(i) / 2.2, 18 复合附注，
    防止 current_assets 缺失与 current_liabilities 错取遞延收入。"""
    from builders.filings_fallback import (
        PARSER_VERSION,
        _Text,
        _extract_hk_section_total_from_doc,
    )

    assert tuple(int(x) for x in PARSER_VERSION.split(".")) >= (2, 17)

    # 2019 dense layout (mirrors Tencent 2019 annual report balance sheet)
    lines_2019 = [
        "綜合財務狀況表",
        "於二零一九年十二月三十一日",
        "附註",
        "二零一九年",
        "二零一八年",
        "人民幣百萬元",
        "人民幣百萬元",
        "流動資產",
        "存貨",
        "718",
        "324",
        "應收賬款",
        "30",
        "35,839",
        "28,427",
        "其他金融資產",
        "2.2(a), 26",
        "375",
        "339",
        "定期存款",
        "29",
        "46,911",
        "62,918",
        "現金及現金等價物",
        "31",
        "132,991",
        "97,814",
        "253,968",
        "217,080",
        "資產總額",
        "953,986",
        "723,521",
        "流動負債",
        "應付票據",
        "36",
        "10,534",
        "13,720",
        "其他金融負債",
        "38",
        "5,857",
        "1,200",
        "租賃負債",
        "2.2, 18",
        "3,279",
        "–",
        "遞延收入",
        "5(c)(i)",
        "60,949",
        "42,375",
        "240,156",
        "202,435",
        "負債總額",
        "465,162",
        "367,314",
    ]
    doc19 = _Text(lines_2019)
    ca19, err_ca19 = _extract_hk_section_total_from_doc(doc19, "current_assets", "2019_an.txt")
    cl19, err_cl19 = _extract_hk_section_total_from_doc(doc19, "current_liabilities", "2019_an.txt")
    assert err_ca19 is None and ca19 is not None and ca19.value_mn == pytest.approx(253968.0)
    assert err_cl19 is None and cl19 is not None and cl19.value_mn == pytest.approx(240156.0)

    # 2020 dense layout (mirrors Tencent 2020 annual report balance sheet)
    lines_2020 = [
        "綜合財務狀況表",
        "於二零二零年十二月三十一日",
        "附註",
        "二零二零年",
        "二零一九年",
        "人民幣百萬元",
        "人民幣百萬元",
        "流動資產",
        "應收賬款",
        "30",
        "44,981",
        "35,839",
        "定期存款",
        "29",
        "68,487",
        "46,911",
        "現金及現金等價物",
        "31",
        "152,798",
        "132,991",
        "317,647",
        "253,968",
        "資產總額",
        "1,333,425",
        "953,986",
        "流動負債",
        "其他金融負債",
        "38",
        "5,567",
        "5,857",
        "租賃負債",
        "18",
        "3,822",
        "3,279",
        "遞延收入",
        "5(c)(i)",
        "82,827",
        "60,949",
        "269,079",
        "240,156",
        "負債總額",
        "555,382",
        "465,162",
    ]
    doc20 = _Text(lines_2020)
    ca20, err_ca20 = _extract_hk_section_total_from_doc(doc20, "current_assets", "2020_an.txt")
    cl20, err_cl20 = _extract_hk_section_total_from_doc(doc20, "current_liabilities", "2020_an.txt")
    assert err_ca20 is None and ca20 is not None and ca20.value_mn == pytest.approx(317647.0)
    assert err_cl20 is None and cl20 is not None and cl20.value_mn == pytest.approx(269079.0)

    # Blank-line separated layout (2018/2021 style) stays intact
    lines_2018 = [
        "綜合財務狀況表",
        "於二零一八年十二月三十一日",
        "附註",
        "二零一八年",
        "二零一七年",
        "人民幣百萬元",
        "人民幣百萬元",
        "流動資產",
        "現金及現金等價物",
        "30",
        "97,814",
        "105,697",
        "",
        "217,080",
        "178,446",
        "",
        "資產總額",
        "723,521",
        "554,672",
    ]
    ca18, err_ca18 = _extract_hk_section_total_from_doc(_Text(lines_2018), "current_assets", "2018_an.txt")
    assert err_ca18 is None and ca18 is not None and ca18.value_mn == pytest.approx(217080.0)
