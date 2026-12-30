"""Entry point of unifi-mcp-plus: the Network server, read-only unless told otherwise."""

from __future__ import annotations

import os

from unifi_core.policy_gate import read_only_env_var_names
from unifi_mcp_shared.bootstrap import load_process_env


def apply_read_only_default() -> bool:
    """Turn read-only mode on when the operator set neither variable. Returns whether it did."""
    names = read_only_env_var_names("network")
    if any(os.environ.get(name, "").strip() for name in names):
        return False
    os.environ[names[0]] = "true"
    return True


async def _serve() -> None:
    from unifi_network_mcp.main import main_async
    from unifi_network_mcp.site_manager import site_manager_connection

    try:
        await main_async()
    finally:
        await site_manager_connection().close()


def main() -> None:
    # The settings file first: it may be what sets the variable.
    load_process_env()
    defaulted = apply_read_only_default()

    from unifi_mcp_shared.server_lifecycle import run_main
    from unifi_network_mcp.bootstrap import logger

    if defaulted:
        logger.info("[policy] Read-only by default. Set UNIFI_NETWORK_READ_ONLY=false to allow changes.")
    run_main(_serve, logger=logger)


if __name__ == "__main__":
    main()
