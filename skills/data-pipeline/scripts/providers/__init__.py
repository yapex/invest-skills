"""All 14 data-pipeline providers, domain fallback chains, and engine factories."""

from __future__ import annotations

from providers.calc import CalcFromRaw
from providers.cninfo import CninfoProvider
from providers.fx_direct import FxDirectProvider
from providers.hithink import HithinkProvider
from providers.hkex import HkexProvider
from providers.ifind_mcp import IfindMcpProvider
from providers.quote_direct import SinaQuote, TencentQt
from providers.registry import DOMAIN_CHAINS, build_engine, build_providers
from providers.sec_edgar import SecEdgarProvider
from providers.sec_xbrl import SecXbrlProvider
from providers.sina_us_kline import SinaUsKline
from providers.tencent_kline import TencentKline
from providers.transcript import TranscriptProvider
from providers.westock import WestockProvider

__all__ = [
    "DOMAIN_CHAINS",
    "build_engine",
    "build_providers",
    "CalcFromRaw",
    "CninfoProvider",
    "FxDirectProvider",
    "HithinkProvider",
    "HkexProvider",
    "IfindMcpProvider",
    "SecEdgarProvider",
    "SecXbrlProvider",
    "SinaQuote",
    "SinaUsKline",
    "TencentKline",
    "TencentQt",
    "TranscriptProvider",
    "WestockProvider",
]
