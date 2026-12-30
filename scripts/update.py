#!/usr/bin/env python3
"""Bring this repository up to date. Run it now and then; review; commit.

    uv run python scripts/update.py --check     only report, change nothing
    uv run python scripts/update.py             update on a new branch

Two sources are followed:

* Ubiquiti's API documents (developer.ui.com). New or changed ones are
  recorded in api-lock.json, which is what the server trusts at run time.
* sirkirby/unifi-mcp, the project most of this code was copied from. What
  changed there since our base is merged onto our copy.

It never commits and never pushes. The report says what needs a human look.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "apps/network/src"))

from unifi_network_mcp.official_api import lock  # noqa: E402
from unifi_network_mcp.official_api.spec import Spec  # noqa: E402

UPSTREAM_URL = "https://github.com/sirkirby/unifi-mcp.git"
UPSTREAM_FILE = ROOT / "UPSTREAM.md"
COPIED = [
    "apps/network",
    "apps/sitemanager",
    "packages/unifi-core",
    "packages/unifi-mcp-shared",
    "testsupport",
    "tests/fixtures",
]
# Regenerated afterwards instead of merged.
GENERATED = ["uv.lock", "apps/network/src/unifi_network_mcp/tools_manifest.json"]
# Package folder -> the prefix of its release tags upstream.
VERSIONED = {
    "apps/network": "network",
    "apps/sitemanager": "sitemanager",
    "packages/unifi-core": "core",
    "packages/unifi-mcp-shared": "shared",
}
# (folder, arguments, parallel workers); the largest suite is split in two.
SLOWEST = "tests/test_incident_evidence_view_bounds.py"
SUITES = [
    (".", ["apps/network/tests"], 3),
    (".", ["tests"], 1),
    ("apps/sitemanager", ["tests"], 1),
    ("packages/unifi-core", ["tests/network"], 3),
    ("packages/unifi-core", [SLOWEST], 3),
    ("packages/unifi-core", ["tests", "--ignore=tests/network", f"--ignore={SLOWEST}"], 3),
    ("packages/unifi-mcp-shared", ["tests"], 2),
]


class UpdateError(RuntimeError):
    pass


def run(*args: str, check: bool = True, cwd: Path = ROOT, **kwargs: Any) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(args, cwd=cwd, text=True, encoding="utf-8", capture_output=True, **kwargs)
    if check and result.returncode:
        raise UpdateError(f"{' '.join(args[:3])} failed:\n{result.stderr.strip()[-2000:]}")
    return result


# -- API documents ---------------------------------------------------------


def entry_for(service: str, version: str, raw: bytes) -> tuple[Spec, dict[str, Any]]:
    spec = Spec(service, json.loads(raw))
    operations = spec.operations.values()
    return spec, {
        "url": lock.document_url(service, version),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "reads": sorted(op.id for op in operations if op.is_read),
        "writes": sorted(op.id for op in operations if not op.is_read),
    }


def _shape(spec: Spec, schema: Any) -> Any:
    """*schema* without its reference indirection, one level down."""
    while isinstance(schema, dict) and "$ref" in schema:
        schema = spec.schemas[schema["$ref"].rsplit("/", 1)[-1].replace("~1", "/").replace("~0", "~")]
    return schema if isinstance(schema, dict) else {}


def _compare(old: Spec, a: Any, new: Spec, b: Any, where: str, out: set[str], seen: set[tuple[int, int]]) -> None:
    """Collect what a caller built for *a* would trip over in *b*."""
    a, b = _shape(old, a), _shape(new, b)
    if a is b or (id(a), id(b)) in seen:
        return
    seen.add((id(a), id(b)))
    # A schema without a type says nothing to compare.
    if a.get("type") and b.get("type") and a["type"] != b["type"]:
        out.add(f"{where}: type {a.get('type')} -> {b.get('type')}")
        return
    if gone := set(map(str, a.get("enum") or [])) - set(map(str, b.get("enum") or [])):
        if b.get("enum"):
            out.add(f"{where}: no longer accepts {', '.join(sorted(gone))}")
    # An answer that always carries one more field breaks nobody.
    if not where.startswith("answer") and (required := set(b.get("required") or []) - set(a.get("required") or [])):
        out.add(f"{where}: now requires {', '.join(sorted(required))}")
    old_props, new_props = a.get("properties") or {}, b.get("properties") or {}
    for name, schema in old_props.items():
        if name not in new_props:
            out.add(f"{where}.{name}: removed")
        else:
            _compare(old, schema, new, new_props[name], f"{where}.{name}", out, seen)
    if "items" in a and "items" in b:
        _compare(old, a["items"], new, b["items"], f"{where}[]", out, seen)
    for key in ("allOf", "oneOf", "anyOf"):
        for index, (x, y) in enumerate(zip(a.get(key) or [], b.get(key) or [], strict=False)):
            _compare(old, x, new, y, where if key == "allOf" else f"{where}<{index}>", out, seen)
    old_map = (a.get("discriminator") or {}).get("mapping") or {}
    new_map = (b.get("discriminator") or {}).get("mapping") or {}
    for value, ref in old_map.items():
        if value not in new_map:
            out.add(f"{where}: variant {value} removed")
        else:
            _compare(old, {"$ref": ref}, new, {"$ref": new_map[value]}, f"{where}<{value}>", out, seen)


def _responses(document: dict[str, Any], op: Any) -> Any:
    raw = document["paths"][op.path][op.method.lower()].get("responses") or {}
    answer = next((raw[code] for code in ("200", "201") if code in raw), {})
    return ((answer.get("content") or {}).get("application/json") or {}).get("schema") or {}


def compare_documents(service: str, old_raw: bytes, new_raw: bytes) -> dict[str, Any]:
    """Added and removed operations, and per operation what is no longer compatible."""
    old_doc, new_doc = json.loads(old_raw), json.loads(new_raw)
    old, new = Spec(service, old_doc), Spec(service, new_doc)
    added = [new.operations[name] for name in sorted(set(new.operations) - set(old.operations))]
    incompatible: dict[str, list[str]] = {}
    for name in sorted(set(old.operations) & set(new.operations)):
        a, b = old.operations[name], new.operations[name]
        problems: set[str] = set()
        if (a.method, a.path) != (b.method, b.path):
            problems.add(f"moved from {a.method} {a.path} to {b.method} {b.path}")
        before = {p["name"]: p for p in a.parameters}
        after = {p["name"]: p for p in b.parameters}
        problems.update(f"parameter {p}: removed" for p in before.keys() - after.keys())
        for p, spec in after.items():
            if spec.get("required") and not before.get(p, {}).get("required"):
                problems.add(f"parameter {p}: now required")
            if p in before:
                _compare(old, before[p].get("schema"), new, spec.get("schema"), f"parameter {p}", problems, set())
        if (a.body_schema is None) != (b.body_schema is None):
            problems.add("body: " + ("removed" if b.body_schema is None else "added"))
        elif a.body_schema is not None:
            _compare(old, a.body_schema, new, b.body_schema, "body", problems, set())
        if a.path == b.path and a.method == b.method:
            _compare(old, _responses(old_doc, a), new, _responses(new_doc, b), "answer", problems, set())
        if problems:
            incompatible[name] = sorted(problems)
    return {
        "added_reads": [op.id for op in added if op.is_read],
        "added_writes": [op.id for op in added if not op.is_read],
        "removed": sorted(set(old.operations) - set(new.operations)),
        "incompatible": incompatible,
    }


async def update_documents(lock_path: Path, *, write: bool, full: bool = True) -> list[str]:
    """Record new and changed documents. Returns the report. Any bad document stops everything."""
    recorded = json.loads(lock_path.read_text(encoding="utf-8"))["services"] if lock_path.exists() else {}
    recorded = {service: recorded.get(service, {}) for service in lock.SERVICES}
    published = lock.published_versions((await lock.download(f"{lock.DOCS_ORIGIN}/llms.txt")).decode("utf-8"))
    limit = asyncio.Semaphore(6)

    async def fetch(service: str, version: str) -> tuple[str, str, bytes]:
        async with limit:
            return service, version, await lock.download(lock.document_url(service, version))

    pairs = [(s, v) for s in lock.SERVICES for v in published[s] if full or v not in recorded[s]]
    documents = {(s, v): raw for s, v, raw in await asyncio.gather(*(fetch(s, v) for s, v in pairs))}

    report: list[str] = []
    result: dict[str, dict[str, Any]] = {}
    for service in lock.SERVICES:
        entries = dict(recorded[service])
        newest_before = max(entries, key=lock.version_key, default=None)
        for version in published[service]:
            raw = documents.get((service, version))
            if raw is None:
                continue
            _, entry = entry_for(service, version, raw)
            previous = entries.get(version)
            entries[version] = entry
            if previous is None:
                report.append(f"- **{service} {version}**: new document")
            elif previous["sha256"] != entry["sha256"]:
                changes = [
                    f"{label} {', '.join(names)}"
                    for label, names in (
                        ("adds", sorted(_ids(entry) - _ids(previous))),
                        ("removes", sorted(_ids(previous) - _ids(entry))),
                    )
                    if names
                ]
                report.append(
                    f"- **{service} {version}**: CHANGED without a new version number; "
                    + ("; ".join(changes) or "same operations, different details. Compare it by hand")
                )
        for version in sorted(set(recorded[service]) - set(published[service]), key=lock.version_key):
            report.append(f"- {service} {version}: no longer published (kept for consoles that have it cached)")
        newest = max(entries, key=lock.version_key)
        if newest_before and newest != newest_before:
            old_raw = documents.get((service, newest_before))
            if old_raw and hashlib.sha256(old_raw).hexdigest() == recorded[service][newest_before]["sha256"]:
                diff = compare_documents(service, old_raw, documents[service, newest])
                report += [f"\n### {service} {newest_before} -> {newest}\n", *_diff_lines(diff)]
            else:
                report.append(f"- {service}: {newest_before} could not be compared with {newest}")
        result[service] = {version: entries[version] for version in sorted(entries, key=lock.version_key)}
    if write and result != recorded:
        lock_path.write_text(json.dumps({"services": result}, indent=1) + "\n", encoding="utf-8", newline="\n")
    return report or ["- No changes"]


def _ids(entry: dict[str, Any]) -> set[str]:
    return {*entry["reads"], *entry["writes"]}


def _diff_lines(diff: dict[str, Any]) -> list[str]:
    lines = [
        f"- {label}: {', '.join(diff[key]) or 'none'}"
        for label, key in (
            ("New reads", "added_reads"),
            ("New writes (review)", "added_writes"),
            ("Removed (review)", "removed"),
        )
    ]
    lines.append(f"- Incompatible changes (review): {len(diff['incompatible']) or 'none'}")
    for name, problems in diff["incompatible"].items():
        shown = "; ".join(problems[:6]) + (f"; and {len(problems) - 6} more" if len(problems) > 6 else "")
        lines.append(f"  - `{name}`: {shown}")
    return lines


# -- Copied code -----------------------------------------------------------


def upstream_base(text: str) -> tuple[str, str]:
    tag = re.search(r"Base tag \| `([^`]+)`", text)
    commit = re.search(r"Base commit \| `([0-9a-f]{40})`", text)
    if not tag or not commit:
        raise UpdateError("UPSTREAM.md does not name the base tag and commit.")
    return tag[1], commit[1]


def newest_tag(url: str) -> str:
    listing = run("git", "ls-remote", "--tags", "--refs", url, "refs/tags/network/v*").stdout
    tags = re.findall(r"refs/tags/(network/v\d+\.\d+\.\d+)$", listing, re.M)
    if not tags:
        raise UpdateError("The original project has no network release tags.")
    return max(tags, key=lambda tag: lock.version_key(tag.split("/v")[1]))


def fetch_upstream(url: str, base_commit: str, tag: str) -> str:
    """Bring both ends into this repository's object store; no branch or remote is created."""
    run("git", "fetch", "--no-tags", "--quiet", url, base_commit)
    run("git", "fetch", "--no-tags", "--quiet", url, f"refs/tags/{tag}")
    return run("git", "rev-parse", "FETCH_HEAD^{commit}").stdout.strip()


def merge_upstream(base: str, new: str) -> tuple[bool, list[str]]:
    """Apply upstream's own changes onto our copy. Returns (clean, files with conflicts)."""
    exclude = [f":(exclude){path}" for path in GENERATED]
    patch = subprocess.run(
        ["git", "diff", "--binary", "--full-index", base, new, "--", *COPIED, "pyproject.toml", *exclude],
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout
    if not patch:
        return True, []
    result = subprocess.run(
        ["git", "apply", "--3way", "--whitespace=nowarn", "-"], cwd=ROOT, input=patch, capture_output=True
    )
    conflicts = run("git", "diff", "--name-only", "--diff-filter=U").stdout.split("\n")
    conflicts = [path for path in conflicts if path]
    if result.returncode and not conflicts:
        raise UpdateError(f"The changes could not be applied:\n{result.stderr.decode('utf-8', 'replace')[-2000:]}")
    return not conflicts, conflicts


def set_versions(url: str, commit: str) -> None:
    """Give each copied package the version its upstream release had, marked as ours."""
    run(
        "git",
        "fetch",
        "--no-tags",
        "--quiet",
        url,
        *(f"+refs/tags/{p}/v*:refs/upstream/{p}/v*" for p in VERSIONED.values()),
    )
    for folder, prefix in VERSIONED.items():
        refs = run(
            "git", "for-each-ref", "--merged", commit, "--format=%(refname)", f"refs/upstream/{prefix}/"
        ).stdout.split()
        versions = [ref.rsplit("/v", 1)[1] for ref in refs if re.search(r"/v\d+\.\d+\.\d+$", ref)]
        if not versions:
            continue
        path = ROOT / folder / "pyproject.toml"
        text = path.read_text(encoding="utf-8")
        version = max(versions, key=lock.version_key)
        text = re.sub(r'(?m)^version = "[^"]+"$', f'version = "{version}+plus.1"', text, count=1)
        path.write_text(text, encoding="utf-8", newline="\n")
    for ref in run("git", "for-each-ref", "--format=%(refname)", "refs/upstream/").stdout.split():
        run("git", "update-ref", "-d", ref)


def _stable(name: str) -> str:
    """A test's name as every platform spells it; very long parameters are cut."""
    path, sep, rest = name.partition("::")
    return (path.replace("\\", "/") + sep + rest)[:200]


def run_tests() -> tuple[bool, list[str]]:
    """Every suite at once. Failures already known on this platform are in tests/known_failures.txt."""
    env = {**os.environ, "PYTHONUTF8": "1"}
    # Files, not pipes: a suite whose pipe is full waits until somebody reads it.
    # stderr apart: log lines would otherwise land in the middle of a test name.
    outputs = [(tempfile.TemporaryFile(), tempfile.TemporaryFile()) for _ in SUITES]
    processes = [
        subprocess.Popen(
            [sys.executable, "-m", "pytest", *paths, "-q", "-n", str(workers), "-p", "no:cacheprovider"],
            cwd=ROOT / cwd,
            env=env,
            stdout=out,
            stderr=err,
        )
        for (cwd, paths, workers), (out, err) in zip(SUITES, outputs, strict=True)
    ]
    known_file = ROOT / "tests" / "known_failures.txt"
    lines = known_file.read_text(encoding="utf-8").splitlines() if known_file.exists() else []
    known = {line for line in lines if line and not line.startswith("#")}
    ok, report = True, []
    for (cwd, paths, _), process, streams in zip(SUITES, processes, outputs, strict=True):
        process.wait()
        texts = []
        for stream in streams:
            with stream:
                stream.seek(0)
                texts.append(stream.read().decode("utf-8", "replace").replace("\r\n", "\n"))
        output = texts[0] if texts[0].strip() else texts[1]
        failed = {f"{cwd}: {_stable(name)}" for name in re.findall(r"^(?:FAILED|ERROR) (.+?)(?: - .*)?$", output, re.M)}
        new = sorted(failed - known)
        summary = output.strip().splitlines()[-1] if output.strip() else "no output"
        report.append(f"- {cwd} {paths[0]}: {summary}" + (f"; {len(new)} NOT known" if new else ""))
        report += [f"  - {name}" for name in new]
        # 0: all passed, 1: some failed. Anything else means the suite itself did not run.
        ok = ok and not new and process.returncode in (0, 1)
    return ok, report


# -- Command ---------------------------------------------------------------


def update_code(args: argparse.Namespace, report: list[str]) -> bool:
    """Returns False when conflicts stop the update."""
    text = UPSTREAM_FILE.read_text(encoding="utf-8")
    base_tag, base_commit = upstream_base(text)
    tag = args.upstream_tag or newest_tag(args.upstream_url)
    if tag == base_tag:
        report.append(f"- Already at {tag}")
        return True
    if args.check:
        report.append(f"- {base_tag} -> {tag} is available")
        return True
    commit = fetch_upstream(args.upstream_url, base_commit, tag)
    subjects = run("git", "log", "--no-merges", "--format=%s", f"{base_commit}..{commit}", "--", *COPIED).stdout
    clean, conflicts = merge_upstream(base_commit, commit)
    text = text.replace(f"`{base_tag}`", f"`{tag}`").replace(f"`{base_commit}`", f"`{commit}`")
    UPSTREAM_FILE.write_text(text, encoding="utf-8", newline="\n")
    report.append(f"- {base_tag} -> {tag}\n\n<details><summary>Changes brought in</summary>\n")
    report += [f"- {subject}" for subject in subjects.splitlines()]
    report.append("\n</details>")
    if not clean:
        report.append("\n**Conflicts to resolve by hand, then run this again with --finish:**\n")
        report += [f"- {path}" for path in conflicts]
    return clean


def finish(args: argparse.Namespace, report: list[str]) -> bool:
    _, commit = upstream_base(UPSTREAM_FILE.read_text(encoding="utf-8"))
    set_versions(args.upstream_url, commit)
    run("uv", "lock")
    run("uv", "sync", "--all-packages", "--all-groups", "--all-extras", "--inexact")
    run(sys.executable, "apps/network/scripts/generate_tool_manifest.py")
    if args.skip_tests:
        report.append("\n## Tests\n\n- Skipped")
        return True
    ok, lines = run_tests()
    report += ["\n## Tests\n", *lines]
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="only report; change nothing")
    parser.add_argument("--api-only", action="store_true", help="only Ubiquiti's API documents")
    parser.add_argument("--finish", action="store_true", help="after resolving conflicts: regenerate and test")
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument("--upstream-tag", help="merge this release instead of the newest, e.g. network/v0.60.1")
    parser.add_argument("--upstream-url", default=UPSTREAM_URL, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    report = ["# Update report"]
    ok = True
    try:
        if args.finish:
            if run("git", "diff", "--name-only", "--diff-filter=U").stdout.strip():
                raise UpdateError("There are still unresolved conflicts (git add each file once it is resolved).")
            ok = finish(args, report)
        else:
            if not args.check:
                if run("git", "status", "--porcelain").stdout.strip():
                    raise UpdateError("Commit or stash your changes first.")
                run("git", "switch", "-c", f"update/{datetime.datetime.now():%Y-%m-%d-%H%M}")
            report.append("\n## Ubiquiti's API documents\n")
            report += asyncio.run(update_documents(lock.LOCK_PATH, write=not args.check))
            if not args.api_only:
                report.append("\n## Copied code\n")
                ok = update_code(args, report)
            if ok and not args.check:
                ok = finish(args, report)
    except (UpdateError, lock.LockError, ValueError) as exc:
        print("\n".join(report))
        print(f"\nStopped: {exc}", file=sys.stderr)
        return 2
    print("\n".join(report))
    if not args.check:
        print("\nNothing was committed. Review with: git status && git diff HEAD")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
