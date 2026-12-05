"""Thin httpx wrapper with shared connection pooling, explicit proxy control, and GBK decoding fallback."""

from __future__ import annotations

import atexit
import threading
from typing import Any, Mapping, Optional

import httpx

DEFAULT_TIMEOUT = 15.0
_POOL_LIMITS = httpx.Limits(max_connections=32, max_keepalive_connections=16)

_CLIENTS: dict[tuple[bool, Optional[str]], httpx.Client] = {}
_CLIENTS_LOCK = threading.Lock()


def _build_client(
    *,
    timeout: float = DEFAULT_TIMEOUT,
    use_proxy: bool = False,
    proxy: Optional[str] = None,
) -> httpx.Client:
    if not use_proxy:
        # Force direct connection bypassing HTTP_PROXY/HTTPS_PROXY env vars
        return httpx.Client(
            trust_env=False,
            timeout=timeout,
            follow_redirects=True,
            limits=_POOL_LIMITS,
        )
    if proxy:
        return httpx.Client(
            proxy=proxy,
            trust_env=False,
            timeout=timeout,
            follow_redirects=True,
            limits=_POOL_LIMITS,
        )
    return httpx.Client(
        trust_env=True,
        timeout=timeout,
        follow_redirects=True,
        limits=_POOL_LIMITS,
    )


def _get_client(
    *,
    use_proxy: bool = False,
    proxy: Optional[str] = None,
) -> httpx.Client:
    key = (bool(use_proxy), proxy)
    with _CLIENTS_LOCK:
        client = _CLIENTS.get(key)
        if client is None or client.is_closed:
            client = _build_client(timeout=DEFAULT_TIMEOUT, use_proxy=use_proxy, proxy=proxy)
            _CLIENTS[key] = client
        return client


def close_clients() -> None:
    """Close and clear all pooled httpx clients."""
    with _CLIENTS_LOCK:
        clients = list(_CLIENTS.values())
        _CLIENTS.clear()
    for client in clients:
        try:
            if not client.is_closed:
                client.close()
        except Exception:
            pass


atexit.register(close_clients)


def _decode_response(resp: httpx.Response, encoding: Optional[str] = None) -> str:
    raw = resp.content
    candidates: list[str] = []
    if encoding:
        candidates.append(encoding)
    if resp.encoding:
        candidates.append(resp.encoding)
    candidates.extend(["utf-8", "gb18030", "gbk"])

    seen: set[str] = set()
    for enc in candidates:
        norm = enc.lower()
        if norm in seen:
            continue
        seen.add(norm)
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def http_get(
    url: str,
    *,
    params: Optional[Mapping[str, Any]] = None,
    headers: Optional[Mapping[str, str]] = None,
    timeout: float = DEFAULT_TIMEOUT,
    use_proxy: bool = False,
    proxy: Optional[str] = None,
    encoding: Optional[str] = None,
    follow_redirects: Optional[bool] = None,
) -> str:
    client = _get_client(use_proxy=use_proxy, proxy=proxy)
    req_kwargs: dict[str, Any] = {}
    if follow_redirects is not None:
        req_kwargs["follow_redirects"] = follow_redirects
    resp = client.get(url, params=params, headers=headers, timeout=timeout, **req_kwargs)
    resp.raise_for_status()
    return _decode_response(resp, encoding=encoding)


def http_get_bytes(
    url: str,
    *,
    params: Optional[Mapping[str, Any]] = None,
    headers: Optional[Mapping[str, str]] = None,
    timeout: float = DEFAULT_TIMEOUT,
    use_proxy: bool = False,
    proxy: Optional[str] = None,
    follow_redirects: Optional[bool] = None,
) -> bytes:
    client = _get_client(use_proxy=use_proxy, proxy=proxy)
    req_kwargs: dict[str, Any] = {}
    if follow_redirects is not None:
        req_kwargs["follow_redirects"] = follow_redirects
    resp = client.get(url, params=params, headers=headers, timeout=timeout, **req_kwargs)
    resp.raise_for_status()
    return resp.content


def http_post_form(
    url: str,
    data: Optional[Mapping[str, Any]] = None,
    *,
    params: Optional[Mapping[str, Any]] = None,
    headers: Optional[Mapping[str, str]] = None,
    timeout: float = DEFAULT_TIMEOUT,
    use_proxy: bool = False,
    proxy: Optional[str] = None,
    encoding: Optional[str] = None,
    follow_redirects: Optional[bool] = None,
) -> str:
    client = _get_client(use_proxy=use_proxy, proxy=proxy)
    req_kwargs: dict[str, Any] = {}
    if follow_redirects is not None:
        req_kwargs["follow_redirects"] = follow_redirects
    resp = client.post(url, data=data, params=params, headers=headers, timeout=timeout, **req_kwargs)
    resp.raise_for_status()
    return _decode_response(resp, encoding=encoding)


def http_post_json(
    url: str,
    payload: Any = None,
    *,
    params: Optional[Mapping[str, Any]] = None,
    headers: Optional[Mapping[str, str]] = None,
    timeout: float = DEFAULT_TIMEOUT,
    use_proxy: bool = False,
    proxy: Optional[str] = None,
    follow_redirects: Optional[bool] = None,
) -> Any:
    client = _get_client(use_proxy=use_proxy, proxy=proxy)
    req_kwargs: dict[str, Any] = {}
    if follow_redirects is not None:
        req_kwargs["follow_redirects"] = follow_redirects
    resp = client.post(url, json=payload, params=params, headers=headers, timeout=timeout, **req_kwargs)
    resp.raise_for_status()
    return resp.json()
