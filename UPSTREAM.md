# Upstream

This repository derives from [sirkirby/unifi-mcp](https://github.com/sirkirby/unifi-mcp) (MIT, Copyright (c) 2025 Chris Kirby).

| | |
|---|---|
| Base tag | `network/v0.58.0` |
| Base commit | `7e86e50b14ff381541f9b2810e06282eb10ef34e` |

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
