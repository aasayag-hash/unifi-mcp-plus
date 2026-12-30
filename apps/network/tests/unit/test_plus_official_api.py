"""unifi-mcp-plus: official API documents, the lock, the client and the generic tools."""

import datetime
import hashlib
import importlib.util
import json
import ssl
from types import SimpleNamespace

import pytest
from aiohttp import web as aioweb
from aiohttp.test_utils import TestServer

from unifi_core.auth import UniFiAuth
from unifi_core.exceptions import UniFiAuthError, UniFiConnectionError, UniFiOperationError, UniFiRateLimitError
from unifi_network_mcp import plus_main
from unifi_network_mcp.official_api import client, lock
from unifi_network_mcp.official_api.service import official_api
from unifi_network_mcp.official_api.spec import OperationInputError, Spec, SpecError

SITE = "88f7af54-98f8-306a-a1c7-c9349722b1f6"
BASE = "/proxy/network/integration"


def operation(op_id, **extra):
    return {"operationId": op_id, "summary": op_id, "tags": ["DNS Policies"], "responses": {}, **extra}


def document():
    item = "/v1/sites/{siteId}/dns/policies/{policyId}"
    body = {"required": True, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Policy"}}}}
    return {
        "openapi": "3.1.0",
        "info": {"title": "t", "version": "11.1.65"},
        "servers": [{"url": "https://evil.example"}],
        "paths": {
            "/v1/info": {"get": operation("getInfo")},
            "/v1/sites/{siteId}/dns/policies": {
                "get": operation(
                    "listPolicies",
                    parameters=[
                        {"in": "path", "name": "siteId", "required": True, "schema": {"type": "string"}},
                        {"in": "query", "name": "limit", "schema": {"type": "integer", "maximum": 200}},
                    ],
                ),
                "post": operation("createPolicy", requestBody=body),
            },
            item: {
                "get": operation("getPolicy"),
                "put": operation("updatePolicy", requestBody=body),
                "delete": operation("deletePolicy"),
            },
            "/v1/connector/consoles/{id}/*path": {"get": operation("ConnectorGet")},
        },
        "components": {
            "schemas": {
                "Policy": {
                    "type": "object",
                    "required": ["type"],
                    "properties": {"type": {"type": "string"}},
                    "discriminator": {"propertyName": "type", "mapping": {"A": "#/components/schemas/APolicy"}},
                },
                "APolicy": {
                    "allOf": [
                        {"$ref": "#/components/schemas/Policy"},
                        {"type": "object", "required": ["ip"], "properties": {"ip": {"type": "string"}}},
                    ]
                },
            }
        },
    }


@pytest.fixture
def spec():
    return Spec("network", document())


# -- documents -------------------------------------------------------------


def test_wildcard_routes_are_never_offered(spec):
    assert spec.excluded == ["ConnectorGet"]
    assert "ConnectorGet" not in spec.operations


@pytest.mark.parametrize("path", ["/v1/../admin", "https://evil.example/v1/x", "/v1/a?b=c", "//evil.example/v1"])
def test_a_document_with_an_unexpected_path_is_refused(path):
    doc = document()
    doc["paths"][path] = {"get": operation("bad")}
    with pytest.raises(SpecError):
        Spec("network", doc)


def test_only_get_and_the_reviewed_query_are_reads(spec):
    assert {op.id for op in spec.operations.values() if op.is_read} == {"getInfo", "listPolicies", "getPolicy"}


def test_describe_carries_the_variants_of_a_body(spec):
    body = spec.describe(spec.operations["createPolicy"])["body"]
    assert set(body["definitions"]) == {"Policy", "APolicy"}


@pytest.mark.parametrize("value", ["a/b", "..", "a%2fb", "a?b", "", "a b"])
def test_an_identifier_cannot_reach_another_path(spec, value):
    with pytest.raises(OperationInputError):
        spec.build(spec.operations["getPolicy"], {"siteId": SITE, "policyId": value})


@pytest.mark.parametrize("params", [{"siteId": SITE, "limit": 500}, {"siteId": SITE, "nope": 1}, {}])
def test_parameters_are_checked_before_sending(spec, params):
    with pytest.raises(OperationInputError):
        spec.build(spec.operations["listPolicies"], params)


def test_body_problems_follow_the_chosen_variant(spec):
    op = spec.operations["createPolicy"]
    assert spec.body_problems(op, {"type": "A", "ip": "192.0.2.5"}) == []
    assert any("ip" in p for p in spec.body_problems(op, {"type": "A"}))
    assert any("not one of" in p for p in spec.body_problems(op, {"type": "Z"}))


# -- lock ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("running", "chosen"), [("11.1.65", "11.1.65"), ("11.1.67", "11.1.65"), ("12.0.1", "11.1.69"), (None, "11.1.69")]
)
def test_the_document_is_never_newer_than_the_console(running, chosen):
    assert lock.choose_version(["9.0.120", "11.1.69", "10.1.84", "11.1.65"], running) == chosen


def test_a_console_older_than_every_document_is_told_so():
    with pytest.raises(lock.LockError, match="older"):
        lock.choose_version(["9.0.120"], "8.6.9")


def entry(raw, reads=("getInfo", "getPolicy", "listPolicies"), writes=("createPolicy", "updatePolicy", "deletePolicy")):
    return {"sha256": hashlib.sha256(raw).hexdigest(), "reads": list(reads), "writes": list(writes)}


@pytest.fixture
def published(monkeypatch, tmp_path):
    raw = json.dumps(document()).encode()
    state = SimpleNamespace(raw=raw, downloads=0)

    async def download(url):
        state.downloads += 1
        if state.raw is None:
            raise lock.LockError("offline")
        return state.raw

    monkeypatch.setattr(lock, "download", download)
    monkeypatch.setenv("UNIFI_MCP_PLUS_CACHE_DIR", str(tmp_path))
    return state


async def test_a_document_is_downloaded_once_then_works_offline(published):
    recorded = entry(published.raw)
    await lock.load_spec("network", "11.1.65", recorded)
    published.raw = None
    assert "getInfo" in (await lock.load_spec("network", "11.1.65", recorded)).operations
    assert published.downloads == 1


async def test_a_document_changed_since_review_is_refused(published):
    recorded = entry(published.raw)
    published.raw += b" "
    with pytest.raises(lock.LockError, match="changed since it was reviewed"):
        await lock.load_spec("network", "11.1.65", recorded)


async def test_a_tampered_cache_is_replaced(published, tmp_path):
    recorded = entry(published.raw)
    await lock.load_spec("network", "11.1.65", recorded)
    next(tmp_path.iterdir()).write_bytes(b"{}")
    assert (await lock.load_spec("network", "11.1.65", recorded)).operations
    assert published.downloads == 2


async def test_operations_nobody_reviewed_are_not_offered(published):
    recorded = entry(published.raw, writes=("createPolicy",))
    assert "deletePolicy" not in (await lock.load_spec("network", "11.1.65", recorded)).operations


def test_the_shipped_lock_is_complete():
    recorded = lock.load_lock()
    for service in lock.SERVICES:
        for version, item in recorded[service].items():
            assert item["url"] == lock.document_url(service, version)
            assert len(item["sha256"]) == 64 and item["reads"]
    assert recorded["site-manager"]["1.0.0"]["writes"] == []


# -- client ----------------------------------------------------------------


class Console:
    """A console on loopback, over HTTPS, answering what each test tells it to."""

    def __init__(self):
        self.answers = {}
        self.requests = []
        self.server = None

    def on(self, method, path, *answers):
        """Each answer is (status, JSON or None, headers); the last one repeats. None drops the connection."""
        self.answers[method, path] = list(answers)

    async def handle(self, request):
        body = await request.read()
        assert request.headers["X-API-Key"] == "secret-key"
        self.requests.append((request.method, request.path_qs, json.loads(body) if body else None))
        queue = self.answers.get((request.method, request.path), [(404, {"message": "no such route"}, {})])
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if answer is None:
            request.transport.abort()
            return aioweb.Response()
        status, payload, headers = answer
        return aioweb.Response(
            status=status, body=b"" if payload is None else json.dumps(payload).encode(), headers=headers
        )

    def connection(self, key="secret-key"):
        return SimpleNamespace(
            host="127.0.0.1",
            port=self.server.port,
            ssl=False,
            tls_env_prefix="NETWORK",
            site="default",
            unifi_auth=UniFiAuth(api_key=key),
        )

    def writes(self):
        return [request for request in self.requests if request[0] != "GET"]


@pytest.fixture(scope="session")
def tls(tmp_path_factory):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "console.example")])
    now = datetime.datetime.now(datetime.UTC)
    builder = x509.CertificateBuilder(issuer_name=name, subject_name=name, public_key=key.public_key())
    builder = builder.serial_number(1).not_valid_before(now - datetime.timedelta(days=1))
    certificate = builder.not_valid_after(now + datetime.timedelta(days=1)).sign(key, hashes.SHA256())
    path = tmp_path_factory.mktemp("tls") / "pair.pem"
    path.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        + certificate.public_bytes(serialization.Encoding.PEM)
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(path)
    return context


@pytest.fixture
async def console(tls):
    fake = Console()
    app = aioweb.Application()
    app.router.add_route("*", "/{path:.*}", fake.handle)
    fake.server = TestServer(app, host="127.0.0.1", scheme="https")
    await fake.server.start_server(ssl=tls)
    yield fake
    await fake.server.close()


async def test_without_a_key_nothing_is_sent(console):
    with pytest.raises(UniFiAuthError, match="UNIFI_NETWORK_API_KEY"):
        await client.request(console.connection(None), "GET", "/v1/info")
    assert not console.requests


async def test_reads_wait_out_a_rate_limit(console):
    console.on("GET", f"{BASE}/v1/info", (429, None, {"Retry-After": "0"}), (200, {"ok": 1}, {}))
    assert await client.request(console.connection(), "GET", "/v1/info", retry=True) == {"ok": 1}


async def test_writes_are_sent_exactly_once(console):
    console.on("POST", f"{BASE}/v1/x", (429, None, {"Retry-After": "0"}))
    with pytest.raises(UniFiRateLimitError):
        await client.request(console.connection(), "POST", "/v1/x", body={"a": 1})
    assert console.requests == [("POST", f"{BASE}/v1/x", {"a": 1})]


async def test_a_write_cut_off_says_it_may_have_been_applied(console):
    console.on("POST", f"{BASE}/v1/x", None)
    with pytest.raises(UniFiConnectionError, match="may or may not"):
        await client.request(console.connection(), "POST", "/v1/x", body={})
    assert len(console.requests) == 1


async def test_a_redirect_is_not_followed(console):
    console.on("GET", f"{BASE}/v1/x", (302, None, {"Location": f"{BASE}/v1/other"}))
    with pytest.raises(UniFiOperationError, match="302"):
        await client.request(console.connection(), "GET", "/v1/x")
    assert len(console.requests) == 1


async def test_errors_quote_the_api_reason_and_empty_answers_are_fine(console):
    console.on("GET", f"{BASE}/v1/x", (400, {"code": "api.bad", "message": "Nope"}, {}))
    console.on("DELETE", f"{BASE}/v1/x", (200, None, {}))
    with pytest.raises(UniFiOperationError, match="api.bad - Nope"):
        await client.request(console.connection(), "GET", "/v1/x")
    assert await client.request(console.connection(), "DELETE", "/v1/x") is None


# -- tools -----------------------------------------------------------------


@pytest.fixture
def tools(monkeypatch, published, console):
    """The real registered tools, against a simulated console."""
    import unifi_network_mcp.main  # noqa: F401  (installs the permission system before the tools register)
    from unifi_network_mcp.runtime import server
    from unifi_network_mcp.tools import official_api as read_tools

    # conftest imports the tool modules before main, which leaves a placeholder. Register the real one from
    # a separate copy, so that the module other tests share stays as it was.
    server.remove_tool("unifi_official_write")
    spec = importlib.util.find_spec("unifi_network_mcp.tools.official_write")
    write_tools = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(write_tools)

    for name in ("UNIFI_READ_ONLY", "UNIFI_NETWORK_READ_ONLY", "UNIFI_NETWORK_TOOL_PERMISSION_MODE"):
        monkeypatch.delenv(name, raising=False)
    connection = console.connection()
    monkeypatch.setattr(read_tools, "connection_manager", connection)
    monkeypatch.setattr(write_tools, "connection_manager", connection)

    async def site_id():
        return SITE

    monkeypatch.setattr(read_tools, "firewall_manager", SimpleNamespace(_get_integration_site_id=site_id))
    monkeypatch.setattr(official_api, "_lock_data", {"network": {"11.1.65": entry(published.raw)}, "site-manager": {}})
    monkeypatch.setattr(official_api, "_specs", {})
    monkeypatch.setattr(official_api, "_versions", {})

    async def call(name, **arguments):
        result = await server.call_tool(name, arguments)
        content = getattr(result, "structured_content", None) or json.loads(result.content[0].text)
        return content

    console.on("GET", f"{BASE}/v1/info", (200, {"applicationVersion": "11.1.65"}, {}))
    return SimpleNamespace(call=call, console=console)


POLICY = {"type": "A", "ip": "192.0.2.5"}


async def test_read_fills_in_the_site_and_reports_more_pages(tools):
    page = {"offset": 0, "totalCount": 3, "data": [{"id": "x"}]}
    tools.console.on("GET", f"{BASE}/v1/sites/{SITE}/dns/policies", (200, page, {}))
    out = await tools.call("unifi_official_get", operation="listPolicies", params={"limit": 1})
    assert out["success"] and out["has_more"] and out["next_offset"] == 1
    assert tools.console.requests[-1][1].endswith("?limit=1")


async def test_the_read_tool_refuses_a_write(tools):
    out = await tools.call("unifi_official_get", operation="deletePolicy", params={"policyId": "p"})
    assert not out["success"] and not tools.console.writes()


async def test_write_needs_its_own_preview(tools):
    out = await tools.call("unifi_official_write", operation="createPolicy", body=POLICY, confirm=True)
    assert out["refused"] == "preview_required" and not tools.console.writes()


async def test_write_runs_once_with_its_token_and_only_for_what_was_previewed(tools):
    tools.console.on("POST", f"{BASE}/v1/sites/{SITE}/dns/policies", (201, {"id": "new"}, {}))
    preview = await tools.call("unifi_official_write", operation="createPolicy", body=POLICY)
    assert preview["requires_confirmation"] and not tools.console.writes()

    changed = {**POLICY, "ip": "192.0.2.6"}
    token = preview["preview_token"]
    other = await tools.call(
        "unifi_official_write", operation="createPolicy", body=changed, confirm=True, preview_token=token
    )
    assert other["refused"] and not tools.console.writes()

    preview = await tools.call("unifi_official_write", operation="createPolicy", body=POLICY)
    token = preview["preview_token"]
    arguments = dict(operation="createPolicy", body=POLICY, confirm=True, preview_token=token)
    assert (await tools.call("unifi_official_write", **arguments))["data"] == {"id": "new"}
    assert (await tools.call("unifi_official_write", **arguments))["refused"]
    assert tools.console.writes() == [("POST", f"{BASE}/v1/sites/{SITE}/dns/policies", POLICY)]


async def test_an_expired_token_is_refused(tools, monkeypatch):
    import unifi_mcp_shared.preview_token as preview_token

    preview = await tools.call("unifi_official_write", operation="createPolicy", body=POLICY)
    redeem = preview_token.PreviewTokenStore.redeem

    def much_later(self, token, digest):
        monkeypatch.setattr(self, "_clock", lambda: preview_token.time.monotonic() + 100_000)
        return redeem(self, token, digest)

    monkeypatch.setattr(preview_token.PreviewTokenStore, "redeem", much_later)
    out = await tools.call(
        "unifi_official_write",
        operation="createPolicy",
        body=POLICY,
        confirm=True,
        preview_token=preview["preview_token"],
    )
    assert out["refused"] and not tools.console.writes()


async def test_update_preview_shows_the_current_state(tools):
    current = {"id": "p", "ip": "192.0.2.1"}
    tools.console.on("GET", f"{BASE}/v1/sites/{SITE}/dns/policies/p", (200, current, {}))
    out = await tools.call("unifi_official_write", operation="updatePolicy", params={"policyId": "p"}, body=POLICY)
    assert out["preview"]["current"]["ip"] == "192.0.2.1"
    assert any("replaces" in warning for warning in out["warnings"])


async def test_bypass_mode_does_not_skip_the_preview(tools, monkeypatch):
    monkeypatch.setenv("UNIFI_NETWORK_TOOL_PERMISSION_MODE", "bypass")
    out = await tools.call("unifi_official_write", operation="createPolicy", body=POLICY)
    assert out["requires_confirmation"] and not tools.console.writes()


@pytest.mark.parametrize(
    "variable",
    [
        "UNIFI_POLICY_NETWORK_OFFICIAL_API_CREATE",
        "UNIFI_POLICY_NETWORK_DNS_CREATE",
        "UNIFI_POLICY_NETWORK_CREATE",
        "UNIFI_POLICY_CREATE",
    ],
)
async def test_a_closed_gate_also_closes_the_official_route(tools, monkeypatch, variable):
    monkeypatch.setenv(variable, "false")
    out = await tools.call("unifi_official_write", operation="createPolicy", body=POLICY)
    assert not out["success"] and "policy" in out["error"]


async def test_redacted_values_are_never_written_back(tools):
    with pytest.raises(Exception, match="redaction marker"):
        await tools.call(
            "unifi_official_write", operation="createPolicy", body={**POLICY, "passphrase": "***REDACTED***"}
        )
    assert not tools.console.requests


# -- read-only by default --------------------------------------------------


@pytest.mark.parametrize(
    ("given", "expected"),
    [({}, True), ({"UNIFI_READ_ONLY": "false"}, False), ({"UNIFI_NETWORK_READ_ONLY": "false"}, False)],
)
def test_read_only_unless_the_operator_says_otherwise(monkeypatch, given, expected):
    from unifi_core.policy_gate import resolve_read_only

    # Set first, so that whatever the function sets is undone too.
    for name in ("UNIFI_READ_ONLY", "UNIFI_NETWORK_READ_ONLY"):
        monkeypatch.setenv(name, "")
    for name, value in given.items():
        monkeypatch.setenv(name, value)
    assert plus_main.apply_read_only_default() is expected
    assert resolve_read_only("network") is expected


async def test_read_only_refuses_every_write_tool_before_any_request(tools, monkeypatch):
    from unifi_core.policy_gate import PolicyGateChecker
    from unifi_network_mcp.categories import NETWORK_CATEGORY_MAP

    monkeypatch.setenv("UNIFI_NETWORK_READ_ONLY", "true")
    out = await tools.call("unifi_official_write", operation="createPolicy", body=POLICY)
    assert not out["success"] and "read-only" in out["error"] and not tools.console.writes()

    from pathlib import Path

    import unifi_network_mcp

    manifest = json.loads((Path(unifi_network_mcp.__file__).parent / "tools_manifest.json").read_text("utf-8"))
    checker = PolicyGateChecker("network", NETWORK_CATEGORY_MAP)
    gated = [t for t in manifest["tools"] if t.get("permission_action") not in (None, "read")]
    assert len(gated) > 100
    assert not any(checker.check(t["permission_category"], t["permission_action"]) for t in gated)


async def test_site_manager_tools_answer_without_a_key(monkeypatch):
    import unifi_network_mcp.tools.sitemanager  # noqa: F401
    from unifi_network_mcp.runtime import server

    result = await server.call_tool("sitemanager_list_hosts", {})
    content = getattr(result, "structured_content", None) or json.loads(result.content[0].text)
    assert not content["success"] and "UNIFI_SITEMANAGER_API_KEY" in content["error"]


@pytest.mark.parametrize("schemas", [False, True])
def test_the_index_only_names_run_tools_this_server_has(schemas):
    from unifi_network_mcp.tool_index import get_tool_index

    index = {tool["name"]: tool.get("run_with") for tool in get_tool_index(include_schemas=schemas)["tools"]}
    assert index["sitemanager_list_hosts"] == "unifi_read"
    assert set(index.values()) <= {None, "unifi_read", "unifi_change", "unifi_disrupt"}
