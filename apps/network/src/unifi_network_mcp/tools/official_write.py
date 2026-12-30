"""The write tool over Ubiquiti's official, documented Network API."""

from typing import Annotated, Any, Dict, Optional

from mcp.types import ToolAnnotations
from pydantic import Field

from unifi_core.confirmation import preview_response
from unifi_core.exceptions import UniFiError
from unifi_core.redaction import redact_sensitive_fields, redaction_marker_paths
from unifi_network_mcp.official_api.service import SITE_MANAGER, official_api, policy_action, policy_denial
from unifi_network_mcp.official_api.spec import Operation, OperationInputError, Spec
from unifi_network_mcp.runtime import connection_manager, server, should_redact_sensitive_fields
from unifi_network_mcp.site_manager import official_policy, site_manager_connection
from unifi_network_mcp.tools.official_api import failure, with_site


async def _current(spec: Spec, op: Operation, params: Dict[str, Any]) -> Any:
    """What the resource holds now, when the same path can be read; None otherwise."""
    if op.method not in ("PUT", "PATCH", "DELETE"):
        return None
    reader = next((o for o in spec.operations.values() if o.path == op.path and o.method == "GET"), None)
    if reader is None:
        return None
    accepted = {*reader.path_parameters, *(p["name"] for p in reader.parameters)}
    return await official_api.call(
        spec,
        reader,
        {name: value for name, value in params.items() if name in accepted},
        None,
        connection=connection_manager,
        site_manager=site_manager_connection(),
    )


@server.tool(
    name="unifi_official_write",
    description=(
        "Run an operation of Ubiquiti's official Network API that changes something. Find it with "
        "unifi_official_search, passing 'operation' to see its body schema. The first call only previews; repeat "
        "the same arguments with confirm=true and the preview_token it returned to execute. PUT replaces the whole "
        "resource: send every field, not only the changed one. Prefer a specific unifi_ tool when there is one."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False),
    permission_category="official_api",
    permission_action="update",
    # Any change is possible here, cutting off a device included, so the preview is never skipped.
    risk="reachability",
    auth="api_key_only",
)
async def official_write(
    operation: Annotated[str, Field(description="Exact operation id, e.g. 'createDnsPolicy'.")],
    params: Annotated[
        Optional[Dict[str, Any]],
        Field(description="Path and query parameters by name. siteId may be left out."),
    ] = None,
    body: Annotated[
        Optional[Dict[str, Any]], Field(description="The JSON body the operation's schema asks for.")
    ] = None,
    confirm: Annotated[bool, Field(description="False previews; true executes, with the preview_token.")] = False,
) -> Dict[str, Any]:
    """Preview or run an official write operation."""
    try:
        spec, op = await official_api.find(operation, connection_manager)
        if op.is_read:
            raise OperationInputError(f"{op.id} only reads; use unifi_official_read.")
        if op.service == SITE_MANAGER:
            raise OperationInputError("Site Manager operations that change something are not supported.")
        denied = policy_denial(official_policy, op)
        if denied:
            return {"success": False, "error": denied}
        if op.body_schema is None and body is not None:
            raise OperationInputError(f"{op.id} takes no body.")
        if op.body_required and body is None:
            raise OperationInputError(f"{op.id} needs a body; unifi_official_search describes it.")
        if redaction_marker_paths(body):
            raise OperationInputError("The body contains redacted values; replace them with the real ones.")
        filled = await with_site(op, params)
        path, query = spec.build(op, filled)
        redact = should_redact_sensitive_fields()
        if not confirm:
            warnings = [f"The body may be invalid: {problem}" for problem in spec.body_problems(op, body)]
            if op.method == "PUT":
                warnings.append("PUT replaces the whole resource: a field left out may be reset.")
            if op.method == "DELETE":
                warnings.append("Deleting cannot be undone.")
            current = None
            try:
                current = await _current(spec, op, filled)
            except UniFiError as exc:
                warnings.append(f"The current state could not be read: {exc}")
            return redact_sensitive_fields(
                preview_response(
                    action=policy_action(op),
                    resource_type=op.tag,
                    resource_id=path,
                    resource_name=op.summary,
                    current_state=current if isinstance(current, dict) else {},
                    proposed_changes={"method": op.method, "path": path, "query": query, "body": body},
                    warnings=warnings,
                ),
                redact_sensitive=redact,
            )
        result = await official_api.call(
            spec, op, filled, body, connection=connection_manager, site_manager=site_manager_connection()
        )
        return redact_sensitive_fields(
            {"success": True, "message": f"{op.summary}: done.", "data": result}, redact_sensitive=redact
        )
    except Exception as exc:
        return failure(f"run {operation[:100]}", exc)
