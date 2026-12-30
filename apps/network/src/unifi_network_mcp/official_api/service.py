"""The official APIs as this running server sees them.

For Network, the document follows the version each console runs. Site Manager
has one document, the newest recorded one.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Mapping

from unifi_core.exceptions import UniFiError
from unifi_core.policy_gate import PolicyGateChecker
from unifi_network_mcp.official_api import client, lock
from unifi_network_mcp.official_api.spec import Operation, OperationInputError, Spec

NETWORK = "network"
SITE_MANAGER = "site-manager"

_VERSION_TTL_SECONDS = 600.0
_ACTIONS = {"POST": "create", "PUT": "update", "PATCH": "update", "DELETE": "delete"}
# Policy category that already guards the same resources in the other tools, by API tag.
_TAG_CATEGORIES = {
    "Access Control (ACL Rules)": ("acl",),
    "Clients": ("client",),
    "DNS Policies": ("dns",),
    "Firewall": ("firewall",),
    "Hotspot": ("voucher", "guest"),
    "Networks": ("network",),
    "Switching": ("switch",),
    "Traffic Matching Lists": ("firewall",),
    "UniFi Devices": ("device",),
    "WiFi Broadcasts": ("wlan",),
}


def policy_action(op: Operation) -> str:
    # An action endpoint (reboot, block, authorize) changes something that exists.
    return "update" if op.path.endswith("/actions") else _ACTIONS[op.method]


def policy_denial(checker: PolicyGateChecker, op: Operation) -> str | None:
    """Why the operator's policy forbids *op*, or None.

    A gate the operator closed on, say, firewall policies must also hold for
    the official endpoint that changes the same policies.
    """
    action = policy_action(op)
    for category in ("official_api", *_TAG_CATEGORIES.get(op.tag, ())):
        if not checker.check(category, action):
            return checker.denial_message(category, action)
    return None


class OfficialApi:
    def __init__(self) -> None:
        self._lock_data: dict[str, dict[str, Any]] | None = None
        self._specs: dict[tuple[str, str], Spec] = {}
        self._loading = asyncio.Lock()
        self._versions: dict[tuple[str, Any], tuple[float, str]] = {}

    @property
    def recorded(self) -> dict[str, dict[str, Any]]:
        if self._lock_data is None:
            self._lock_data = lock.load_lock()
        return self._lock_data

    async def console_version(self, connection: Any) -> str:
        """The Network application version, as the official API itself reports it."""
        key = (str(connection.host), connection.port)
        cached = self._versions.get(key)
        if cached and time.monotonic() - cached[0] < _VERSION_TTL_SECONDS:
            return cached[1]
        info = await client.request(connection, "GET", "/v1/info", retry=True)
        version = info.get("applicationVersion") if isinstance(info, dict) else None
        if not isinstance(version, str) or not re.match(r"\d+\.\d+", version):
            raise lock.LockError("The console did not report its Network version.")
        self._versions[key] = (time.monotonic(), version)
        return version

    async def spec(self, service: str, connection: Any) -> Spec:
        entries = self.recorded[service]
        running = await self.console_version(connection) if service == NETWORK else None
        version = lock.choose_version(list(entries), running)
        async with self._loading:
            if (service, version) not in self._specs:
                self._specs[service, version] = await lock.load_spec(service, version, entries[version])
        return self._specs[service, version]

    async def find(self, operation: str, connection: Any, service: str | None = None) -> tuple[Spec, Operation]:
        """The operation with this exact id. Network first: Site Manager needs no console, and vice versa."""
        failures: list[str] = []
        for name in (service,) if service else (NETWORK, SITE_MANAGER):
            try:
                spec = await self.spec(name, connection)
            except (UniFiError, lock.LockError) as exc:
                failures.append(f"{name}: {exc}")
                continue
            if operation in spec.operations:
                return spec, spec.operations[operation]
        why = f" Not searched: {'; '.join(failures)}" if failures else ""
        raise OperationInputError(
            f"There is no official operation named {operation[:100]!r}. Use unifi_official_search to find one.{why}"
        )

    async def call(
        self,
        spec: Spec,
        op: Operation,
        params: Mapping[str, Any] | None,
        body: Any,
        *,
        connection: Any,
        site_manager: Any,
    ) -> Any:
        """Send *op*. The caller has already decided it may run."""
        path, query = spec.build(op, params)
        if op.service == SITE_MANAGER:
            answer = await site_manager._request(
                op.method, path, params=list(query.items()) or None, json_body=body, resource=("resource", path)
            )
            result = {"data": answer.data}
            if answer.next_token:
                result["nextToken"] = answer.next_token
            return result
        return await client.request(connection, op.method, path, params=query, body=body, retry=op.is_read)


official_api = OfficialApi()
