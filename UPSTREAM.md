# Upstream

This repository derives from [sirkirby/unifi-mcp](https://github.com/sirkirby/unifi-mcp) (MIT, Copyright (c) 2025 Chris Kirby).

| | |
|---|---|
| Base tag | `network/v0.64.1` |
| Base commit | `d47402883c9a7fb71c2f2e3dec1a871760ad3a79` |

Copied paths:

- `apps/network`
- `apps/sitemanager`
- `packages/unifi-core`
- `packages/unifi-mcp-shared`
- `testsupport`, `tests/fixtures`
- `pyproject.toml`, `uv.lock`, `.python-version`, `.gitignore`, `.gitattributes`, `LICENSE`

The first commit of this repository is that copy, unmodified. To see everything changed since:

```bash
git diff "$(git rev-list --max-parents=0 HEAD)" HEAD
```
