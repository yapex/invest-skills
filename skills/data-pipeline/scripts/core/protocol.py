"""Data pipeline protocol definitions: Envelope, CallerError, and Provider protocols."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Protocol, Sequence, runtime_checkable


class CallerError(Exception):
    """Non-retriable caller/parameter error that must fail fast without fallback."""


@dataclass
class Envelope:
    domain: str
    symbol: str
    provider: str
    data: Any
    as_of: Optional[str] = None
    ccy: Optional[str] = None
    degraded_from: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "symbol": self.symbol,
            "provider": self.provider,
            "data": self.data,
            "as_of": self.as_of,
            "ccy": self.ccy,
            "degraded_from": list(self.degraded_from),
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Envelope:
        if not isinstance(raw, dict):
            raise TypeError(f"Envelope.from_dict expects dict, got {type(raw).__name__}")
        return cls(
            domain=str(raw["domain"]),
            symbol=str(raw["symbol"]),
            provider=str(raw["provider"]),
            data=raw["data"],
            as_of=raw.get("as_of"),
            ccy=raw.get("ccy"),
            degraded_from=list(raw.get("degraded_from") or []),
            notes=list(raw.get("notes") or []),
        )


@runtime_checkable
class Provider(Protocol):
    name: str

    def fetch(self, domain: str, symbol: str, **params: Any) -> Envelope:
        ...


@runtime_checkable
class BatchProvider(Protocol):
    name: str

    def fetch_many(
        self,
        domain: str,
        symbols: Sequence[str],
        **params: Any,
    ) -> dict[str, Envelope]:
        ...


@runtime_checkable
class SidecarProvider(Protocol):
    name: str

    def fetch_with_sidecars(
        self,
        domain: str,
        symbol: str,
        **params: Any,
    ) -> tuple[Envelope, list[Envelope]]:
        ...
