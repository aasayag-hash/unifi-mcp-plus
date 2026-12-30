"""scripts/update.py, offline: document comparison, the lock, and merging the original project."""

import asyncio
import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import update  # noqa: E402
from unifi_network_mcp.official_api import lock  # noqa: E402

BASE = {
    "openapi": "3.1.0",
    "info": {"title": "t", "version": "1.0.0"},
    "paths": {
        "/v1/things": {
            "get": {
                "operationId": "list",
                "parameters": [{"in": "query", "name": "limit", "schema": {"type": "integer"}}],
            },
            "post": {
                "operationId": "create",
                "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/T"}}}},
            },
        },
    },
    "components": {
        "schemas": {
            "T": {"type": "object", "required": ["a"], "properties": {"a": {"type": "string"}, "b": {"type": "string"}}}
        }
    },
}


def raw(document):
    return json.dumps(document).encode()


def diff(change):
    new = copy.deepcopy(BASE)
    change(new)
    return update.compare_documents("network", raw(BASE), raw(new))


def test_added_and_removed_operations():
    def change(doc):
        doc["paths"]["/v1/new"] = {"get": {"operationId": "read"}, "delete": {"operationId": "erase"}}
        del doc["paths"]["/v1/things"]["post"]

    result = diff(change)
    assert (result["added_reads"], result["added_writes"], result["removed"]) == (["read"], ["erase"], ["create"])


@pytest.mark.parametrize(
    ("change", "words"),
    [
        (lambda d: d["components"]["schemas"]["T"]["required"].append("b"), "now requires b"),
        (lambda d: d["components"]["schemas"]["T"]["properties"].pop("b"), "b: removed"),
        (lambda d: d["components"]["schemas"]["T"]["properties"].update(b={"type": "integer"}), "string -> integer"),
        (
            lambda d: d["paths"]["/v1/things"]["get"]["parameters"].append(
                {"in": "query", "name": "q", "required": True}
            ),
            "q: now required",
        ),
    ],
)
def test_incompatible_changes_are_named(change, words):
    assert words in str(diff(change)["incompatible"])


def test_an_optional_addition_is_compatible():
    result = diff(lambda d: d["components"]["schemas"]["T"]["properties"].update(c={"type": "string"}))
    assert result["incompatible"] == {}


@pytest.fixture
def site(monkeypatch):
    """developer.ui.com, simulated."""
    pages = {"network": {"1.0.0": raw(BASE)}, "site-manager": {"1.0.0": raw(BASE)}}

    async def download(url):
        if pages is None or "down" in pages:
            raise lock.LockError("offline")
        if url.endswith("llms.txt"):
            return "\n".join(f"{lock.DOCS_ORIGIN}/{s}/v{v}/llms.txt" for s in pages for v in pages[s]).encode()
        _, _, _, service, version, _ = url.split("/")
        return pages[service][version[1:]]

    monkeypatch.setattr(lock, "download", download)
    return pages


def test_a_document_changed_without_a_new_version_is_reported(site, tmp_path):
    path = tmp_path / "lock.json"
    asyncio.run(update.update_documents(path, write=True))
    changed = copy.deepcopy(BASE)
    changed["paths"]["/v1/extra"] = {"get": {"operationId": "extra"}}
    site["site-manager"]["1.0.0"] = raw(changed)
    before = path.read_bytes()
    report = "\n".join(asyncio.run(update.update_documents(path, write=False)))
    assert "CHANGED without a new version number; adds extra" in report
    assert path.read_bytes() == before, "--check must not write"
    asyncio.run(update.update_documents(path, write=True))
    assert asyncio.run(update.update_documents(path, write=True)) == ["- No changes"]


@pytest.mark.parametrize("bad", [b"<html>", b"{}", b'{"openapi": "3.0.0", "info": {}, "paths": {}}'])
def test_a_corrupt_document_changes_nothing(site, tmp_path, bad):
    path = tmp_path / "lock.json"
    asyncio.run(update.update_documents(path, write=True))
    before = path.read_bytes()
    site["network"]["1.0.1"] = bad
    with pytest.raises(ValueError):
        asyncio.run(update.update_documents(path, write=True))
    assert path.read_bytes() == before


def test_offline_changes_nothing(site, tmp_path):
    site["down"] = True
    with pytest.raises(lock.LockError):
        asyncio.run(update.update_documents(tmp_path / "lock.json", write=True))
    assert not (tmp_path / "lock.json").exists()


# -- merging ---------------------------------------------------------------


def git(cwd, *args):
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "core.autocrlf=false"]
    return subprocess.run(["git", *identity, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repositories(tmp_path, monkeypatch):
    """The original project with two releases, and a copy of the first one with a change of ours."""
    original, ours = tmp_path / "original", tmp_path / "ours"
    file = "apps/network/a.txt"
    lines = [f"line {n}" for n in range(20)]

    def write(root, content):
        (root / file).parent.mkdir(parents=True, exist_ok=True)
        (root / file).write_text("\n".join(content) + "\n", encoding="utf-8", newline="\n")

    for root in (original, ours):
        root.mkdir()
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "core.autocrlf", "false")
        write(root, lines)
    git(original, "add", "-A")
    git(original, "commit", "-qm", "one")
    git(original, "tag", "network/v1.0.0")
    base = git(original, "rev-parse", "HEAD")
    write(original, ["upstream fix", *lines[1:]])
    git(original, "commit", "-qam", "fix the first line")
    git(original, "tag", "network/v1.1.0")

    def commit_ours(content):
        write(ours, content)
        git(ours, "add", "-A")
        git(ours, "commit", "-qm", "ours")

    monkeypatch.setattr(update, "ROOT", ours)
    monkeypatch.setattr(update.run, "__kwdefaults__", {**update.run.__kwdefaults__, "cwd": ours})
    return original.as_uri(), base, commit_ours, ours / file, lines


def test_upstream_changes_merge_with_ours(repositories):
    url, base, commit_ours, file, lines = repositories
    commit_ours([*lines[:-1], "our change"])
    assert update.newest_tag(url) == "network/v1.1.0"
    new = update.fetch_upstream(url, base, "network/v1.1.0")
    assert update.merge_upstream(base, new) == (True, [])
    text = file.read_text(encoding="utf-8")
    assert "upstream fix" in text and "our change" in text


def test_a_conflict_is_listed_and_left_for_a_human(repositories):
    url, base, commit_ours, file, lines = repositories
    commit_ours(["our own fix", *lines[1:]])
    new = update.fetch_upstream(url, base, "network/v1.1.0")
    assert update.merge_upstream(base, new) == (False, ["apps/network/a.txt"])
    assert "<<<<<<<" in file.read_text(encoding="utf-8")
