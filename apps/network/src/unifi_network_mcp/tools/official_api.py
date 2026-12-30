"""Read tools over Ubiquiti's official, documented APIs.

Generic on purpose: an endpoint added to a reviewed API document is reachable
without new code. The write tool is in ``official_write``, so that these stay
listed directly in lazy mode, where only read-only tools may be.
"""

import logging
from typing import Annotated, Any, Dict, Literal, Optional

from mcp.types import ToolAnnotations
from pydantic import Field

from unifi_core.exceptions import UniFiError
from unifi_core.redaction import redact_sensitive_fields
from unifi_network_mcp.official_api import lock
from unifi_network_mcp.official_api.service import NETWORK, SITE_MANAGER, official_api
from unifi_network_mcp.official_api.spec import OperationInputError
from unifi_network_mcp.runtime import connection_manager, firewall_manager, should_redact_sensitive_fields
from unifi_network_mcp.site_manager import official_server as server
from unifi_network_mcp.site_manager import site_manager_connection

logger = logging.getLogger(__name__)

_READ = ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False)
MAX_RESULTS = 25

Service = Annotated[
    Optional[Literal["network", "site-manager"]],
    Field(description="Only this API: 'network' (the local console) or 'site-manager' (Ubiquiti's cloud)."),
]


def failure(operation: str, exc: Exception) -> Dict[str, Any]:
    """Known errors carry text written for the caller; of anything else only the class is shown."""
    logger.error("Failed to %s: %s", operation, type(exc).__name__)
    known = isinstance(exc, (UniFiError, lock.LockError, OperationInputError))
    return {"success": False, "error": f"Failed to {operation}: {exc if known else type(exc).__name__}"}


async def with_site(op: Any, params: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """*params* with the configured site filled in when the operation needs one and none was given."""
    filled = dict(params or {})
    if op.service == NETWORK and "siteId" in op.path_parameters and not filled.get("siteId"):
        try:
            filled["siteId"] = await firewall_manager._get_integration_site_id()
        except RuntimeError as exc:
            raise OperationInputError(f"siteId was left out and could not be resolved: {exc}") from None
    return filled


@server.tool(
    name="unifi_official_search",
    description=(
        "Search the operations of Ubiquiti's official APIs: Network (the version this console runs) and Site "
        "Manager. Covers what the other tools lack, such as switch stacks, MC-LAG, hotspot guests, RADIUS "
        "profiles, device tags, site-to-site tunnels and network references. When another unifi_ tool does the "
        "same job, prefer it. Pass 'operation' with an exact id to get its parameters and body schema. "
        "IDs of the official API are UUIDs: never mix them with IDs from the other unifi_ tools."
    ),
    annotations=_READ,
    permission_action="read",
    auth="api_key_only",
)
async def official_search(
    query: Annotated[Optional[str], Field(description="Words to look for, e.g. 'switch stack'.")] = None,
    operation: Annotated[
        Optional[str], Field(description="Exact operation id to describe in full, e.g. 'createDnsPolicy'.")
    ] = None,
    definition: Annotated[
        Optional[str],
        Field(description="With 'operation': one name from its omitted_definitions, to get that schema."),
    ] = None,
    service: Service = None,
) -> Dict[str, Any]:
    """Search or describe official operations."""
    try:
        if operation:
            spec, op = await official_api.find(operation, connection_manager, service)
            if definition:
                if definition not in spec.schemas:
                    raise OperationInputError("There is no definition with that name.")
                return {"success": True, "data": spec.bundle(spec.schemas[definition])}
            return {"success": True, "data": spec.describe(op)}
        found: list[Any] = []
        unavailable: Dict[str, str] = {}
        for name in (service,) if service else (NETWORK, SITE_MANAGER):
            try:
                found += (await official_api.spec(name, connection_manager)).search(query)
            except (UniFiError, lock.LockError) as exc:
                unavailable[name] = str(exc)
        data: Dict[str, Any] = {"operations": [op.brief() for op in found[:MAX_RESULTS]], "total": len(found)}
        if len(found) > MAX_RESULTS:
            data["note"] = f"Showing the first {MAX_RESULTS}; use more specific words."
        if unavailable:
            data["unavailable"] = unavailable
        return {"success": not (unavailable and not found), "data": data} | (
            {"error": "; ".join(unavailable.values())} if unavailable and not found else {}
        )
    except Exception as exc:
        return failure("search the official API", exc)


@server.tool(
    name="unifi_official_read",
    description=(
        "Run a read operation of Ubiquiti's official Network or Site Manager API. Find it first with "
        "unifi_official_search. siteId may be left out: the configured site is used. Lists are paged; when "
        "has_more is true, repeat with next_offset (Network) or nextToken (Site Manager)."
    ),
    annotations=_READ,
    permission_action="read",
    auth="api_key_only",
)
async def official_read(
    operation: Annotated[str, Field(description="Exact operation id, e.g. 'getSwitchStackPage'.")],
    params: Annotated[
        Optional[Dict[str, Any]],
        Field(description="Path and query parameters by name, e.g. {'limit': 50, 'filter': \"name.eq('x')\"}."),
    ] = None,
    body: Annotated[
        Optional[Dict[str, Any]], Field(description="Only for queryISPMetrics, a query sent as a body.")
    ] = None,
    service: Service = None,
) -> Dict[str, Any]:
    """Run an official read operation."""
    try:
        spec, op = await official_api.find(operation, connection_manager, service)
        if not op.is_read:
            raise OperationInputError(f"{op.id} changes something; use unifi_official_write.")
        if body is not None and op.body_schema is None:
            raise OperationInputError(f"{op.id} takes no body.")
        result = await official_api.call(
            spec,
            op,
            await with_site(op, params),
            body,
            connection=connection_manager,
            site_manager=site_manager_connection(),
        )
        out: Dict[str, Any] = {"success": True, "data": result}
        if isinstance(result, dict) and isinstance(result.get("data"), list):
            total, offset = result.get("totalCount"), result.get("offset")
            if isinstance(total, int) and isinstance(offset, int):
                end = offset + len(result["data"])
                out["has_more"] = bool(result["data"]) and end < total
                if out["has_more"]:
                    out["next_offset"] = end
            elif result.get("nextToken"):
                out["has_more"] = True
        return redact_sensitive_fields(out, redact_sensitive=should_redact_sensitive_fields())
    except Exception as exc:
        return failure(f"run {operation[:100]}", exc)


@server.tool(
    name="unifi_api_status",
    description=(
        "Report which official API documents this server uses: the console's Network version, the document chosen "
        "for it, whether Site Manager has an API key, and whether Ubiquiti published versions this server does "
        "not know yet. Contacts developer.ui.com."
    ),
    annotations=_READ,
    permission_action="read",
    auth="api_key_only",
)
async def api_status() -> Dict[str, Any]:
    """Report the state of the official API documents."""
    data: Dict[str, Any] = {"network": {}, "site_manager": {"api_key_configured": site_manager_connection().configured}}
    for name, key in ((NETWORK, "network"), (SITE_MANAGER, "site_manager")):
        recorded = official_api.recorded[name]
        data[key]["newest_recorded"] = lock.choose_version(list(recorded), None)
        try:
            if name == NETWORK:
                data[key]["console_version"] = await official_api.console_version(connection_manager)
            spec = await official_api.spec(name, connection_manager)
            reads = sum(op.is_read for op in spec.operations.values())
            data[key] |= {"document": spec.version, "reads": reads, "writes": len(spec.operations) - reads}
        except (UniFiError, lock.LockError) as exc:
            data[key]["error"] = str(exc)
    try:
        published = lock.published_versions((await lock.download(f"{lock.DOCS_ORIGIN}/llms.txt")).decode("utf-8"))
        missing = {
            name: new
            for name in lock.SERVICES
            if (new := [v for v in published[name] if v not in official_api.recorded[name]])
        }
        data["unknown_published_versions"] = missing
        data["advice"] = (
            "Update this server to a newer release (maintainers: run scripts/update.py)." if missing else "Up to date."
        )
    except (lock.LockError, UnicodeDecodeError) as exc:
        data["published_check_error"] = str(exc)
    return {"success": True, "data": data}
