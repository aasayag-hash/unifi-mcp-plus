"""Which published documents may be used, and a verified local copy of them.

``api-lock.json`` ships with the package and is only changed by
``scripts/update.py``. A document whose SHA-256 is not the recorded one is
never used, so a change on Ubiquiti's site does nothing until it is reviewed.
The documents themselves are downloaded on first use: Ubiquiti publishes them
without a licence that allows redistributing them here.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import Any

import aiohttp

from unifi_network_mcp.official_api.spec import Spec, SpecError

logger = logging.getLogger("unifi-network-mcp")

DOCS_ORIGIN = "https://developer.ui.com"
SERVICES = ("network", "site-manager")
LOCK_PATH = Path(__file__).with_name("api-lock.json")
MAX_DOCUMENT_BYTES = 5 * 1024 * 1024
_VERSION = re.compile(r"\d+(?:\.\d+){1,3}")


class LockError(RuntimeError):
    """No verified document is available. The text is safe to show."""


def version_key(version: str) -> tuple[int, ...]:
    match = _VERSION.match(version.strip().removeprefix("v"))
    if match is None:
        raise LockError("The version is not in a recognised form.")
    return tuple(int(part) for part in match[0].split("."))


def document_url(service: str, version: str) -> str:
    if service not in SERVICES or not _VERSION.fullmatch(version):
        raise LockError("Unknown API document.")
    return f"{DOCS_ORIGIN}/{service}/v{version}/openapi.json"


def load_lock(path: Path = LOCK_PATH) -> dict[str, dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return {service: data["services"].get(service, {}) for service in SERVICES}


def choose_version(available: list[str], running: str | None) -> str:
    """The newest recorded version that is not newer than *running*; the newest one if None."""
    if not available:
        raise LockError("No API document is recorded for this service.")
    ordered = sorted(available, key=version_key)
    if running is None:
        return ordered[-1]
    usable = [version for version in ordered if version_key(version) <= version_key(running)]
    if not usable:
        raise LockError(
            f"This console runs Network {running}, older than the first supported API document ({ordered[0]})."
        )
    return usable[-1]


def published_versions(index: str) -> dict[str, list[str]]:
    """Versions per service named in developer.ui.com/llms.txt, oldest first."""
    found: dict[str, set[str]] = {service: set() for service in SERVICES}
    pattern = rf"{re.escape(DOCS_ORIGIN)}/({'|'.join(SERVICES)})/v({_VERSION.pattern})/"
    for service, version in re.findall(pattern, index):
        found[service].add(version)
    if not all(found.values()):
        raise LockError("developer.ui.com/llms.txt no longer lists the API versions in the known form.")
    return {service: sorted(versions, key=version_key) for service, versions in found.items()}


def cache_directory() -> Path:
    configured = os.environ.get("UNIFI_MCP_PLUS_CACHE_DIR")
    if configured:
        return Path(configured).expanduser()
    base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_CACHE_HOME")
    return (Path(base) if base else Path.home() / ".cache") / "unifi-mcp-plus"


async def download(url: str) -> bytes:
    """Fetch one page of Ubiquiti's developer site. No credentials, no redirects, bounded size."""
    if not url.startswith(f"{DOCS_ORIGIN}/"):
        raise LockError("API documents are only downloaded from developer.ui.com.")
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60), trust_env=True) as session:
            async with session.get(url, allow_redirects=False) as response:
                if response.status != 200:
                    raise LockError(f"developer.ui.com answered HTTP {response.status} for {url}.")
                body = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    body += chunk
                    if len(body) > MAX_DOCUMENT_BYTES:
                        raise LockError(f"The document at {url} is larger than expected.")
                return bytes(body)
    except (aiohttp.ClientError, TimeoutError) as exc:
        raise LockError(f"Could not download {url} ({type(exc).__name__}).") from None


async def load_spec(service: str, version: str, entry: dict[str, Any]) -> Spec:
    """The recorded document, from the cache or downloaded, once its hash matches."""
    expected = entry["sha256"]
    path = cache_directory() / f"{service}-{version}-{expected[:16]}.json"
    raw: bytes | None = None
    try:
        raw = path.read_bytes()
    except OSError:
        pass
    if raw is not None and hashlib.sha256(raw).hexdigest() != expected:
        logger.warning("[official-api] Ignoring a cached document that does not match api-lock.json.")
        raw = None
    if raw is None:
        raw = await download(document_url(service, version))
        if hashlib.sha256(raw).hexdigest() != expected:
            raise LockError(
                f"The {service} {version} API document on developer.ui.com changed since it was reviewed, so it "
                "is not used. Update this server, or run scripts/update.py if you maintain it."
            )
        _store(path, raw)
    try:
        spec = Spec(service, json.loads(raw))
    except (SpecError, ValueError) as exc:
        raise LockError(f"The {service} {version} API document could not be read: {exc}") from None
    # Only reviewed operations, with the access they were reviewed with.
    recorded = {**dict.fromkeys(entry["reads"], True), **dict.fromkeys(entry["writes"], False)}
    spec.operations = {
        op_id: op for op_id, op in spec.operations.items() if op_id in recorded and recorded[op_id] == op.is_read
    }
    return spec


def _store(path: Path, raw: bytes) -> None:
    """Best effort: without a writable cache the document is downloaded again next time."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            handle.write(raw)
        os.replace(handle.name, path)
    except OSError as exc:
        logger.warning("[official-api] Could not cache an API document (%s).", type(exc).__name__)
