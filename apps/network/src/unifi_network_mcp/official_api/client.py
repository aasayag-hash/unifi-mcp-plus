"""Send one official Network API request to the configured console.

The destination is always the console from this server's settings, over its
own TLS settings (certificate pin included). Writes are sent exactly once.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import aiohttp

from unifi_core.auth import api_key_variables
from unifi_core.exceptions import (
    UniFiAuthError,
    UniFiConnectionError,
    UniFiMalformedResponseError,
    UniFiOperationError,
    UniFiPermissionError,
    UniFiRateLimitError,
)
from unifi_core.operation_gate import write_request_bound
from unifi_core.request_paths import check_request_path
from unifi_core.tls import certificate_failure, is_certificate_error

MAX_RESPONSE_BYTES = 10 * 1024 * 1024
TIMEOUT_SECONDS = 30
_MAX_RETRIES = 2
_MAX_WAIT_SECONDS = 10.0


async def request(
    connection: Any,
    method: str,
    path: str,
    *,
    params: dict[str, str] | None = None,
    body: Any = None,
    retry: bool = False,
) -> Any:
    """The decoded JSON answer, or None when the console answers without a body."""
    auth = connection.unifi_auth
    if auth is None or not auth.has_api_key:
        variables = api_key_variables(connection.tls_env_prefix) or "the console's API key"
        raise UniFiAuthError(
            "The official Network API needs an API key. Create one in UniFi Network under "
            f"Settings > Control Plane > Integrations and set {variables}."
        )
    check_request_path(path)
    origin = f"https://{connection.host}:{connection.port}"
    deadline = time.monotonic() + _MAX_WAIT_SECONDS
    attempt = 0
    while True:
        attempt += 1
        status, retry_after, raw = await _send(connection, auth, origin, method, path, params, body)
        if status != 429:
            return _interpret(status, raw)
        wait = _seconds(retry_after)
        if not retry or attempt > _MAX_RETRIES or wait is None or time.monotonic() + wait > deadline:
            hint = f" Retry after {wait:g} seconds." if wait is not None else ""
            raise UniFiRateLimitError(f"The console's API rate limit was reached; nothing was retried.{hint}")
        await asyncio.sleep(wait)


async def _send(
    connection: Any, auth: Any, origin: str, method: str, path: str, params: dict[str, str] | None, body: Any
) -> tuple[int, str | None, bytes]:
    failure: Exception
    session = await auth.get_api_key_session(origin)
    try:
        async with (
            write_request_bound(),
            session.request(
                method,
                f"{origin}/proxy/network/integration{path}",
                params=params or None,
                json=body,
                headers={"Accept": "application/json"},
                ssl=connection.ssl,
                timeout=aiohttp.ClientTimeout(total=TIMEOUT_SECONDS),
                allow_redirects=False,
            ) as response,
        ):
            raw = bytearray()
            async for chunk in response.content.iter_chunked(65536):
                raw += chunk
                if len(raw) > MAX_RESPONSE_BYTES:
                    raise UniFiOperationError("The console's answer is too large; request a smaller page.")
            return response.status, response.headers.get("Retry-After"), bytes(raw)
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        if is_certificate_error(exc):
            failure = certificate_failure(exc, env_prefix=connection.tls_env_prefix)
        else:
            # The original text names the console and may quote the request.
            unsure = "" if method == "GET" else " The change may or may not have been applied; read it back first."
            failure = UniFiConnectionError(f"The console did not answer ({type(exc).__name__}).{unsure}")
    finally:
        await session.close()
    raise failure from None


def _seconds(value: str | None) -> float | None:
    try:
        seconds = float(value) if value is not None else None
    except ValueError:
        return None
    return seconds if seconds is not None and 0 <= seconds < 3600 else None


def _interpret(status: int, raw: bytes) -> Any:
    try:
        payload = json.loads(raw) if raw.strip() else None
    except ValueError:
        payload = None
        if 200 <= status < 300:
            raise UniFiMalformedResponseError("The console answered with something other than JSON.") from None
    if 200 <= status < 300:
        return payload
    detail = ""
    if isinstance(payload, dict):
        parts = [str(payload[key])[:300] for key in ("code", "message") if isinstance(payload.get(key), str)]
        detail = f": {' - '.join(parts)}" if parts else ""
    if status == 401:
        raise UniFiAuthError(f"The console rejected the API key (401){detail}")
    if status == 403:
        raise UniFiPermissionError(f"The API key may not do this (403){detail}")
    raise UniFiOperationError(f"The console refused the request ({status}){detail}")
