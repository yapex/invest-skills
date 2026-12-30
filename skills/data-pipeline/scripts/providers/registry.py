"""Provider registry, domain fallback chains, and FallbackEngine factory."""

from __future__ import annotations

from typing import Any, Optional

from core.cache import DiskCache
from core.config import PipelineConfig, load_config
from core.engine import FallbackEngine
from providers.calc import CalcFromRaw
from providers.cninfo import CninfoProvider
from providers.fx_direct import FxDirectProvider
from providers.hithink import HithinkProvider
from providers.hkex import HkexProvider
from providers.ifind_mcp import IfindMcpProvider
from providers.quote_direct import SinaQuote, TencentQt
from providers.sec_edgar import SecEdgarProvider
from providers.sec_xbrl import SecXbrlProvider
from providers.sina_us_kline import SinaUsKline
from providers.tencent_kline import TencentKline
from providers.transcript import TranscriptProvider
from providers.westock import WestockProvider
from storage.invest_db import InvestDbStore
from storage.ir_materials import IrMaterialsStore

DOMAIN_CHAINS: dict[str, list[str]] = {
    "financials": ["westock", "sec_xbrl", "hithink"],
    "derived": ["calc_from_raw"],
    "quote": ["westock", "tencent_qt", "sina", "hithink", "ifind_mcp"],
    "kline": ["westock", "tencent_kline", "sina_us_kline", "hithink", "ifind_mcp"],
    "filings": ["cninfo", "hkex", "sec_edgar", "westock"],
    "events": ["cninfo", "hkex", "sec_edgar", "westock"],
    "research": ["westock"],
    "transcript": ["transcript"],
    "fx": ["fx_direct"],
    "profile": ["westock"],
}

# Financials are field-sparse at every single source, so the builder merges providers
# field-by-field in this priority order instead of taking the first non-empty response.
# Order encodes the L1-first rule (contract §4): SEC XBRL is the official US filing data,
# westock/hithink are L2 structured reprints.
FINANCIALS_CHAINS: dict[str, list[str]] = {
    "cn": ["westock", "hithink"],
    "hk": ["westock"],
    "us": ["sec_xbrl", "westock"],
}


def financials_chain(symbol: str) -> list[str]:
    """Provider priority list used to assemble a financials envelope for one market."""
    from core.symbols import market_code

    try:
        mkt = market_code(symbol)
    except ValueError:
        return list(DOMAIN_CHAINS["financials"])
    return list(FINANCIALS_CHAINS.get(mkt, DOMAIN_CHAINS["financials"]))


def build_providers(
    config: Optional[PipelineConfig] = None,
    *,
    ir_store: Optional[IrMaterialsStore] = None,
) -> dict[str, Any]:
    """Instantiate all non-engine providers bound to the given PipelineConfig."""
    cfg = config or load_config()
    store = ir_store or IrMaterialsStore(cfg.ir_root)
    return {
        "westock": WestockProvider(config=cfg),
        "sec_xbrl": SecXbrlProvider(config=cfg),
        "hithink": HithinkProvider(config=cfg),
        "tencent_qt": TencentQt(config=cfg),
        "sina": SinaQuote(config=cfg),
        "ifind_mcp": IfindMcpProvider(config=cfg),
        "tencent_kline": TencentKline(config=cfg),
        "sina_us_kline": SinaUsKline(config=cfg),
        "cninfo": CninfoProvider(config=cfg, store=store),
        "hkex": HkexProvider(config=cfg, store=store),
        "sec_edgar": SecEdgarProvider(config=cfg, store=store),
        "transcript": TranscriptProvider(config=cfg, store=store),
        "fx_direct": FxDirectProvider(config=cfg),
    }


def build_engine(
    config: Optional[PipelineConfig] = None,
    *,
    use_cache: bool = True,
    use_archive: bool = True,
    ir_store: Optional[IrMaterialsStore] = None,
    db_store: Optional[InvestDbStore] = None,
) -> FallbackEngine:
    """Build a fully wired FallbackEngine with DiskCache, InvestDbStore, and CalcFromRaw."""
    cfg = config or load_config()
    providers = build_providers(cfg, ir_store=ir_store)
    cache = DiskCache(cfg.cache_dir) if use_cache else None
    archive = (db_store or InvestDbStore(cfg.db_root)) if use_archive else None

    engine = FallbackEngine(
        providers=providers,
        domain_chains=DOMAIN_CHAINS,
        cache=cache,
        archive=archive,
    )
    engine.providers["calc_from_raw"] = CalcFromRaw(engine)
    return engine
