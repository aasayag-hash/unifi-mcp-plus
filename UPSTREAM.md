# Upstream

This repository derives from [sirkirby/unifi-mcp](https://github.com/sirkirby/unifi-mcp) (MIT, Copyright (c) 2025 Chris Kirby).

| | |
|---|---|
| Base tag | `network/v0.64.2` |
| Base commit | `7db1c81f33f9aa29304ccce82a1a3235c27a8747` |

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
