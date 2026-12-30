"""Serve the Site Manager and official API tools from the Network server.

``unifi_sitemanager_mcp`` is a server of its own upstream, and its tool
modules register on ``unifi_sitemanager_mcp.runtime.server``. Handing them a
stand-in whose ``tool`` registers here adds those tools without touching the
copied code. Neither these tools nor the official API reads wait for the
Network controller session: Site Manager is a cloud API, and the official
Network API authenticates each request with the API key.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import unifi_sitemanager_mcp.runtime as sitemanager_runtime
from unifi_sitemanager_mcp.categories import SITEMANAGER_CATEGORY_MAP

from unifi_core.policy_gate import PolicyGateChecker
from unifi_mcp_shared.permissioned_tool import create_permissioned_tool
from unifi_network_mcp.bootstrap import logger
from unifi_network_mcp.categories import NETWORK_CATEGORY_MAP
from unifi_network_mcp.runtime import get_operation_gate
from unifi_network_mcp.runtime import server as network_server
from unifi_network_mcp.tool_index import register_tool
from unifi_network_mcp.utils.diagnostics import diagnostics_enabled, wrap_tool

official_policy = PolicyGateChecker(server_prefix="network", category_map=NETWORK_CATEGORY_MAP)


def _registrar(prefix: str, checker: PolicyGateChecker, gate: Any) -> SimpleNamespace:
    tool = create_permissioned_tool(
        original_tool_decorator=network_server._original_tool,
        policy_gate_checker=checker,
        server_prefix=prefix,
        register_tool_fn=register_tool,
        diagnostics_enabled_fn=diagnostics_enabled,
        wrap_tool_fn=wrap_tool,
        logger=logger,
        gate_provider=gate,
    )
    return SimpleNamespace(tool=tool)


# For the official API's read tools; the write tool registers like every other write.
official_server = _registrar("network", official_policy, get_operation_gate)
sitemanager_server = _registrar(
    "sitemanager", PolicyGateChecker(server_prefix="sitemanager", category_map=SITEMANAGER_CATEGORY_MAP), None
)


def site_manager_connection() -> Any:
    """The Site Manager HTTP client; ``configured`` says whether it has a key."""
    return sitemanager_runtime.connection_manager


def register_site_manager_tools() -> None:
    """Import the Site Manager tool modules with this server in place of their own."""
    import importlib
    import pkgutil

    sitemanager_runtime.server = sitemanager_server
    package = importlib.import_module("unifi_sitemanager_mcp.tools")
    for module in pkgutil.iter_modules(package.__path__):
        importlib.import_module(f"unifi_sitemanager_mcp.tools.{module.name}")
