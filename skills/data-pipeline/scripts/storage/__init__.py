"""Storage adapters for ir-materials and invest-db."""

from __future__ import annotations

from storage.invest_db import InvestDbStore
from storage.ir_materials import IrMaterialsStore

__all__ = [
    "InvestDbStore",
    "IrMaterialsStore",
]
