"""Against the documents Ubiquiti publishes today. Needs the network:

UNIFI_MCP_ONLINE_TESTS=1 uv run pytest tests/test_real_documents.py
"""

import asyncio
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import update  # noqa: E402
from unifi_network_mcp.official_api import lock  # noqa: E402

pytestmark = pytest.mark.skipif(not os.environ.get("UNIFI_MCP_ONLINE_TESTS"), reason="needs developer.ui.com")


def load(service, version, tmp_path, monkeypatch):
    monkeypatch.setenv("UNIFI_MCP_PLUS_CACHE_DIR", str(tmp_path))
    return asyncio.run(lock.load_spec(service, version, lock.load_lock()[service][version]))


def test_every_operation_is_found_and_described(tmp_path, monkeypatch):
    for service, version, count in (("network", "11.1.69", 79), ("site-manager", "1.0.0", 10)):
        spec = load(service, version, tmp_path, monkeypatch)
        assert len(spec.search()) == len(spec.operations) == count
        for op in spec.operations.values():
            assert op in spec.search(op.summary)
            spec.describe(op)
    assert len(spec.excluded) == 5


def test_two_real_versions_compare():
    async def both():
        return [await lock.download(lock.document_url("network", v)) for v in ("10.1.84", "11.1.69")]

    result = update.compare_documents("network", *asyncio.run(both()))
    assert (len(result["added_reads"]), len(result["added_writes"]), result["removed"]) == (8, 4, [])
