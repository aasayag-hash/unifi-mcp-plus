# unifi-mcp-plus

**English** | [Español](README.es.md)

An [MCP](https://modelcontextprotocol.io) server that lets an AI assistant such as Claude see and, if you allow it, manage a UniFi network. One server covers three things:

| Source | What it gives you | Needs |
|---|---|---|
| **UniFi Network, internal API** | 224 tools: clients, devices, WiFi, firewall, NAT, QoS, port forwards, VPN, traffic flows, IPS, backups… | The console's address and credentials |
| **UniFi Network, official API** | Every operation Ubiquiti documents for *your* console's version, including switch stacks, MC-LAG, hotspot guests, RADIUS profiles, device tags and site-to-site tunnels | A Network API key |
| **UniFi Site Manager** | Hosts, sites and devices across all your consoles, ISP metrics, SD-WAN (read-only) | A Site Manager API key (optional) |

It is **read-only by default**. Changing anything has to be switched on.

> **Unofficial.** Not made, endorsed or supported by Ubiquiti. It derives from [sirkirby/unifi-mcp](https://github.com/sirkirby/unifi-mcp) by Chris Kirby, which provides the 224 internal-API tools and the Site Manager tools. If you don't need the additions below, use that project directly: it has wider product coverage and frequent releases.

## What this adds to the original

- Site Manager and Network in a single server.
- Generic tools over Ubiquiti's published OpenAPI documents, matched to the version your console runs.
- Read-only mode on by default.
- A maintenance script that follows both Ubiquiti's API documents and the original project.

## Requirements

- A UniFi OS console (Dream Machine, Cloud Gateway, Cloud Key…) running UniFi Network 9.0.120 or newer for the official API tools.
- [uv](https://docs.astral.sh/uv/getting-started/installation/). It downloads Python 3.13 by itself.
- [Git](https://git-scm.com/downloads).

## Install

```bash
git clone https://github.com/aasayag-hash/unifi-mcp-plus.git
cd unifi-mcp-plus
uv sync --package unifi-network-mcp
```

On Windows, if the clone fails with "Filename too long", run `git config --global core.longpaths true` first.

### 1. Create the credentials

Save each secret in its own file that only you can read. Don't paste them into a chat.

- **Network API key** (official API): in UniFi Network, *Settings → Control Plane → Integrations*.
- **Local user** (internal API): in UniFi OS, create an admin restricted to local access. A read-only role is enough if you won't make changes.
- **Site Manager API key** (optional): at [unifi.ui.com](https://unifi.ui.com), *Settings → API Keys*. Choose **Read Only**.

### 2. Add it to your client

**Claude Code**

```bash
claude mcp add unifi --scope user \
  -e UNIFI_NETWORK_HOST=192.168.1.1 \
  -e UNIFI_NETWORK_USERNAME=mcp-reader \
  -e UNIFI_NETWORK_PASSWORD_FILE=/path/to/network-password \
  -e UNIFI_NETWORK_API_KEY_FILE=/path/to/network-api-key \
  -e UNIFI_SITEMANAGER_API_KEY_FILE=/path/to/sitemanager-api-key \
  -- uv run --directory /path/to/unifi-mcp-plus --no-sync unifi-mcp-plus
```

**Claude Desktop**: *Settings → Developer → Edit Config*, then restart the app.

```json
{
  "mcpServers": {
    "unifi": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/unifi-mcp-plus", "--no-sync", "unifi-mcp-plus"],
      "env": {
        "UNIFI_NETWORK_HOST": "192.168.1.1",
        "UNIFI_NETWORK_USERNAME": "mcp-reader",
        "UNIFI_NETWORK_PASSWORD_FILE": "/path/to/network-password",
        "UNIFI_NETWORK_API_KEY_FILE": "/path/to/network-api-key",
        "UNIFI_SITEMANAGER_API_KEY_FILE": "/path/to/sitemanager-api-key"
      }
    }
  }
}
```

In JSON on Windows, write paths with `/` or `\\`.

### 3. Try it

Ask your assistant:

- "Which official API version is my UniFi server using?"
- "List my UniFi devices and tell me which ones have an update."
- "Do I have any switch stacks?"
- "How was my ISP's latency over the last 24 hours?" (Site Manager)

## Settings

| Variable | Default | Purpose |
|---|---|---|
| `UNIFI_NETWORK_HOST` | required | Address of the console |
| `UNIFI_NETWORK_USERNAME`, `UNIFI_NETWORK_PASSWORD` | – | Local user, for the internal API |
| `UNIFI_NETWORK_API_KEY` | – | Network API key, for the official API |
| `UNIFI_SITEMANAGER_API_KEY` | – | Site Manager API key |
| `UNIFI_NETWORK_READ_ONLY` | `true` | `false` allows changes |
| `UNIFI_NETWORK_SSL_FINGERPRINT` | – | SHA-256 of the console's certificate. **Recommended**: without it, or `UNIFI_NETWORK_VERIFY_SSL=true`, the certificate is not checked |
| `UNIFI_NETWORK_SITE` | `default` | Site to work on |
| `UNIFI_MCP_PLUS_CACHE_DIR` | your user cache folder | Where API documents are kept |

Every secret also accepts the `_FILE` suffix, as in the examples. [.env.example](.env.example) lists these; the inherited options are in the [Network configuration guide](apps/network/docs/configuration.md).

## Allowing changes

Set `UNIFI_NETWORK_READ_ONLY=false`. Then:

- Tools that change something first return a preview and only act when called again with `confirm=true`.
- `unifi_official_write` additionally requires a single-use token from its own preview, tied to exactly those arguments.
- A preview proves the request was shown to the assistant, not that a person approved it. **Keep your client's permission prompts on** for these tools.
- You can close specific kinds of change, for example `UNIFI_POLICY_NETWORK_DELETE=false`. Gates apply to the official API tools too. See [permissions](apps/network/docs/permissions.md).

## Tools added here

| Tool | Does |
|---|---|
| `unifi_official_search` | Finds official operations and shows their parameters and schemas |
| `unifi_official_get` | Runs a read operation |
| `unifi_official_write` | Previews and runs a change |
| `unifi_api_status` | Shows your console's version, the document in use and whether there are newer ones |

IDs from the official API are not interchangeable with those of the other tools.

## Updating

```bash
git pull
uv sync --package unifi-network-mcp
```

Then restart your client.

On Windows, close every client that uses the server first. A running server locks `unifi-mcp-plus.exe`, and `uv sync` stops with "failed to remove file".

The server never changes itself. It downloads the API document for your console's version from `developer.ui.com`, and uses it only if its hash matches the one reviewed in [api-lock.json](apps/network/src/unifi_network_mcp/official_api/api-lock.json). If your console is newer than every known document, the newest one is used.

### For maintainers: when a new version comes out

Everything happens on `main`; no other branch is needed. Start with nothing left to commit.

1. See what is new. This changes nothing:

   ```bash
   git pull
   uv sync --all-packages --all-groups --all-extras
   uv run --no-sync python scripts/update.py --check
   ```

2. Apply it. The script records new API documents, merges the original project's changes, regenerates the tool manifest, runs the tests and prints a report:

   ```bash
   uv run --no-sync python scripts/update.py
   ```

3. If the report lists conflicts, edit those files. Keep the lines marked `unifi-mcp-plus` and take the original project's changes around them. Then `git add` the files and run:

   ```bash
   uv run --no-sync python scripts/update.py --finish
   ```

4. Read the report. Do not go on if it says `NOT known` next to a test suite: those failures are new.

5. The script never commits or pushes. Review and publish the update yourself, with the new version in the message:

   ```bash
   git diff HEAD
   git add -A
   git commit -m "Merge the original project's changes up to network/vX.Y.Z"
   git push
   ```

If you cannot close the clients on Windows, set `UV_PROJECT_ENVIRONMENT` to a folder outside the repository before step 1. The commands then use a separate environment. To use the new version, close the clients and run `uv sync` as above, without that variable.

## Troubleshooting

| Symptom | Fix |
|---|---|
| "The official Network API needs an API key" | Set `UNIFI_NETWORK_API_KEY_FILE`. |
| "No Site Manager API key is configured" | Set `UNIFI_SITEMANAGER_API_KEY_FILE`. The Network API key does not work there. |
| "…server is in read-only mode" | Expected by default. See [Allowing changes](#allowing-changes). |
| "The … API document … changed since it was reviewed" | Ubiquiti edited a published document. Update this server. The other tools keep working. |
| "This console runs Network …, older than…" | The official API tools need Network 9.0.120 or newer. The other tools keep working. |
| Certificate error after replacing or resetting the console | Update `UNIFI_NETWORK_SSL_FINGERPRINT`. |

## Credits and licence

MIT. Copyright (c) 2025 Chris Kirby for the original project, and (c) 2026 aasayag-hash for the changes made here. See [LICENSE](LICENSE) and [UPSTREAM.md](UPSTREAM.md).

UniFi and Ubiquiti are trademarks of Ubiquiti Inc.
