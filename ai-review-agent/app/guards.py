"""Allowlists for SHAs, paths, providers, and outbound URLs."""

from __future__ import annotations

import ipaddress
import re
import socket
from pathlib import Path
from urllib.parse import urlsplit

ALLOWED_PROVIDERS = frozenset({"github", "gitlab"})
REPO_KEY_RE = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)+$")
JOB_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
MAX_REPO_KEY_LENGTH = 200
MAX_JOB_ID_LENGTH = 180
METADATA_NETWORKS = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fe80::/10"),
)


class GuardError(ValueError):
    """Raised when an untrusted value fails an allowlist check."""


def is_git_sha(value: str) -> bool:
    if not value or len(value) < 7 or len(value) > 64:
        return False
    return all(char in "0123456789abcdefABCDEF" for char in value)


def require_git_sha(value: str, *, allow_empty: bool = False) -> str:
    if allow_empty and not value:
        return ""
    if not is_git_sha(value):
        raise GuardError("Invalid git SHA")
    return value.lower()


def require_provider(provider: str) -> str:
    value = (provider or "").strip().lower()
    if value not in ALLOWED_PROVIDERS:
        raise GuardError("Unsupported provider")
    return value


def require_repo_key(repo_key: str) -> str:
    value = (repo_key or "").strip()
    if not value or len(value) > MAX_REPO_KEY_LENGTH or REPO_KEY_RE.fullmatch(value) is None:
        raise GuardError("Invalid repo_key")
    return value


def require_job_id(job_id: str) -> str:
    value = (job_id or "").strip()
    if not value or len(value) > MAX_JOB_ID_LENGTH or JOB_ID_RE.fullmatch(value) is None:
        raise GuardError("Invalid job id")
    return value


def canonical_host(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    if host.startswith("www."):
        return host[4:]
    return host


def _resolved_ips(host: str) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        return [ipaddress.ip_address(host)]
    except ValueError:
        pass
    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    try:
        addresses.extend(ipaddress.ip_address(item[4][0]) for item in socket.getaddrinfo(host, None))
    except socket.gaierror:
        return []
    return addresses


def _is_metadata_ip(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return any(address in network for network in METADATA_NETWORKS)


def require_http_url(url: str, *, resolve_dns: bool = True) -> str:
    raw = (url or "").strip()
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"}:
        raise GuardError("URL must use http or https")
    if parsed.username or parsed.password:
        raise GuardError("URL must not contain credentials")
    if not parsed.hostname:
        raise GuardError("URL host is required")
    host = parsed.hostname
    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address]
    try:
        addresses = [ipaddress.ip_address(host)]
    except ValueError:
        addresses = _resolved_ips(host) if resolve_dns else []
    if any(_is_metadata_ip(address) for address in addresses):
        raise GuardError("URL host is not allowed")
    return raw.rstrip("/")


def require_url_for_connection(url: str, base_url: str) -> str:
    checked = require_http_url(url)
    allowed = require_http_url(base_url)
    if canonical_host(checked) != canonical_host(allowed):
        raise GuardError("URL host does not match the connection")
    return checked


def contained_path(root: Path, *parts: str) -> Path:
    resolved_root = root.resolve()
    candidate = resolved_root.joinpath(*parts).resolve()
    if candidate == resolved_root or not candidate.is_relative_to(resolved_root):
        raise GuardError("Path escapes the allowed root")
    if len(candidate.relative_to(resolved_root).parts) < 1:
        raise GuardError("Path is too shallow")
    return candidate
