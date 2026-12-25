import json

from driftwatch.compare import compare_documents
from driftwatch.document import Document, document_from_text
from driftwatch.findings import Finding
from driftwatch.jsontypes import Json, JsonObject


def document(
    paths: Json = None, components: Json = None, version: str = "3.1.0", **extra: Json
) -> Document:
    root: JsonObject = {
        "openapi": version,
        "info": {"title": "Test", "version": "1"},
        "paths": paths if paths is not None else {},
        "components": components if components is not None else {},
        **extra,
    }
    return document_from_text("api.json", json.dumps(root))


def schema_document(
    schema: Json, direction: str, version: str = "3.1.0", schemas: Json = None
) -> Document:
    content: Json = {"application/json": {"schema": schema}}
    if direction == "request":
        operation: Json = {
            "requestBody": {"required": True, "content": content},
            "responses": {"204": {"description": "done"}},
        }
    else:
        operation = {"responses": {"200": {"description": "ok", "content": content}}}
    return document({"/x": {"post": operation}}, {"schemas": schemas or {}}, version)


def operation_document(operation: Json, components: Json = None) -> Document:
    return document({"/x": {"get": operation}}, components)


def rules_of(findings: list[Finding]) -> list[str]:
    return sorted(finding.rule.id for finding in findings)


def compare_schemas(
    old: Json, new: Json, direction: str, version: str = "3.1.0", new_version: str | None = None
) -> list[Finding]:
    return compare_documents(
        schema_document(old, direction, version),
        schema_document(new, direction, new_version or version),
    )
