"""Offline unit tests for Phase V2-2: L1ParseCache, full 3-statement L1 parser, and concurrent filing_fetcher."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from builders.filing_fetcher import ensure_filings
from builders.filings_fallback import (
    PARSER_VERSION,
    build_fallback_patch,
    detect_filing_currency,
    extract_cn_field_from_text,
    extract_hk_field_from_text,
)
from builders.l1_cache import L1ParseCache
from core.engine import FallbackEngine
from core.protocol import Envelope
from storage.ir_materials import IrMaterialsStore


# ---------------------------------------------------------------------------
# 1. L1ParseCache tests
# ---------------------------------------------------------------------------


def test_l1_parse_cache_hit_invalidation_and_atomic_write(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    cache = L1ParseCache(cache_dir)
    assert cache.root == cache_dir / "l1_parsed"

    filing = tmp_path / "2025_annual.txt"
    filing.write_text("合并利润表\n单位：元 币种：人民币\n营业收入 100,000,000.00\n", encoding="utf-8")

    assert cache.load(filing, "2.0:cn") is None

    payload = {
        "detected_currency": "CNY",
        "hits": {"operating_revenue": {"value_mn": 100.0, "source": {"tier": "L1", "file": "x", "line": 3, "quote": "营业收入 100,000,000.00"}}},
        "misses": {},
        "extracted_fields": ["operating_revenue"],
    }
    cache.save(filing, "2.0:cn", payload)

    # Atomic write: no leftover .tmp files
    files = list(cache.root.iterdir())
    assert len(files) == 1
    assert not any(".tmp." in f.name for f in files)

    # Exact hit
    assert cache.load(filing, "2.0:cn") == payload

    # parser_version upgrade invalidates
    assert cache.load(filing, "2.1:cn") is None

    # mtime change invalidates
    st = filing.stat()
    os.utime(filing, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
    assert cache.load(filing, "2.0:cn") is None

    # Re-save and verify size change invalidates
    cache.save(filing, "2.0:cn", payload)
    assert cache.load(filing, "2.0:cn") == payload
    filing.write_text(filing.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    assert cache.load(filing, "2.0:cn") is None

    # Corrupted JSON returns None gracefully
    cache.save(filing, "2.0:cn", payload)
    for f in cache.root.glob("*.json"):
        f.write_text("{broken json", encoding="utf-8")
    assert cache.load(filing, "2.0:cn") is None


# ---------------------------------------------------------------------------
# 2. detect_filing_currency tests
# ---------------------------------------------------------------------------


def test_detect_filing_currency_cny_hkd_usd_and_dominant() -> None:
    cn_ar = "合并利润表\n单位：元 币种：人民币\n合并资产负债表\n单位：元 币种：人民币\n"
    assert detect_filing_currency(cn_ar) == "CNY"

    hk_cny_ar = (
        "綜合收益表\n附註 人民幣百萬元 人民幣百萬元\n"
        "綜合財務狀況表\n附註 人民幣百萬元 人民幣百萬元\n"
        "綜合現金流量表\n附註 人民幣百萬元 人民幣百萬元\n"
        "註：本公司股份於香港聯交所以港元買賣，並曾發行美元債券。\n"
    )
    assert detect_filing_currency(hk_cny_ar) == "CNY"

    hk_hkd_ar = (
        "綜合收益表\n單位：港幣百萬元\n"
        "綜合財務狀況表\n港幣百萬元 港幣百萬元\n"
        "Consolidated Statement (HK$ million)\n"
    )
    assert detect_filing_currency(hk_hkd_ar) == "HKD"

    us_ar = "Consolidated Statements of Income\n(US$ million)\n(US$ million)\n"
    assert detect_filing_currency(us_ar) == "USD"

    assert detect_filing_currency("无币种声明的纯文本段落") is None


# ---------------------------------------------------------------------------
# 3. CN full three-statement extraction tests
# ---------------------------------------------------------------------------


def test_cn_full_three_statements_and_dividends_note() -> None:
    cn_text = (
        "合并资产负债表\n"
        "单位：元 币种：人民币\n"
        "货币资金    51,690,610,946.50    59,295,822,956.89\n"
        "应收账款    2,609,048.49         18,974,192.75\n"
        "存货        61,427,421,796.18    54,343,285,157.47\n"
        "合同负债    8,006,739,780.94     9,592,453,014.66\n"
        "固定资产    22,488,122,304.35    21,871,446,747.14\n"
        "在建工程    2,471,886,030.58     2,149,619,937.05\n"
        "商誉        150,000,000.00       150,000,000.00\n"
        "资产总计    303,834,844,021.44   298,944,579,918.70\n"
        "流动负债合计 49,610,476,817.81   56,515,990,618.96\n"
        "负债合计    49,875,590,112.37    56,933,264,798.10\n"
        "归属于母公司所有者权益合计 244,637,811,032.18 233,105,984,399.47\n"
        "所有者权益（或股东权益）合计 253,959,253,909.07 242,011,315,120.60\n"
        "母公司资产负债表\n"
        "商誉        999,999,999.00\n"
        "合并利润表\n"
        "单位：元 币种：人民币\n"
        "一、营业总收入  172,054,171,890.91  174,144,069,958.25\n"
        "其中：营业收入 44 168,838,102,514.79 170,899,152,276.34\n"
        "二、营业总成本  57,370,818,034.33   54,523,971,452.57\n"
        "其中：营业成本 44 14,892,277,570.91 13,789,482,367.98\n"
        "税金及附加 46 27,354,227,684.88 26,926,161,474.99\n"
        "销售费用 47 7,253,499,600.68 5,639,300,059.49\n"
        "管理费用 48 8,320,061,659.66 9,315,650,060.38\n"
        "研发费用 49 190,112,246.58 218,375,472.87\n"
        "财务费用 50 -815,240,284.72 -1,470,219,863.34\n"
        "三、营业利润（亏损以“－”号填列） 114,808,950,164.24 119,688,000,000.00\n"
        "四、利润总额（亏损总额以“－”号填列） 114,755,260,000.00 119,638,000,000.00\n"
        "减：所得税费用 58 29,444,936,771.41 30,303,850,168.50\n"
        "五、净利润（净亏损以“－”号填列） 85,310,324,833.67 89,334,720,000.00\n"
        "1.归属于母公司股东的净利润（净亏损以“-”号填列） 82,320,067,101.68 86,228,146,421.62\n"
        "2.少数股东损益（净亏损以“-”号填列） 2,990,257,731.99 3,106,573,578.38\n"
        "合并现金流量表\n"
        "单位：元 币种：人民币\n"
        "销售商品、提供劳务收到的现金 183,990,403,487.80 182,645,203,339.89\n"
        "经营活动产生的现金流量净额 61,522,204,989.35 92,463,692,168.43\n"
        "购建固定资产、无形资产和其他长期资产支付的现金 3,127,590,000.00 4,000,000,000.00\n"
        "投资活动产生的现金流量净额 -31,641,900,000.00 -10,000,000,000.00\n"
        "分配股利、利润或偿付利息支付的现金 67,241,733,345.45 70,951,027,702.94\n"
        "回购股份支付的现金 3,000,000,000.00 0.00\n"
        "筹资活动产生的现金流量净额 -73,427,080,000.00 -71,000,000,000.00\n"
    )

    expected = {
        "total_revenue": 172054.1719,
        "operating_revenue": 168838.1025,
        "operating_cost": 14892.2776,
        "sell_expense": 7253.4996,
        "admin_expense": 8320.0617,
        "rd_expense": 190.1122,
        "finance_expense": -815.2403,
        "tax_surcharge": 27354.2277,
        "operating_profit": 114808.9502,
        "total_profit": 114755.26,
        "income_tax": 29444.9368,
        "net_profit": 85310.3248,
        "parent_net_profit": 82320.0671,
        "minority_interest_income": 2990.2577,
        "cash_and_equivalents": 51690.6109,
        "accounts_receivable": 2.609,
        "inventory": 61427.4218,
        "contract_liab": 8006.7398,
        "fixed_assets": 22488.1223,
        "construction_in_progress": 2471.886,
        "goodwill": 150.0,
        "total_assets": 303834.844,
        "total_liabilities": 49875.5901,
        "parent_equity": 244637.811,
        "total_equity": 253959.2539,
        "operating_cash_flow": 61522.205,
        "investing_cash_flow": -31641.9,
        "financing_cash_flow": -73427.08,
        "capital_expenditure": 3127.59,
        "cash_from_sales": 183990.4035,
        "dividends_paid": 67241.7333,
        "buyback_paid": 3000.0,
    }
    for fname, exp_val in expected.items():
        hit, err = extract_cn_field_from_text(cn_text, fname, "sh600519/2025_annual.txt")
        assert err is None and hit is not None, f"{fname} failed: {err}"
        assert hit.value_mn == pytest.approx(exp_val, rel=1e-4), f"{fname}: got {hit.value_mn} != {exp_val}"
        assert hit.source["tier"] == "L1"
        assert hit.source["line"] >= 1
        assert len(hit.source["quote"]) >= 6

    div_hit, _ = extract_cn_field_from_text(cn_text, "dividends_paid", "sh600519/2025_annual.txt")
    assert div_hit is not None
    assert div_hit.note == "A股合并现金流量表口径含偿付利息"

    # Without explicit 「回购股份支付的现金」, buyback_paid must return None
    no_buyback_text = cn_text.replace("回购股份支付的现金 3,000,000,000.00 0.00\n", "")
    bb_hit, bb_err = extract_cn_field_from_text(no_buyback_text, "buyback_paid", "sh600519/2025_annual.txt")
    assert bb_hit is None and bb_err is not None


# ---------------------------------------------------------------------------
# 4. HK Traditional Chinese full three-statement + CNY currency + cache tests
# ---------------------------------------------------------------------------


def test_hk_full_three_statements_cny_currency_and_l1_cache(tmp_path: Path) -> None:
    hk_text = (
        "簡明綜合財務狀況表\n"
        "二零二一年 二零二二年 二零二三年 二零二四年 二零二五年\n"
        "人民幣百萬元 人民幣百萬元 人民幣百萬元 人民幣百萬元 人民幣百萬元\n"
        "資產總額 100,000 120,000 140,000 160,000 200,000\n"
        "\n"
        "綜合收益表\n"
        "截至二零二五年十二月三十一日止年度\n"
        "附註 人民幣百萬元 人民幣百萬元\n"
        "收入 1(a) 80,219 70,826\n"
        "銷售成本 (30,485) (26,794)\n"
        "毛利 49,734 44,032\n"
        "銷售及分銷開支 (28,456) (25,647)\n"
        "行政開支 (5,186) (4,198)\n"
        "財務成本 11 (850) (700)\n"
        "經營溢利 19,091 16,595\n"
        "除稅前溢利 4 21,446 21,884\n"
        "所得稅開支 12(a) (5,784) (4,895)\n"
        "年內溢利 15,662 16,989\n"
        "溢利分配為：\n"
        "本公司股東 13,588 15,596\n"
        "非控股權益 2,074 1,393\n"
        "\n"
        "綜合財務狀況表\n"
        "於二零二五年十二月三十一日\n"
        "附註 人民幣百萬元 人民幣百萬元\n"
        "非流動資產\n"
        "物業、廠房及設備 10 5,366 4,687\n"
        "商譽 14 2,150 2,150\n"
        "流動資產\n"
        "存貨 17 12,152 10,760\n"
        "應收貿易賬款 18 4,616 4,463\n"
        "現金及現金等價物 19 12,181 11,390\n"
        "資產總值 124,295 112,615\n"
        "流動負債\n"
        "借貸 20 11,532 8,583\n"
        "應付貿易賬款 21 4,158 4,332\n"
        "遞延收入 6(c)(i) 3,200 2,900\n"
        "合約負債 22 1,450 1,200\n"
        "非流動負債\n"
        "借貸 20 11,770 12,233\n"
        "負債總值 51,890 45,876\n"
        "本公司股東應佔權益總值 65,782 61,729\n"
        "權益總額 72,405 66,739\n"
        "\n"
        "綜合現金流量表\n"
        "附註 人民幣百萬元 人民幣百萬元\n"
        "經營活動產生現金淨額 20,996 16,741\n"
        "投資活動\n"
        "購買物業、廠房及設備所付款項 (1,208) (1,412)\n"
        "購買無形資產所付款項 (145) (133)\n"
        "投資活動所用的現金淨額 (7,046) (14,864)\n"
        "融資活動\n"
        "購回股份所付款項 26(g) (1,952) (844)\n"
        "已付本公司股東之股息 27 (6,585) (6,072)\n"
        "融資活動所用現金淨額 (13,116) (5,761)\n"
        "於二零二五年十二月三十一日，已發行股份總數為 2,796,653,300股。\n"
    )

    ir = IrMaterialsStore(tmp_path / "ir")
    cdir = ir.company_dir("hk02020")
    cdir.mkdir(parents=True, exist_ok=True)
    f2025 = cdir / "02020_anta_2025_an.txt"
    f2024 = cdir / "02020_anta_2024_an.txt"
    f2025.write_text(hk_text, encoding="utf-8")
    f2024.write_text(hk_text, encoding="utf-8")

    cache_dir = tmp_path / "cache"
    patch = build_fallback_patch(
        "hk02020",
        ["FY2025", "FY2024"],
        ir,
        "CNY",
        cache_dir=cache_dir,
        max_workers=2,
    )

    assert patch["_detected_currency"] == "CNY"
    fields = patch["fields"]

    expected_hk = {
        "operating_revenue": 80219.0,
        "total_revenue": 80219.0,
        "operating_cost": 30485.0,
        "gross_profit": 49734.0,
        "sell_expense": 28456.0,
        "admin_expense": 5186.0,
        "finance_expense": -850.0,
        "operating_profit": 19091.0,
        "total_profit": 21446.0,
        "income_tax": 5784.0,
        "net_profit": 15662.0,
        "parent_net_profit": 13588.0,
        "minority_interest_income": 2074.0,
        "cash_and_equivalents": 12181.0,
        "accounts_receivable": 4616.0,
        "inventory": 12152.0,
        "deferred_revenue": 3200.0,
        "contract_liab": 1450.0,
        "accounts_payable": 4158.0,
        "fixed_assets": 5366.0,
        "goodwill": 2150.0,
        "total_assets": 124295.0,
        "total_liabilities": 51890.0,
        "parent_equity": 65782.0,
        "total_equity": 72405.0,
        "interest_bearing_debt": 23302.0,
        "total_shares": 2796653300.0,
        "operating_cash_flow": 20996.0,
        "investing_cash_flow": -7046.0,
        "financing_cash_flow": -13116.0,
        "capital_expenditure": 1353.0,
        "dividends_paid": 6585.0,
        "buyback_paid": 1952.0,
    }
    for fname, exp_val in expected_hk.items():
        assert fname in fields, f"Missing HK field {fname}"
        cell = fields[fname]["values"]["FY2025"]
        assert cell["value"] == pytest.approx(exp_val, rel=1e-4), f"{fname}: {cell['value']} != {exp_val}"
        assert cell["source"]["tier"] == "L1"
        assert cell["source"]["line"] >= 1
        assert len(cell["source"]["quote"]) >= 6

    # Verify cache was populated and second call hits cache
    cache = L1ParseCache(cache_dir)
    cached_2025 = cache.load(f2025, f"{PARSER_VERSION}:hk")
    assert cached_2025 is not None
    assert cached_2025["detected_currency"] == "CNY"
    assert cached_2025["hits"]["operating_revenue"]["value_mn"] == 80219.0

    # Second run returns identical result from cache
    patch2 = build_fallback_patch("hk02020", ["FY2025", "FY2024"], ir, "CNY", cache_dir=cache_dir)
    assert patch2["_detected_currency"] == "CNY"
    assert patch2["fields"]["operating_revenue"]["values"]["FY2025"]["value"] == 80219.0


# ---------------------------------------------------------------------------
# 5. ensure_filings tests (cache skip, concurrent fetch, PDF batch convert, SEC cap)
# ---------------------------------------------------------------------------


class _MockFilingsProvider:
    def __init__(
        self,
        ir_store: IrMaterialsStore,
        *,
        fail_years: set[int] | None = None,
        delay: float = 0.0,
        pdf_only_years: set[int] | None = None,
    ) -> None:
        self.name = "mock_filings"
        self.ir_store = ir_store
        self.fail_years = fail_years or set()
        self.delay = delay
        self.pdf_only_years = pdf_only_years or set()
        self.calls: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._active = 0
        self.peak_concurrency = 0

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        with self._lock:
            self._active += 1
            if self._active > self.peak_concurrency:
                self.peak_concurrency = self._active
            self.calls.append({"domain": domain, "symbol": symbol, **params})
        try:
            if self.delay > 0:
                time.sleep(self.delay)
            yr = int(params.get("year", 2025))
            kind = str(params.get("kind", "report"))
            if yr in self.fail_years and kind == "report":
                raise RuntimeError(f"filing {yr} not found")

            cdir = self.ir_store.company_dir(symbol)
            cdir.mkdir(parents=True, exist_ok=True)
            suffix = "an" if kind == "report" else ("hb" if kind == "semiannual" else "q3")
            stem = f"{symbol}_{yr}_{suffix}"

            if yr in self.pdf_only_years and kind == "report":
                pdf_path = cdir / f"{stem}.pdf"
                pdf_path.write_bytes(b"%PDF-1.4 fake")
                return Envelope(
                    domain="filings",
                    symbol=symbol,
                    provider=self.name,
                    data={"kind": "pdf", "pdf_path": str(pdf_path), "year": yr},
                )

            txt_path = cdir / f"{stem}.txt"
            txt_path.write_text(f"filing {symbol} {yr} {kind}\n", encoding="utf-8")
            return Envelope(
                domain="filings",
                symbol=symbol,
                provider=self.name,
                data={"kind": "txt", "path": str(txt_path), "txt_path": str(txt_path), "year": yr},
            )
        finally:
            with self._lock:
                self._active -= 1


def test_ensure_filings_skips_cached_fetches_missing_and_batch_converts_pdf(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ir = IrMaterialsStore(tmp_path / "ir")
    cdir = ir.company_dir("sh600519")
    cdir.mkdir(parents=True, exist_ok=True)
    # Pre-seed FY2025 annual and FY2026Q3 quarterly TXT in local cache
    (cdir / "600519_moutai_2025_an.txt").write_text("cached 2025 annual\n", encoding="utf-8")
    (cdir / "600519_moutai_2026_q3.txt").write_text("cached 2026 q3\n", encoding="utf-8")

    # Track batch_pdf_to_txt calls without needing real PyMuPDF binary PDFs
    batch_called_with: list[list[Path]] = []

    def _fake_batch_pdf_to_txt(paths: Any, **_kw: Any) -> dict[Path, Path]:
        plist = [Path(p) for p in paths]
        batch_called_with.append(plist)
        out: dict[Path, Path] = {}
        for p in plist:
            dst = p.with_suffix(".txt")
            dst.write_text("converted text\n", encoding="utf-8")
            out[p] = dst
        return out

    monkeypatch.setattr(ir, "batch_pdf_to_txt", _fake_batch_pdf_to_txt)

    prov = _MockFilingsProvider(ir, fail_years={2023}, pdf_only_years={2024})
    eng = FallbackEngine(
        providers={"mock_filings": prov},
        domain_chains={"filings": ["mock_filings"]},
        cache=None,
        validator=None,
    )

    res = ensure_filings(
        "sh600519",
        target="teardown",  # defaults to 3 annuals (2025, 2024, 2023) + latest periodic (FY2026Q3)
        engine=eng,
        ir_store=ir,
        max_workers=4,
        as_of="2026-12-05",
    )

    assert res["requested"] == ["FY2025", "FY2024", "FY2023", "FY2026Q3"]
    assert set(res["cached"]) == {"FY2025", "FY2026Q3"}
    assert res["downloaded"] == ["FY2024"]
    assert len(res["failed"]) == 1 and res["failed"][0].startswith("FY2023:")

    # Cached filings must NOT trigger provider calls
    called_years = {(c.get("kind"), c.get("year")) for c in prov.calls}
    assert ("report", 2025) not in called_years
    assert ("quarterly", 2026) not in called_years
    assert ("report", 2024) in called_years
    assert ("report", 2023) in called_years

    # PDF-only download must have been batch-converted via ir.batch_pdf_to_txt
    assert len(batch_called_with) == 1
    assert len(batch_called_with[0]) == 1
    assert batch_called_with[0][0].name == "sh600519_2024_an.pdf"


def test_ensure_filings_sec_concurrency_cap_and_years_override(tmp_path: Path) -> None:
    ir = IrMaterialsStore(tmp_path / "ir_us")
    prov = _MockFilingsProvider(ir, delay=0.05)
    eng = FallbackEngine(
        providers={"mock_filings": prov},
        domain_chains={"filings": ["mock_filings"]},
        cache=None,
        validator=None,
    )

    # Request 6 annuals + 1 quarterly with max_workers=8 on a US ticker;
    # SEC etiquette cap must keep peak concurrency <= 2.
    res = ensure_filings(
        "usAAPL",
        years=6,
        target="teardown",
        engine=eng,
        ir_store=ir,
        max_workers=8,
        as_of="2026-12-05",
    )
    assert len(res["requested"]) == 7
    assert len(res["downloaded"]) == 7
    assert res["failed"] == []
    assert prov.peak_concurrency <= 2


# ---------------------------------------------------------------------------
# 港股资产负债表「小节合计没有科目名」的结构化提取（V2.1 补）
# ---------------------------------------------------------------------------

# 腾讯式排版：非流動資產 / 流動資產 / 流動負債 各自以「纯数字行」收尾，没有「合計」科目名。
_HK_BARE_TOTAL_TEXT = """單位：人民幣百萬元
綜合財務狀況表
於十二月三十一日
非流動資產
 物業、設備及器材 100
 無形資產 200
1,300
流動資產
 存貨 530
 應收賬款 49,930
595,460
資產總額 596,760
權益
本公司權益持有人應佔權益
 股本 1
1,100
非控制性權益 86,913
權益總額 1,187,913
非流動負債
 借款 208,369
 應付票據 126,204
334,573
流動負債
 應付賬款 121,127
412,751
負債總額 747,324
"""


def _hk_doc(text: str):
    from builders.filings_fallback import _compact

    return _compact(text.splitlines())


def test_hk_section_totals_take_bare_number_line_when_label_is_absent() -> None:
    from builders.filings_fallback import _extract_hk_section_total_from_doc

    doc = _hk_doc(_HK_BARE_TOTAL_TEXT)
    expected = {
        "current_assets": 595_460.0,
        "current_liabilities": 412_751.0,
        "non_current_assets": 1_300.0,
        "non_current_liabilities": 334_573.0,
    }
    for field, want in expected.items():
        hit, err = _extract_hk_section_total_from_doc(doc, field, "hk00700/2025_an.txt")
        assert err is None and hit is not None, (field, err)
        assert hit.value_mn == pytest.approx(want), field
        assert hit.source["tier"] == "L1"
        assert hit.source["line"] >= 1


def test_hk_current_assets_never_matches_the_non_current_line() -> None:
    """「非流動資產合計」含「流動資產」，标签规则必须带否定后顾，否则流动资产=非流动资产。"""
    text = (
        "單位：人民幣百萬元\n綜合財務狀況表\n"
        "非流動資產合計 64,639\n"
        "流動資產合計 59,656\n"
        "資產總額 124,295\n"
    )
    hit, err = extract_hk_field_from_text(text, "current_assets", "hk02020/2025_an.txt")
    assert err is None and hit is not None
    assert hit.value_mn == pytest.approx(59_656.0)
    hit2, err2 = extract_hk_field_from_text(text, "current_liabilities", "hk02020/2025_an.txt")
    # 该文本没有流動負債，必须是 miss 而不是 0 或错行
    assert hit2 is None and err2


def test_parent_equity_derived_from_total_equity_minus_nci() -> None:
    from builders.bundle_builder import _derive_identity_fields

    def cell(value: float) -> dict[str, Any]:
        return {"value": value, "period_end": "2025-12-31", "source": {"tier": "L1", "provider": "l1"}}

    fields: dict[str, dict[str, Any]] = {
        "total_equity": {"unit": "CNY_mn", "cumulative": False, "values": {"FY2025": cell(1_241_065.0)}},
        "minority_interest_equity": {
            "unit": "CNY_mn",
            "cumulative": False,
            "values": {"FY2025": cell(86_913.0)},
        },
    }
    notes = _derive_identity_fields(fields)
    assert fields["parent_equity"]["values"]["FY2025"]["value"] == pytest.approx(1_154_152.0)
    assert fields["parent_equity"]["values"]["FY2025"]["source"]["derived"].startswith("total_equity")
    assert any("parent_equity" in n for n in notes)


def test_hk_basic_eps_not_scaled_by_1e6_and_uses_ps_unit(tmp_path: Path) -> None:
    """港股 L1 抽取 basic_eps 不得按金额除以 1e6，unit 须标为 {ccy}_ps 而非 {ccy}_mn。"""
    hk_eps_text = (
        "綜合收益表\n"
        "截至二零二五年十二月三十一日止年度\n"
        "附註 人民幣百萬元 人民幣百萬元\n"
        "收入 1 80,219 70,826\n"
        "本公司股東應佔盈利 13,588 15,596\n"
        "每股基本盈利 13 4.86 5.58\n"
    )
    ir = IrMaterialsStore(tmp_path / "ir")
    cdir = ir.company_dir("hk00700")
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "00700_tencent_2025_an.txt").write_text(hk_eps_text, encoding="utf-8")

    patch = build_fallback_patch(
        "hk00700",
        ["FY2025"],
        ir,
        "CNY",
        cache_dir=tmp_path / "cache",
    )
    eps_entry = patch["fields"].get("basic_eps")
    assert eps_entry is not None
    assert eps_entry["unit"] == "CNY_ps"
    assert eps_entry["values"]["FY2025"]["value"] == pytest.approx(4.86, abs=1e-4)


def test_parser_version_bumped_for_new_extraction_rules() -> None:
    """新增/修改抽取规则必须提升版本号，否则 l1_cache 会返回旧解析结果。"""
    assert tuple(int(x) for x in PARSER_VERSION.split(".")) >= (2, 8)


def test_h2_period_maps_to_fy_without_keyerror(tmp_path: Path) -> None:
    from builders.filing_fetcher import _pick_pdf_without_txt
    from builders.filings_fallback import _pick_filing_for_period

    txt = tmp_path / "00700_2025_an.txt"
    txt.write_text("綜合收益表", encoding="utf-8")
    pdf_dir = tmp_path / "pending"
    pdf_dir.mkdir()
    pdf = pdf_dir / "00700_2025_an.pdf"
    pdf.write_bytes(b"%PDF-1.4")

    assert _pick_filing_for_period([txt], "FY2025H2") == txt
    assert _pick_pdf_without_txt([pdf], "FY2025H2") == pdf


# ---------------------------------------------------------------------------
# 6. HK interim/quarterly condensed statements & 4-column cumulative extraction
# ---------------------------------------------------------------------------


def test_hk_quarterly_four_column_condensed_statements_extract_cumulative(tmp_path: Path) -> None:
    """HK Q3/H1 filings use 簡明綜合收益表 with [3M, 3M, 9M, 9M] columns and must extract 9M cumulative."""
    hk_q3_text = (
        "財務表現摘要\n"
        "截至下列日期止三個月\n"
        "二零二六年九月三十日 二零二五年九月三十日\n"
        "（人民幣百萬元，另有指明者除外）\n"
        "收入 207,336 192,869\n"
        "毛利 115,911 108,798\n"
        "經營盈利 59,147 63,554\n"
        "期內盈利 65,139 64,943\n"
        "本公司權益持有人應佔盈利 63,612 63,133\n"
        "\n"
        "簡明綜合收益表\n"
        "截至二零二六年九月三十日止三個月及九個月\n"
        "未經審核 未經審核\n"
        "截至九月三十日止三個月 截至九月三十日止九個月\n"
        "二零二六年 二零二五年 二零二六年 二零二五年\n"
        "附註 人民幣百萬元 人民幣百萬元 人民幣百萬元 人民幣百萬元\n"
        "收入\n"
        "增值服務 98,326 95,860 292,850 279,361\n"
        "營銷服務 43,049 36,242 124,785 103,857\n"
        "2 207,336 192,869 608,579 557,395\n"
        "收入成本 3 (91,425) (84,071) (262,970) (243,091)\n"
        "毛利 115,911 108,798 345,609 314,304\n"
        "銷售及市場推廣開支 3 (12,144) (11,468) (35,356) (28,744)\n"
        "一般及行政開支 3 (44,077) (34,259) (116,685) (99,844)\n"
        "經營盈利 59,147 63,554 193,798 181,224\n"
        "財務成本 (3,487) (3,756) (9,445) (11,557)\n"
        "除稅前盈利 74,191 74,728 217,850 205,565\n"
        "所得稅開支 5 (9,052) (9,785) (35,342) (34,853)\n"
        "期內盈利 65,139 64,943 182,508 170,712\n"
        "下列人士應佔：\n"
        "本公司權益持有人 63,612 63,133 177,727 166,582\n"
        "非控制性權益 1,527 1,810 4,781 4,130\n"
        "本公司權益持有人應佔每股盈利\n"
        "（每股人民幣元）\n"
        "－基本 6(a) 7.059 6.952 19.697 18.316\n"
        "－攤薄 6(b) 6.947 6.779 19.354 17.882\n"
        "\n"
        "簡明綜合全面收益表\n"
        "期內盈利 65,139 64,943 182,508 170,712\n"
        "期內全面收益總額 82,962 77,030 118,824 283,798\n"
        "下列人士應佔：\n"
        "本公司權益持有人 79,549 76,499 115,589 275,113\n"
        "非控制性權益 3,413 531 3,235 8,685\n"
        "\n"
        "簡明綜合財務狀況表\n"
        "於二零二六年九月三十日\n"
        "人民幣百萬元 人民幣百萬元\n"
        "資產總額 2,346,717 2,038,986\n"
        "本公司權益持有人應佔權益 1,211,581 1,154,152\n"
        "非控制性權益 86,363 86,913\n"
        "權益總額 1,297,944 1,241,065\n"
        "\n"
        "簡明綜合現金流量表\n"
        "截至二零二六年九月三十日止九個月\n"
        "人民幣百萬元 人民幣百萬元\n"
        "經營活動所得現金流量淨額 156,713 236,577\n"
        "\n"
        "中期財務資料附註\n"
        "於本集團綜合收益表確認的該交易的相關交易成本並不重大。\n"
    )
    ir = IrMaterialsStore(tmp_path / "ir")
    cdir = ir.company_dir("hk00700")
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "00700_tencent_2026_q3.txt").write_text(hk_q3_text, encoding="utf-8")

    patch = build_fallback_patch("hk00700", ["FY2026Q3"], ir, "CNY", cache_dir=tmp_path / "cache")
    fields = patch["fields"]

    expected = {
        "total_revenue": 608_579.0,
        "operating_revenue": 608_579.0,
        "operating_cost": 262_970.0,
        "gross_profit": 345_609.0,
        "sell_expense": 35_356.0,
        "admin_expense": 116_685.0,
        "operating_profit": 193_798.0,
        "total_profit": 217_850.0,
        "income_tax": 35_342.0,
        "net_profit": 182_508.0,
        "parent_net_profit": 177_727.0,
        "minority_interest_income": 4_781.0,
        "basic_eps": 19.697,
        "diluted_eps": 19.354,
        "minority_interest_equity": 86_363.0,
        "operating_cash_flow": 156_713.0,
    }
    for fname, want in expected.items():
        assert fname in fields, f"Missing {fname}"
        got = fields[fname]["values"]["FY2026Q3"]["value"]
        assert got == pytest.approx(want, rel=1e-4), f"{fname}: got {got} != {want}"


def test_hk_q1_income_statement_never_leaks_into_comprehensive_income(tmp_path: Path) -> None:
    """Income-statement fields in 簡明綜合收益表 must not spill into 簡明綜合全面收益表."""
    hk_q1_text = (
        "簡明綜合收益表\n"
        "截至二零二六年三月三十一日止三個月\n"
        "截至三月三十一日止三個月\n"
        "二零二六年 二零二五年\n"
        "人民幣百萬元 人民幣百萬元\n"
        "收入\n"
        "增值服務 96,110 92,133\n"
        "2 196,458 180,022\n"
        "收入成本 3 (85,193) (79,529)\n"
        "期內盈利 59,392 49,725\n"
        "下列人士應佔：\n"
        "本公司權益持有人 58,093 47,821\n"
        "非控制性權益 1,299 1,904\n"
        "簡明綜合全面收益表\n"
        "期內盈利 59,392 49,725\n"
        "期內全面收益總額 (24,000) 79,824\n"
        "下列人士應佔：\n"
        "本公司權益持有人 (22,676) 75,858\n"
        "非控制性權益 (1,324) 3,966\n"
    )
    for fname, want in {
        "total_revenue": 196_458.0,
        "net_profit": 59_392.0,
        "parent_net_profit": 58_093.0,
        "minority_interest_income": 1_299.0,
    }.items():
        hit, err = extract_hk_field_from_text(hk_q1_text, fname, "hk00700/q1.txt")
        assert err is None and hit is not None, f"{fname}: {err}"
        assert hit.value_mn == pytest.approx(want), f"{fname}: {hit.value_mn} != {want}"


def test_hk_annual_prefers_full_audited_statement_over_mda_condensed() -> None:
    """When both MD&A 簡明綜合財務狀況表 and audited 綜合財務狀況表 exist, prefer audited."""
    hk_an_text = (
        "管理層討論及分析\n"
        "簡明綜合財務狀況表\n"
        "人民幣百萬元 人民幣百萬元\n"
        "資產總額 999,999 888,888\n"
        "\n"
        "綜合財務狀況表\n"
        "於二零二五年十二月三十一日\n"
        "人民幣百萬元 人民幣百萬元\n"
        "資產總額 2,038,986 1,812,358\n"
    )
    hit, err = extract_hk_field_from_text(hk_an_text, "total_assets", "hk00700/2025_an.txt")
    assert err is None and hit is not None
    assert hit.value_mn == pytest.approx(2_038_986.0)


def test_hk_cell_per_line_revenue_subtotal_ignores_last_segment_row() -> None:
    """In cell-per-line HK Q3 filings, bare revenue total before 收入成本 must ignore the preceding segment row."""
    hk_cell_q3 = (
        "簡明綜合收益表\n"
        "截至二零二五年九月三十日止三個月及九個月\n"
        "截至九月三十日止三個月 截至九月三十日止九個月\n"
        "二零二五年 二零二四年 二零二五年 二零二四年\n"
        "附註 人民幣百萬元 人民幣百萬元 人民幣百萬元 人民幣百萬元\n"
        "收入\n"
        "其他\n"
        "2,593\n"
        "1,416\n"
        "5,560\n"
        "5,464\n"
        "2\n"
        "192,869\n"
        "167,193\n"
        "557,395\n"
        "487,811\n"
        "收入成本\n"
        "3\n"
        "(84,071)\n"
        "(78,365)\n"
        "(243,091)\n"
        "(229,218)\n"
    )
    hit, err = extract_hk_field_from_text(hk_cell_q3, "total_revenue", "hk00700/2025_q3.txt")
    assert err is None and hit is not None
    assert hit.value_mn == pytest.approx(557_395.0)


def test_hk_l1_term_deposits_prepayment_interest_accrual_capex_and_non_ifrs() -> None:
    hk_q3_supp = "\n".join([
        "簡明綜合收益表",
        "截至二零二六年九月三十日止三個月（未經審核）",
        "人民幣百萬元 人民幣百萬元",
        "非國際財務報告準則本公司",
        " 權益持有人應佔盈利 66,519 59,813",
        "",
        "截至二零二六年九月三十日止九個月（未經審核）",
        "人民幣百萬元 人民幣百萬元",
        "非國際財務報告準則本公司",
        " 權益持有人應佔盈利 202,839 194,932",
        "",
        "管理層討論及分析",
        "截至九月三十日止三個月 截至九月三十日止九個月",
        "二零二六年 二零二五年 二零二六年 二零二五年",
        "人民幣百萬元 人民幣百萬元 人民幣百萬元 人民幣百萬元",
        "利息及相關開支 3,672 3,212 10,018 10,133",
        "資本開支 (d) 81,433 52,784 166,153 59,566",
        "",
        "簡明綜合財務狀況表（人民幣百萬元）",
        "非流動資產",
        "預付款項、按金及其他資產 162,901 24,540",
        "定期存款 41,215 70,302",
        "流動資產",
        "預付款項、按金及其他資產 160,469 111,270",
        "定期存款 215,944 236,801",
        "現金及現金等價物 231,717 141,041",
        "資產總額 2,346,717 2,038,986",
        "",
        "附註：定期存款及其他 294,010 304,224",
    ])
    for fname, expected_mn in (
        ("term_deposits", 257_159.0),
        ("prepayment", 323_370.0),
        ("interest_expense", 10_018.0),
        ("capital_expenditure_accrual", 166_153.0),
        ("non_ifrs_net_profit", 202_839.0),
    ):
        hit, err = extract_hk_field_from_text(hk_q3_supp, fname, "hk00700/2026_q3.txt")
        assert err is None and hit is not None, f"{fname}: {err}"
        assert hit.value_mn == pytest.approx(expected_mn, abs=1.0), f"{fname}: got {hit.value_mn} != {expected_mn}"


def test_hk_l1_double_spaced_5col_fy_and_english_balance_sheet() -> None:
    # 1) Double-spaced >25 lines below header + 5-col FY table (`三個月` + `年度`) must pick col 4 (79,198), not Q4 (19,632)
    hk_an_double_spaced = "\n".join([
        "截至下列日期止三個月 截至下列日期止年度",
        *([""] * 28),
        "（人民幣百萬元，另有指明者除外）",
        "利息及相關開支 3,323 3,206 3,340 13,456 12,447",
        "資本開支 (d) 19,632 12,983 36,578 79,198 76,760",
    ])
    hit_cap, err_cap = extract_hk_field_from_text(hk_an_double_spaced, "capital_expenditure_accrual", "hk00700/2025_an.txt")
    assert err_cap is None and hit_cap is not None
    assert hit_cap.value_mn == pytest.approx(79_198.0, abs=1.0)
    hit_int, err_int = extract_hk_field_from_text(hk_an_double_spaced, "interest_expense", "hk00700/2025_an.txt")
    assert err_int is None and hit_int is not None
    assert hit_int.value_mn == pytest.approx(13_456.0, abs=1.0)

    # 2) English HK filing CONSOLIDATE BALANCE SHEET must isolate BS span and ignore later note mentions
    hk_en = "\n".join([
        "CONSOLIDATED BALANCE SHEET",
        "(RMB in millions)",
        "Non-current assets",
        "Prepayments 16,000 12,000",
        "Term deposits 41,215 70,302",
        "Current assets",
        "Prepayments 14,000 10,000",
        "Term deposits 215,944 236,801",
        "Consolidated Statement of Cash Flows",
        "Notes to the Consolidated Financial Statements",
        "Term deposits note schedule 999,999 888,888",
    ])
    hit_td, err_td = extract_hk_field_from_text(hk_en, "term_deposits", "hk00700/2026_en.txt")
    assert err_td is None and hit_td is not None
    assert hit_td.value_mn == pytest.approx(257_159.0, abs=1.0)
    hit_pp, err_pp = extract_hk_field_from_text(hk_en, "prepayment", "hk00700/2026_en.txt")
    assert err_pp is None and hit_pp is not None
    assert hit_pp.value_mn == pytest.approx(30_000.0, abs=1.0)


def test_hk_pwc_bilingual_two_year_statements_nil_dash_and_share_capital_table(tmp_path: Path) -> None:
    """PwC HKEX bilingual annual + interim statements: bilingual 2Y header, synonyms, nil dash, and Note 25/13."""
    from builders.filings_fallback import extract_hk_interest_bearing_debt_from_text

    pwc_an_text = "\n".join(
        [
            "CONSOLIDATED STATEMENT OF PROFIT OR LOSS",
            "AND OTHER COMPREHENSIVE INCOME",
            "綜合損益及其他全面收益表",
            "Year ended 31 December",
            "截至12月31日止年度",
            "2025",
            "2024",
            "2025年",
            "2024年",
            "Note",
            "RMB’000",
            "RMB’000",
            "附註",
            "人民幣千元",
            "人民幣千元",
            "Revenue",
            "收益",
            "6",
            "37,120,052",
            "13,037,749",
            "Cost of sales",
            "銷售成本",
            "7",
            "(10,355,136)",
            "(4,329,984)",
            "Gross profit 毛利 26,764,916 8,707,765",
            "經銷及銷售開支 7 (8,082,433) (3,650,464)",
            "一般及行政開支 7 (1,770,114) (947,093)",
            "經營溢利 16,890,474 4,154,272",
            "財務收入 10 158,966 212,335",
            "財務開支 10 (82,471) (48,983)",
            "財務收入－淨額 10 76,495 163,352",
            "除所得稅前溢利 17,036,622 4,365,812",
            "所得稅開支 11 (4,024,580) (1,057,467)",
            "年內溢利 13,012,042 3,308,345",
            "以下應佔溢利：",
            "－本公司擁有人 12,775,689 3,125,473",
            "－非控股權益 236,353 182,872",
            "年內全面收益總額 12,832,458 3,460,496",
            "以下應佔年內全面收益總額：",
            "－本公司擁有人 12,590,104 3,269,817",
            "－非控股權益 242,354 190,679",
            "本公司擁有人應佔溢利的每股盈利",
            "－基本（以每股人民幣元表示） 13 9.61 2.36",
            "－攤薄（以每股人民幣元表示） 13 9.58 2.35",
            "",
            "綜合資產負債表",
            "於12月31日",
            "2025年 2024年",
            "人民幣千元 人民幣千元",
            "非流動資產",
            "物業、廠房及設備 14 1,417,556 739,378",
            "無形資產 15 208,665 135,400",
            "總非流動資產 7,186,711 2,634,591",
            "流動資產",
            "貿易應收款項 20 921,240 477,723",
            "存貨 22 5,472,839 1,524,521",
            "現金及現金等價物 24 13,775,087 6,109,017",
            "總流動資產 24,914,643 12,236,081",
            "總資產 32,101,354 14,870,672",
            "權益",
            "本公司擁有人應佔權益 22,277,735 10,683,505",
            "非控股權益 374,632 201,134",
            "總權益 22,652,367 10,884,639",
            "負債",
            "非流動負債",
            "租賃負債 16 2,275,301 601,469",
            "總非流動負債 2,280,826 616,005",
            "流動負債",
            "貿易應付款項 29 1,858,216 1,010,109",
            "合約負債 32 393,119 188,577",
            "借款",
            "34(c)",
            "-",
            "15,058",
            "租賃負債 16 586,274 363,092",
            "總流動負債 7,168,161 3,370,028",
            "總負債 9,448,987 3,986,033",
            "",
            "綜合現金流量表",
            "截至12月31日止年度",
            "2025年 2024年",
            "人民幣千元 人民幣千元",
            "經營活動所得現金淨額 10,865,152 4,954,220",
            "購買物業、廠房及設備 (985,250) (372,668)",
            "購買無形資產 (186,287) (144,022)",
            "投資活動（所使用）╱產生現金淨額 (988,896) 8,957",
            "已付股息 34(c) (1,083,288) (378,015)",
            "向一名非控股股東派付股息 17(a)(iv) (44,974) –",
            "回購自身股份付款",
            "25",
            "–",
            "(78,031)",
            "融資活動所用現金淨額 (1,767,352) (958,503)",
            "",
            "綜合財務報表附註",
            "10 財務收入－淨額",
            "財務開支",
            "－租賃負債利息開支",
            "(81,887)",
            "(42,628)",
            "13 每股盈利",
            "截至12月31日止年度 2025年 2024年",
            "已發行普通股加權平均數減就股份獎勵計劃所持股份及本公司購回以註銷之股份之差（千股） 1,325,990 1,329,096",
            "25 股本及庫存股",
            "法定：",
            "普通股數目 普通股面值 千美元",
            "於2024年1月1日、2024年12月31日及2025年12月31日 5,000,000,000 500",
            "Movements in issued and fully paid ordinary shares are as follows:",
            "普通股數目 普通股面值 千美元 人民幣千元",
            "於2024年1月1日 1,348,243,150 136 885",
            "於2024年及2025年 12月31日 1,342,943,150 135 882",
        ]
    )

    pwc_ir_text = "\n".join(
        [
            "中期簡明綜合損益及其他全面收益表",
            "截至6月30日止六個月 2026年 2025年 人民幣千元 人民幣千元",
            "收益 17,172,921 13,882,456",
            "毛利 11,965,740 9,759,236",
            "基本（以每股人民幣元表示） 10 3.80 3.44",
            "攤薄（以每股人民幣元表示） 10 3.79 3.42",
            "15 股本",
            "已發行及繳足普通股：",
            "普通股數目 普通股面值 千美元",
            "於2026年6月30日 1,331,723,150 134 875",
        ]
    )

    ir = IrMaterialsStore(tmp_path / "ir")
    cdir = ir.company_dir("hk09992")
    cdir.mkdir(parents=True, exist_ok=True)
    (cdir / "09992_popmart_2025_an.txt").write_text(pwc_an_text, encoding="utf-8")
    (cdir / "09992_popmart_2026_ir.txt").write_text(pwc_ir_text, encoding="utf-8")

    patch = build_fallback_patch(
        "hk09992",
        ["FY2025", "FY2026H1"],
        ir,
        "CNY",
        cache_dir=tmp_path / "cache",
    )
    assert patch["_detected_currency"] == "CNY"
    fields = patch["fields"]

    expected_fy2025 = {
        "operating_revenue": 37_120.052,
        "total_revenue": 37_120.052,
        "operating_cost": 10_355.136,
        "gross_profit": 26_764.916,
        "sell_expense": 8_082.433,
        "admin_expense": 1_770.114,
        "operating_profit": 16_890.474,
        "finance_expense": -82.471,
        "total_profit": 17_036.622,
        "income_tax": 4_024.58,
        "net_profit": 13_012.042,
        "parent_net_profit": 12_775.689,
        "minority_interest_income": 236.353,
        "basic_eps": 9.61,
        "diluted_eps": 9.58,
        "non_current_assets": 7_186.711,
        "accounts_receivable": 921.24,
        "inventory": 5_472.839,
        "cash_and_equivalents": 13_775.087,
        "current_assets": 24_914.643,
        "total_assets": 32_101.354,
        "parent_equity": 22_277.735,
        "total_equity": 22_652.367,
        "non_current_liabilities": 2_280.826,
        "accounts_payable": 1_858.216,
        "contract_liab": 393.119,
        "current_liabilities": 7_168.161,
        "total_liabilities": 9_448.987,
        "interest_bearing_debt": 0.0,
        "operating_cash_flow": 10_865.152,
        "capital_expenditure": 1_171.537,
        "investing_cash_flow": -988.896,
        "dividends_paid": 1_083.288,
        "buyback_paid": 0.0,
        "financing_cash_flow": -1_767.352,
        "interest_expense": 81.887,
        "weighted_avg_shares": 1_325_990_000.0,
        "total_shares": 1_342_943_150.0,
    }
    for fname, want in expected_fy2025.items():
        assert fname in fields, f"Missing FY2025 field {fname}"
        cell = fields[fname]["values"].get("FY2025")
        assert cell is not None, f"Missing FY2025 cell for {fname}"
        assert cell["value"] == pytest.approx(want, rel=1e-4), f"{fname}: got {cell['value']} != {want}"

    assert fields["buyback_paid"]["values"]["FY2025"].get("asserted_zero") is True
    assert fields["interest_bearing_debt"]["values"]["FY2025"].get("asserted_zero") is True
    assert fields["weighted_avg_shares"]["unit"] == "shares"
    assert fields["total_shares"]["unit"] == "shares"

    # Interim FY2026H1 (no leading dash on 基本/攤薄 EPS, single-date closing share count, no BS -> debt None)
    assert fields["basic_eps"]["values"]["FY2026H1"]["value"] == pytest.approx(3.80, abs=1e-4)
    assert fields["diluted_eps"]["values"]["FY2026H1"]["value"] == pytest.approx(3.79, abs=1e-4)
    assert fields["total_shares"]["values"]["FY2026H1"]["value"] == pytest.approx(1_331_723_150.0, rel=1e-6)
    debt_no_bs, _debt_err = extract_hk_interest_bearing_debt_from_text(pwc_ir_text, "09992_popmart_2026_ir.txt")
    assert debt_no_bs is None


