"""Contract-compliant bundle.json builders, field mapper, L1 fallback extractor, and manifest."""

from __future__ import annotations

from builders.bundle_builder import TARGET_SKILLS_MAP, build_bundle
from builders.companion import build_manifest
from builders.field_mapper import infer_fiscal_year_end, infer_period_key, map_financials_envelope
from builders.filings_fallback import (
    build_fallback_patch,
    extract_cn_field_from_text,
    extract_hk_capex_from_text,
)
from builders.market_series import build_close_series, build_pe_ttm_series
from builders.material_preparer import prepare_materials, prepare_materials_many

__all__ = [
    "TARGET_SKILLS_MAP",
    "build_bundle",
    "build_close_series",
    "build_fallback_patch",
    "build_manifest",
    "build_pe_ttm_series",
    "extract_cn_field_from_text",
    "extract_hk_capex_from_text",
    "infer_fiscal_year_end",
    "infer_period_key",
    "map_financials_envelope",
    "prepare_materials",
    "prepare_materials_many",
]
