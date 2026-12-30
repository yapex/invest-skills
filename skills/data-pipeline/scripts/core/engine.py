"""Fallback execution engine with transient retries, validation, sidecars, cache, and archive."""

from __future__ import annotations

import time
from typing import Any, Callable, Mapping, Optional, Sequence

import httpx

from core.cache import DiskCache
from core.protocol import BatchProvider, CallerError, Envelope, SidecarProvider
from core.trace_log import classify_error_reason, get_logger
from core.validator import check_envelope

RETRY_BACKOFF: tuple[float, ...] = (0.5, 1.5)
_TRANSIENT_HTTP_STATUS = frozenset({408, 429, 500, 502, 503, 504})


def _is_transient(exc: Exception) -> bool:
    """Return True if an exception represents a transient network/rate-limit/5xx error."""
    if isinstance(exc, CallerError):
        return False
    if isinstance(exc, (TimeoutError, ConnectionError, httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code if exc.response is not None else 0
        return status in _TRANSIENT_HTTP_STATUS
    if isinstance(exc, OSError) and not isinstance(exc, (FileNotFoundError, PermissionError, IsADirectoryError)):
        return True
    return False


def _merge_degraded(existing: Sequence[str], added: Sequence[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for item in list(added) + list(existing):
        if item not in seen:
            seen.add(item)
            merged.append(item)
    return merged


class FallbackEngine:
    """Orchestrate multi-provider fallback with retries, validation, caching, sidecars, and archiving."""

    def __init__(
        self,
        providers: Mapping[str, Any],
        domain_chains: Mapping[str, Sequence[str]],
        *,
        cache: Optional[DiskCache] = None,
        archive: Any = None,
        validator: Optional[Callable[[str, dict[str, Any]], tuple[bool, list[str]]]] = check_envelope,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.providers = dict(providers)
        self.domain_chains = {k: list(v) for k, v in domain_chains.items()}
        self.cache = cache
        self.archive = archive
        self.validator = validator
        self._sleep = sleep_fn

    def _archive_env(self, env: Envelope) -> None:
        if self.archive is None:
            return
        payload = env.to_dict()
        if hasattr(self.archive, "archive_envelope"):
            self.archive.archive_envelope(payload)
        elif callable(self.archive):
            self.archive(payload)

    def _validate(self, domain: str, env: Envelope) -> tuple[bool, list[str]]:
        if self.validator is None:
            return True, []
        return self.validator(domain, env.to_dict())

    @staticmethod
    def supports(provider: Any, domain: str, symbol: str, **params: Any) -> bool:
        """Ask a provider whether it can serve this (domain, symbol, params) combination.

        Providers without a `supports` hook (or whose hook signature does not accept
        params) are treated as capable, so behaviour for legacy adapters is unchanged.
        """
        fn = getattr(provider, "supports", None)
        if fn is None:
            return True
        try:
            return bool(fn(domain, symbol, **params))
        except TypeError:
            try:
                return bool(fn(domain, symbol))
            except TypeError:
                return True
            except Exception:
                return True
        except Exception:
            return True

    def _handle_sidecars(self, sidecars: Sequence[Envelope]) -> None:
        for sc in sidecars:
            ok, _ = self._validate(sc.domain, sc)
            if not ok:
                continue
            if self.cache is not None:
                sc_chain = self.domain_chains.get(sc.domain)
                if sc_chain:
                    self.cache.save(
                        sc.domain,
                        sc.symbol,
                        sc.to_dict(),
                        provider=",".join(sc_chain),
                    )
                else:
                    self.cache.save(sc.domain, sc.symbol, sc.to_dict())
            self._archive_env(sc)

    def _call_single_with_retry(
        self,
        provider: Any,
        domain: str,
        symbol: str,
        **params: Any,
    ) -> tuple[Envelope, list[Envelope]]:
        delays = (0.0,) + RETRY_BACKOFF
        last_exc: Optional[Exception] = None
        for attempt, delay in enumerate(delays):
            if attempt > 0:
                self._sleep(delay)
            try:
                if isinstance(provider, SidecarProvider):
                    env, sidecars = provider.fetch_with_sidecars(domain, symbol, **params)
                    return env, list(sidecars)
                env = provider.fetch(domain, symbol, **params)
                return env, []
            except CallerError:
                raise
            except Exception as exc:
                last_exc = exc
                if _is_transient(exc) and attempt < len(delays) - 1:
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    def _call_batch_with_retry(
        self,
        provider: BatchProvider,
        domain: str,
        symbols: Sequence[str],
        **params: Any,
    ) -> dict[str, Envelope]:
        delays = (0.0,) + RETRY_BACKOFF
        last_exc: Optional[Exception] = None
        for attempt, delay in enumerate(delays):
            if attempt > 0:
                self._sleep(delay)
            try:
                return provider.fetch_many(domain, symbols, **params)
            except CallerError:
                raise
            except Exception as exc:
                last_exc = exc
                if _is_transient(exc) and attempt < len(delays) - 1:
                    continue
                raise
        assert last_exc is not None
        raise last_exc

    def get(
        self,
        domain: str,
        symbol: str,
        *,
        refresh: bool = False,
        **params: Any,
    ) -> Envelope:
        chain = self.domain_chains.get(domain)
        if not chain:
            raise CallerError(f"No provider chain configured for domain: {domain!r}")
        cache_params = dict(params)
        cache_params.setdefault("provider", ",".join(chain))

        logger = get_logger("data-pipeline.engine", symbol=symbol)
        if self.cache is not None and not refresh:
            cached = self.cache.load(domain, symbol, **cache_params)
            if cached is not None:
                env_c = Envelope.from_dict(cached)
                if logger.enabled:
                    logger.emit(
                        "provider.cache_hit",
                        status="ok",
                        reason_code="CACHE_HIT",
                        detail={"domain": domain, "provider": env_c.provider},
                    )
                return env_c

        degraded: list[str] = []
        for pname in chain:
            provider = self.providers.get(pname)
            if provider is None:
                degraded.append(f"{pname}: provider_not_registered")
                continue
            if not self.supports(provider, domain, symbol, **params):
                # Capability mismatch, not a degradation: this provider never served this target.
                continue

            t_p = time.monotonic()
            try:
                env, sidecars = self._call_single_with_retry(provider, domain, symbol, **params)
            except CallerError:
                raise
            except Exception as exc:
                degraded.append(f"{pname}: {type(exc).__name__}: {exc}")
                if logger.enabled:
                    logger.emit(
                        "provider.error",
                        level="WARN",
                        status="degraded",
                        reason_code=classify_error_reason(exc),
                        duration_ms=(time.monotonic() - t_p) * 1000.0,
                        detail={
                            "domain": domain,
                            "provider": pname,
                            "exc_type": type(exc).__name__,
                            "exc": str(exc)[:240],
                        },
                    )
                continue

            ok, errs = self._validate(domain, env)
            if not ok:
                degraded.append(f"{pname}: validation_failed: {'; '.join(errs)}")
                if logger.enabled:
                    logger.emit(
                        "provider.validation_failed",
                        level="WARN",
                        status="degraded",
                        reason_code="VALIDATION_FAILED",
                        duration_ms=(time.monotonic() - t_p) * 1000.0,
                        detail={"domain": domain, "provider": pname, "errors": errs[:5]},
                    )
                continue

            env.degraded_from = _merge_degraded(env.degraded_from, degraded)
            if logger.enabled:
                logger.emit(
                    "provider.fetch",
                    level="WARN" if degraded else "INFO",
                    status="degraded" if degraded else "ok",
                    reason_code="PROVIDER_ERROR" if degraded else "",
                    duration_ms=(time.monotonic() - t_p) * 1000.0,
                    detail={"domain": domain, "provider": pname, "degraded_from": degraded[:5]},
                )
            if self.cache is not None:
                self.cache.save(domain, symbol, env.to_dict(), **cache_params)
            self._archive_env(env)
            if sidecars:
                self._handle_sidecars(sidecars)
            return env

        if logger.enabled:
            logger.emit(
                "provider.all_failed",
                level="ERROR",
                status="fail",
                reason_code="PROVIDER_ERROR",
                detail={"domain": domain, "degraded_from": degraded[:8]},
            )
        failed_env = Envelope(
            domain=domain,
            symbol=symbol,
            provider="none",
            data={},
            degraded_from=degraded,
            notes=["all_providers_failed"],
        )
        self._archive_env(failed_env)
        raise RuntimeError(
            f"All providers failed for domain={domain!r}, symbol={symbol!r}: {'; '.join(degraded)}"
        )

    def get_many(
        self,
        domain: str,
        symbols: Sequence[str],
        *,
        refresh: bool = False,
        **params: Any,
    ) -> dict[str, Envelope]:
        ordered_symbols = list(dict.fromkeys(symbols))
        if not ordered_symbols:
            return {}

        chain = self.domain_chains.get(domain)
        if not chain:
            raise CallerError(f"No provider chain configured for domain: {domain!r}")
        cache_params = dict(params)
        cache_params.setdefault("provider", ",".join(chain))

        logger = get_logger("data-pipeline.engine")
        results: dict[str, Envelope] = {}
        if self.cache is not None and not refresh:
            cached_map = self.cache.load_many(domain, ordered_symbols, **cache_params)
            for sym, raw in cached_map.items():
                env_c = Envelope.from_dict(raw)
                results[sym] = env_c
                if logger.enabled:
                    logger.emit(
                        "provider.cache_hit",
                        status="ok",
                        reason_code="CACHE_HIT",
                        symbol=sym,
                        detail={"domain": domain, "provider": env_c.provider},
                    )

        remaining = [sym for sym in ordered_symbols if sym not in results]
        degraded_map: dict[str, list[str]] = {sym: [] for sym in remaining}

        for pname in chain:
            if not remaining:
                break
            provider = self.providers.get(pname)
            if provider is None:
                for sym in remaining:
                    degraded_map[sym].append(f"{pname}: provider_not_registered")
                continue

            unsupported = [
                sym for sym in remaining if not self.supports(provider, domain, sym, **params)
            ]
            unsupported_set = set(unsupported)
            supported = [sym for sym in remaining if sym not in unsupported_set]
            if not supported:
                # Capability mismatch, not a degradation: keep unsupported in remaining for later providers.
                continue

            if isinstance(provider, BatchProvider):
                t_b = time.monotonic()
                try:
                    batch_out = self._call_batch_with_retry(provider, domain, supported, **params)
                except CallerError:
                    raise
                except Exception as exc:
                    reason = f"{pname}: {type(exc).__name__}: {exc}"
                    dur_b = (time.monotonic() - t_b) * 1000.0
                    rc_b = classify_error_reason(exc)
                    for sym in supported:
                        degraded_map[sym].append(reason)
                        if logger.enabled:
                            logger.emit(
                                "provider.error",
                                level="WARN",
                                status="degraded",
                                reason_code=rc_b,
                                symbol=sym,
                                duration_ms=dur_b,
                                detail={
                                    "domain": domain,
                                    "provider": pname,
                                    "exc_type": type(exc).__name__,
                                    "exc": str(exc)[:240],
                                },
                            )
                    continue

                dur_b = (time.monotonic() - t_b) * 1000.0
                next_remaining: list[str] = []
                to_cache: dict[str, dict[str, Any]] = {}
                for sym in supported:
                    env = batch_out.get(sym)
                    if env is None:
                        degraded_map[sym].append(f"{pname}: missing_in_batch_response")
                        next_remaining.append(sym)
                        continue
                    ok, errs = self._validate(domain, env)
                    if not ok:
                        degraded_map[sym].append(f"{pname}: validation_failed: {'; '.join(errs)}")
                        if logger.enabled:
                            logger.emit(
                                "provider.validation_failed",
                                level="WARN",
                                status="degraded",
                                reason_code="VALIDATION_FAILED",
                                symbol=sym,
                                duration_ms=dur_b,
                                detail={"domain": domain, "provider": pname, "errors": errs[:5]},
                            )
                        next_remaining.append(sym)
                        continue
                    env.degraded_from = _merge_degraded(env.degraded_from, degraded_map[sym])
                    if logger.enabled:
                        sym_deg = degraded_map[sym]
                        logger.emit(
                            "provider.fetch",
                            level="WARN" if sym_deg else "INFO",
                            status="degraded" if sym_deg else "ok",
                            reason_code="PROVIDER_ERROR" if sym_deg else "",
                            symbol=sym,
                            duration_ms=dur_b,
                            detail={"domain": domain, "provider": pname, "degraded_from": sym_deg[:5]},
                        )
                    results[sym] = env
                    to_cache[sym] = env.to_dict()
                    self._archive_env(env)
                if self.cache is not None and to_cache:
                    self.cache.save_many(domain, to_cache, **cache_params)
                remaining = next_remaining + unsupported
            else:
                next_remaining = []
                for sym in supported:
                    t_s = time.monotonic()
                    try:
                        env, sidecars = self._call_single_with_retry(provider, domain, sym, **params)
                    except CallerError:
                        raise
                    except Exception as exc:
                        degraded_map[sym].append(f"{pname}: {type(exc).__name__}: {exc}")
                        if logger.enabled:
                            logger.emit(
                                "provider.error",
                                level="WARN",
                                status="degraded",
                                reason_code=classify_error_reason(exc),
                                symbol=sym,
                                duration_ms=(time.monotonic() - t_s) * 1000.0,
                                detail={
                                    "domain": domain,
                                    "provider": pname,
                                    "exc_type": type(exc).__name__,
                                    "exc": str(exc)[:240],
                                },
                            )
                        next_remaining.append(sym)
                        continue

                    dur_s = (time.monotonic() - t_s) * 1000.0
                    ok, errs = self._validate(domain, env)
                    if not ok:
                        degraded_map[sym].append(f"{pname}: validation_failed: {'; '.join(errs)}")
                        if logger.enabled:
                            logger.emit(
                                "provider.validation_failed",
                                level="WARN",
                                status="degraded",
                                reason_code="VALIDATION_FAILED",
                                symbol=sym,
                                duration_ms=dur_s,
                                detail={"domain": domain, "provider": pname, "errors": errs[:5]},
                            )
                        next_remaining.append(sym)
                        continue

                    env.degraded_from = _merge_degraded(env.degraded_from, degraded_map[sym])
                    if logger.enabled:
                        sym_deg = degraded_map[sym]
                        logger.emit(
                            "provider.fetch",
                            level="WARN" if sym_deg else "INFO",
                            status="degraded" if sym_deg else "ok",
                            reason_code="PROVIDER_ERROR" if sym_deg else "",
                            symbol=sym,
                            duration_ms=dur_s,
                            detail={"domain": domain, "provider": pname, "degraded_from": sym_deg[:5]},
                        )
                    results[sym] = env
                    if self.cache is not None:
                        self.cache.save(domain, sym, env.to_dict(), **cache_params)
                    self._archive_env(env)
                    if sidecars:
                        self._handle_sidecars(sidecars)
                remaining = next_remaining + unsupported

        for sym in remaining:
            if logger.enabled:
                logger.emit(
                    "provider.all_failed",
                    level="ERROR",
                    status="fail",
                    reason_code="PROVIDER_ERROR",
                    symbol=sym,
                    detail={"domain": domain, "degraded_from": degraded_map[sym][:8]},
                )
            failed_env = Envelope(
                domain=domain,
                symbol=sym,
                provider="none",
                data={},
                degraded_from=degraded_map[sym],
                notes=["all_providers_failed"],
            )
            self._archive_env(failed_env)

        return results
