# unifi-mcp-plus

One MCP server for UniFi Network and Site Manager. Most of the code is copied from sirkirby/unifi-mcp; see UPSTREAM.md for the base.

## Layout

- `apps/network`: the server. Entry point `plus_main.py` (read-only by default), then upstream's `main.py`.
- `apps/network/src/unifi_network_mcp/official_api/`: ours. OpenAPI documents to operations, `api-lock.json`, HTTP client.
- `apps/network/src/unifi_network_mcp/site_manager.py`: ours. Registers the `apps/sitemanager` tools on this server.
- `packages/unifi-core`, `packages/unifi-mcp-shared`: copied. Managers, permissions, previews, lazy loading.
- `scripts/update.py`: ours. Follows Ubiquiti's documents and the original project.

## Rules

- Put new code in new files. Change copied files as little as possible: every change can become a merge conflict.
- Mark lines added to copied files with a `unifi-mcp-plus` comment where the format allows it.
- Never edit `api-lock.json`, `tools_manifest.json` or `uv.lock` by hand.
- Never commit Ubiquiti's OpenAPI documents: they carry no licence to redistribute.
- Never commit real addresses, MACs, console names, fingerprints or keys. Use 192.0.2.0/24 and example.com.
- `ToolAnnotations` and permission kwargs are mandatory on tools; a tool that writes needs a preview, a `risk` and an entry in `RISK_CLASSES`.

## Commands

```bash
uv sync --all-packages --all-groups --all-extras
uv run --no-sync python apps/network/scripts/generate_tool_manifest.py   # after changing any tool
uv run --no-sync pytest apps/network/tests tests -n 4                    # from the root
(cd packages/unifi-core && uv run --no-sync pytest tests -n 4)           # same for the other packages
UNIFI_MCP_ONLINE_TESTS=1 uv run --no-sync pytest tests                   # also against developer.ui.com
```

Set `PYTHONUTF8=1` on Windows. Tests that fail there, or that need parts of the original project not copied here, are listed in `tests/known_failures.txt`.
