#!/usr/bin/env python3
"""Generate the static tool manifest for unifi-network-mcp.

Output: ``src/unifi_network_mcp/tools_manifest.json``
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from unifi_mcp_shared.manifest_generator import generate_and_write


def add_site_manager_modules(manifest_path: Path) -> None:
    """unifi-mcp-plus: map the Site Manager tools, whose names the source scan above cannot see."""
    from unifi_network_mcp.categories import TOOL_MODULE_MAP

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["module_map"] = {
        tool["name"]: TOOL_MODULE_MAP[tool["name"]] for tool in manifest["tools"] if tool["name"] in TOOL_MODULE_MAP
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    code = generate_and_write(
        project_root=root,
        package="unifi_network_mcp",
        tool_prefix="unifi_",
        meta_prefix="unifi",
        server_label="UniFi Network",
        fallback_label="UniFi",
    )
    if code == 0:
        add_site_manager_modules(root / "src/unifi_network_mcp/tools_manifest.json")
    sys.exit(code)
