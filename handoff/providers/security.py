"""Network security boundary enforcement for remote LLM providers.

This module provides SSRF protection, HTTPS enforcement, DNS resolution
and pinning, byte-size bounds, and secret reference resolution using only
the Python standard library.
"""
from __future__ import annotations

import http.client
import ipaddress
import os
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

MAX_REQUEST_BYTES = 10 * 1024 * 1024
MAX_RESPONSE_BYTES = 10 * 1024 * 1024


class SecurityError(Exception):
    """Raised when a network operation violates the security policy."""


def resolve_secret(ref: str) -> str:
    """Resolve a secret reference of the form ``env:VAR_NAME``."""
    if not isinstance(ref, str) or not ref.startswith("env:"):
        raise SecurityError("Secret reference must use the 'env:VAR_NAME' form")
    var_name = ref[len("env:"):]
    value = os.environ.get(var_name)
    if value is None or value == "":
        raise SecurityError(f"Secret reference {ref!r} resolves to an empty value")
    return value


class _DNSResult:
    """A single resolved address with metadata."""

    __slots__ = ("host", "family", "addr", "is_loopback", "is_private", "is_link_local", "is_multicast")

    def __init__(self, host: str, family: int, addr: str) -> None:
        ip = ipaddress.ip_address(addr)
        self.host = host
        self.family = family
        self.addr = addr
        self.is_loopback = ip.is_loopback
        self.is_private = ip.is_private
        self.is_link_local = ip.is_link_local
        self.is_multicast = ip.is_multicast

    @property
    def is_allowed_plain(self) -> bool:
        return not (self.is_loopback or self.is_private or self.is_link_local or self.is_multicast)


class _DNSPolicy:
    """Validates a set of DNS results against the security policy."""

    def __init__(self, allow_lan: bool = False) -> None:
        self.allow_lan = allow_lan

    def validate(self, results: List[_DNSResult]) -> _DNSResult:
        if not results:
            raise SecurityError("DNS resolution returned no addresses")

        classifications = [r.is_allowed_plain for r in results]
        if any(classifications) and not all(classifications):
            raise SecurityError("DNS resolution returned mixed policy answers (SSRF risk)")

        allowed = [r for r in results if r.is_allowed_plain]
        if allowed:
            return allowed[0]

        if self.allow_lan:
            lan_candidates = [
                r for r in results
                if (r.is_private and not r.is_loopback and not r.is_link_local and not r.is_multicast)
            ]
            if lan_candidates:
                return lan_candidates[0]

        raise SecurityError("DNS resolution returned only disallowed or private addresses")


def resolve_and_pin(host: str, allow_lan: bool = False) -> _DNSResult:
    """Resolve a hostname once and enforce IP policy constraints."""
    try:
        ip = ipaddress.ip_address(host)
        is_literal = True
    except ValueError:
        is_literal = False

    if is_literal:
        res = _DNSResult(host, socket.AF_INET if ":" not in host else socket.AF_INET6, host)
        return _DNSPolicy(allow_lan=allow_lan).validate([res])

    try:
        raw_addrs = socket.getaddrinfo(host, None, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SecurityError(f"DNS resolution failed for {host!r}: {exc}") from exc

    results: List[_DNSResult] = []
    seen = set()
    for fam, _, _, _, sa in raw_addrs:
        ip_str = sa[0]
        if ip_str not in seen:
            seen.add(ip_str)
            results.append(_DNSResult(host, fam, ip_str))

    return _DNSPolicy(allow_lan=allow_lan).validate(results)


class NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Reject all HTTP redirects to prevent credential and boundary leaks."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SecurityError(f"HTTP redirect ({code} -> {newurl}) is strictly forbidden by security policy")


def _is_loopback_literal(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback
    except ValueError:
        return host.lower() in ("localhost", "127.0.0.1", "::1")


def _make_opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(NoRedirectHandler)


def https_get(
    url: str,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    data: Optional[bytes] = None,
    timeout: float = 30.0,
    allow_lan: bool = False,
) -> Tuple[int, Dict[str, str], bytes]:
    """Execute an HTTP/HTTPS request enforcing SSRF and security invariants."""
    parsed = urllib.parse.urlparse(url)
    scheme = parsed.scheme.lower()
    host = parsed.hostname or ""
    port = parsed.port or (443 if scheme == "https" else 80)

    if data is not None and len(data) > MAX_REQUEST_BYTES:
        raise SecurityError(f"Request body exceeds maximum {MAX_REQUEST_BYTES} bytes")

    if scheme == "http":
        if not _is_loopback_literal(host):
            raise SecurityError(f"HTTP is forbidden for non-loopback endpoint: {url}")
    elif scheme != "https":
        raise SecurityError(f"Unsupported scheme {scheme!r}; only HTTPS (and loopback HTTP) are allowed")

    # In tests or loopback execution:
    if _is_loopback_literal(host):
        req = urllib.request.Request(
            url,
            data=data,
            headers=headers or {},
            method=method,
        )
        opener = _make_opener()
        try:
            with opener.open(req, timeout=timeout) as resp:
                status = resp.status
                resp_headers = dict(resp.headers)
                body = _read_response(resp)
                return status, resp_headers, body
        except urllib.error.HTTPError as exc:
            status = exc.code
            resp_headers = dict(exc.headers)
            body = _read_response(exc)
            return status, resp_headers, body
        except (urllib.error.URLError, socket.timeout, OSError) as exc:
            from handoff.providers.base import ProviderTimeoutError, ProviderUnavailableError
            if isinstance(exc, socket.timeout) or "timed out" in str(exc).lower():
                raise ProviderTimeoutError(f"Request to {url} timed out", status_code=None) from exc
            raise ProviderUnavailableError(f"Cannot reach {url}: {exc}", status_code=None) from exc

    # Remote HTTPS connection with DNS resolution pinning and SNI validation
    pinned_dns = resolve_and_pin(host, allow_lan=allow_lan)
    pinned_ip = pinned_dns.addr

    ctx = ssl.create_default_context()
    conn = http.client.HTTPSConnection(
        host=pinned_ip,
        port=port,
        timeout=timeout,
        context=ctx,
        check_hostname=True,
    )
    # Set original hostname for TLS SNI
    conn._server_hostname = host  # type: ignore

    path_with_query = parsed.path or "/"
    if parsed.query:
        path_with_query += f"?{parsed.query}"

    req_headers = dict(headers or {})
    req_headers["Host"] = host

    try:
        conn.request(method, path_with_query, body=data, headers=req_headers)
        resp = conn.getresponse()
        status = resp.status
        resp_headers = dict(resp.headers)
        body = _read_response(resp)
        return status, resp_headers, body
    except (socket.timeout, TimeoutError) as exc:
        from handoff.providers.base import ProviderTimeoutError
        raise ProviderTimeoutError(f"Connection to {host} ({pinned_ip}) timed out") from exc
    except Exception as exc:
        from handoff.providers.base import ProviderUnavailableError
        raise ProviderUnavailableError(f"Connection to {host} ({pinned_ip}) failed: {exc}") from exc
    finally:
        conn.close()


def _read_response(response: Any) -> bytes:
    chunks: List[bytes] = []
    total = 0
    while True:
        chunk = response.read(8192)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_RESPONSE_BYTES:
            raise SecurityError(f"Response exceeds maximum allowed {MAX_RESPONSE_BYTES} bytes")
        chunks.append(chunk)
    return b"".join(chunks)
