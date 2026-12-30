"""Turn an OpenAPI 3.0/3.1 document into callable operations.

A document is data from the network, even after its hash was verified: it
describes operations, and never decides where a request goes. ``servers``,
``security`` and full URLs in it are ignored.
"""

from __future__ import annotations

import json
import re
from collections import deque
from dataclasses import dataclass
from typing import Any, Mapping
from urllib.parse import quote

from jsonschema import Draft202012Validator

METHODS = ("get", "post", "put", "patch", "delete")
# Operations that only read although their method is not GET. Reviewed by hand.
READ_ONLY_NON_GET = frozenset({"queryISPMetrics"})
# Definitions returned inline by describe(); the rest are listed by name.
MAX_INLINE_SCHEMA_CHARS = 16_000

_PLACEHOLDER = re.compile(r"\{([A-Za-z0-9_]+)\}")
_SAFE_PATH = re.compile(r"/v\d+(?:/(?:[A-Za-z0-9_.-]+|\{[A-Za-z0-9_]+\}))+")
_UNSAFE_SEGMENT = re.compile(r"[/?#%\\\s\x00-\x1f\x7f]")
_REF_PREFIX = "#/components/schemas/"


class SpecError(ValueError):
    """The document is not one this server can use."""


class OperationInputError(ValueError):
    """The caller's parameters do not fit the operation."""


@dataclass(frozen=True)
class Operation:
    service: str
    id: str
    method: str
    path: str
    summary: str
    description: str
    tag: str
    parameters: tuple[dict[str, Any], ...]
    body_schema: dict[str, Any] | None
    body_required: bool
    deprecated: bool

    @property
    def is_read(self) -> bool:
        return self.method == "GET" or self.id in READ_ONLY_NON_GET

    @property
    def path_parameters(self) -> tuple[str, ...]:
        return tuple(_PLACEHOLDER.findall(self.path))

    def brief(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "operation": self.id,
            "service": self.service,
            "access": "read" if self.is_read else "write",
            "method": self.method,
            "path": self.path,
            "summary": self.summary,
            "category": self.tag,
        }
        if self.deprecated:
            out["deprecated"] = True
        return out


def _ref_name(ref: Any) -> str:
    if not isinstance(ref, str) or not ref.startswith(_REF_PREFIX):
        raise SpecError("the document uses a reference outside its own schemas")
    return ref[len(_REF_PREFIX) :].replace("~1", "/").replace("~0", "~")


def _direct_refs(node: Any) -> list[str]:
    """Names of the schemas *node* refers to, discriminator targets included, in order."""
    found: list[str] = []
    stack = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            if isinstance(item.get("$ref"), str):
                found.append(_ref_name(item["$ref"]))
            discriminator = item.get("discriminator")
            if isinstance(discriminator, dict) and isinstance(discriminator.get("mapping"), dict):
                found.extend(_ref_name(ref) for ref in discriminator["mapping"].values())
            stack.extend(value for value in item.values() if isinstance(value, (dict, list)))
        elif isinstance(item, list):
            stack.extend(value for value in item if isinstance(value, (dict, list)))
    return list(dict.fromkeys(found))


class Spec:
    """One service's document, indexed by operation id."""

    def __init__(self, service: str, document: Mapping[str, Any]):
        if not isinstance(document, Mapping) or not str(document.get("openapi", "")).startswith("3."):
            raise SpecError("not an OpenAPI 3 document")
        paths = document.get("paths")
        info = document.get("info")
        if not isinstance(paths, Mapping) or not paths or not isinstance(info, Mapping):
            raise SpecError("the document has no paths or no info")
        components = document.get("components") or {}
        self.service = service
        self.version = str(info.get("version", ""))
        self.schemas: dict[str, Any] = dict(components.get("schemas") or {})
        self.operations: dict[str, Operation] = {}
        # Wildcard routes (the cloud connector) reach any path, so they are never offered.
        self.excluded: list[str] = []
        for path, item in paths.items():
            if not isinstance(item, Mapping):
                raise SpecError("a path entry is not an object")
            for method in METHODS:
                if isinstance(item.get(method), Mapping):
                    self._add(str(path), method, item[method], item.get("parameters") or [])

    def _add(self, path: str, method: str, raw: Mapping[str, Any], shared: list[Any]) -> None:
        op_id = raw.get("operationId")
        if not isinstance(op_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", op_id):
            raise SpecError("an operation has no usable operationId")
        if "*" in path:
            self.excluded.append(op_id)
            return
        if not _SAFE_PATH.fullmatch(path) or ".." in path:
            raise SpecError(f"operation {op_id} has an unexpected path")
        if op_id in self.operations:
            raise SpecError(f"operation {op_id} appears twice")
        parameters = tuple(dict(p) for p in [*shared, *(raw.get("parameters") or [])])
        for p in parameters:
            if p.get("in") not in ("path", "query") or not isinstance(p.get("name"), str):
                raise SpecError(f"operation {op_id} has an unsupported parameter")
        body = raw.get("requestBody")
        body_schema = None
        if body is not None:
            media = (body.get("content") or {}).get("application/json") if isinstance(body, Mapping) else None
            if not isinstance(media, Mapping):
                raise SpecError(f"operation {op_id} has a body that is not JSON")
            body_schema = dict(media.get("schema") or {})
        tags = raw.get("tags") or []
        self.operations[op_id] = Operation(
            service=self.service,
            id=op_id,
            method=method.upper(),
            path=path,
            summary=str(raw.get("summary") or op_id),
            description=str(raw.get("description") or ""),
            tag=str(tags[0]) if tags else "Other",
            parameters=parameters,
            body_schema=body_schema,
            # Older documents leave ``required`` out; a write that has a body schema needs one.
            body_required=bool(isinstance(body, Mapping) and body.get("required", True)),
            deprecated=bool(raw.get("deprecated")),
        )

    # -- discovery ---------------------------------------------------------

    def search(self, query: str | None = None) -> list[Operation]:
        """Operations matching every word of *query*, best matches first."""
        words = re.findall(r"[a-z0-9]+", (query or "").lower())
        scored = []
        for op in self.operations.values():
            title = f"{re.sub(r'([a-z])([A-Z])', r'\1 \2', op.id)} {op.summary} {op.tag} {op.path}".lower()
            everything = f"{title} {op.description}".lower()
            if all(word in everything for word in words):
                scored.append((-sum(word in title for word in words), op.tag, op.path, op.method, op))
        return [entry[-1] for entry in sorted(scored, key=lambda entry: entry[:-1])]

    def describe(self, op: Operation) -> dict[str, Any]:
        out = op.brief()
        out["description"] = op.description
        out["parameters"] = [
            {
                key: value
                for key, value in (
                    ("name", p["name"]),
                    ("in", p["in"]),
                    ("required", p["in"] == "path" or bool(p.get("required"))),
                    ("description", p.get("description")),
                    ("schema", p.get("schema")),
                )
                if value is not None
            }
            for p in op.parameters
        ]
        if op.body_schema is not None:
            out["body"] = {"required": op.body_required, **self.bundle(op.body_schema)}
        return out

    def bundle(self, schema: Any) -> dict[str, Any]:
        """*schema* plus the definitions it needs, nearest first, up to the inline limit."""
        definitions: dict[str, Any] = {}
        omitted: list[str] = []
        used = len(json.dumps(schema))
        queue = deque(_direct_refs(schema))
        seen = set(queue)
        while queue:
            name = queue.popleft()
            if name not in self.schemas:
                raise SpecError("the document refers to a schema it does not define")
            size = len(json.dumps(self.schemas[name]))
            if used + size > MAX_INLINE_SCHEMA_CHARS:
                omitted.append(name)
                continue
            used += size
            definitions[name] = self.schemas[name]
            for ref in _direct_refs(self.schemas[name]):
                if ref not in seen:
                    seen.add(ref)
                    queue.append(ref)
        out: dict[str, Any] = {"schema": schema}
        if definitions:
            out["definitions"] = definitions
        if omitted:
            out["omitted_definitions"] = sorted(omitted)
        return out

    # -- requests ----------------------------------------------------------

    def build(self, op: Operation, params: Mapping[str, Any] | None) -> tuple[str, dict[str, str]]:
        """The encoded path and the query for *params*. Raises OperationInputError."""
        given = dict(params or {})
        declared = {p["name"]: p for p in op.parameters}
        unknown = sorted(set(given) - set(declared) - set(op.path_parameters))
        if unknown:
            allowed = ", ".join(sorted({*declared, *op.path_parameters})) or "none"
            raise OperationInputError(f"Unknown parameter(s): {', '.join(unknown)}. Accepted: {allowed}.")
        query: dict[str, str] = {}
        segments: dict[str, str] = {}
        for name in dict.fromkeys((*op.path_parameters, *declared)):
            in_path = name in op.path_parameters
            spec = declared.get(name, {})
            value = given.get(name)
            if value is None:
                if in_path or spec.get("required"):
                    raise OperationInputError(f"Missing required parameter: {name}.")
                continue
            schema = spec.get("schema") or {}
            errors = [e.message for e in self._validator(schema).iter_errors(value)]
            if errors:
                raise OperationInputError(f"Invalid {name}: {errors[0][:200]}")
            text = _text(value, name)
            if in_path:
                if not text or len(text) > 256 or text in {".", ".."} or _UNSAFE_SEGMENT.search(text):
                    raise OperationInputError(f"Invalid {name}: it must be a single identifier.")
                segments[name] = quote(text, safe="")
            else:
                query[name] = text
        return _PLACEHOLDER.sub(lambda match: segments[match[1]], op.path), query

    def body_problems(self, op: Operation, body: Any) -> list[str]:
        """What the document says is wrong with *body*. Advice for the preview, never a refusal."""
        if op.body_schema is None:
            return []
        schema = op.body_schema
        problems = self._schema_problems(schema, body)
        target = self.schemas.get(_ref_name(schema["$ref"])) if "$ref" in schema else schema
        discriminator = (target or {}).get("discriminator")
        if isinstance(discriminator, dict) and isinstance(body, Mapping):
            key = discriminator.get("propertyName")
            mapping = discriminator.get("mapping") or {}
            value = body.get(key)
            if isinstance(value, str) and mapping and value not in mapping:
                problems.append(f"{key}: {value!r} is not one of {', '.join(sorted(mapping))}")
            elif isinstance(value, str) and value in mapping:
                problems += self._schema_problems({"$ref": mapping[value]}, body)
        return list(dict.fromkeys(problems))[:10]

    def _schema_problems(self, schema: Any, value: Any) -> list[str]:
        return [
            f"{'.'.join(str(part) for part in error.absolute_path) or 'body'}: {error.message[:200]}"
            for error in self._validator(schema).iter_errors(value)
        ]

    def _validator(self, schema: Any) -> Draft202012Validator:
        # The definitions travel with the schema so its local references resolve.
        return Draft202012Validator({"allOf": [schema], "components": {"schemas": self.schemas}})


def _text(value: Any, name: str) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (str, int, float)):
        return str(value)
    if isinstance(value, list) and all(isinstance(item, (str, int)) for item in value):
        return ",".join(str(item) for item in value)
    raise OperationInputError(f"Invalid {name}: it must be a single value.")
