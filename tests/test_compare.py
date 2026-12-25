import pytest

from driftwatch.compare import compare_documents
from driftwatch.document import Document
from driftwatch.errors import DocumentError
from driftwatch.jsontypes import Json, JsonObject
from driftwatch.rules import CATALOG, Direction
from helpers import document, operation_document, rules_of
from test_schema_diff import CASES

STRING: JsonObject = {"type": "string"}
INTEGER: JsonObject = {"type": "integer"}
OK: JsonObject = {"responses": {"200": {"description": "ok"}}}


def diff(old: Document, new: Document) -> list[str]:
    return rules_of(compare_documents(old, new))


def query(name: str, **extra: Json) -> JsonObject:
    return {"name": name, "in": "query", "schema": STRING, **extra}


def with_parameters(*parameters: Json) -> JsonObject:
    return {**OK, "parameters": [*parameters]}


def with_body(*media: str, **extra: Json) -> Json:
    content: Json = {name: {"schema": STRING} for name in media}
    return {**OK, "requestBody": {"content": content, **extra}}


def with_responses(**responses: Json) -> Json:
    named: Json = {
        name.lstrip("s"): {"description": "text", **(body if isinstance(body, dict) else {})}
        for name, body in responses.items()
    }
    return {"responses": named}


def media(*names: str) -> JsonObject:
    return {"content": {name: {"schema": STRING} for name in names}}


def headers(**values: Json) -> JsonObject:
    return {"headers": values}


OPERATION_CASES: list[tuple[str, Json, Json, list[str]]] = [
    ("nothing", OK, OK, []),
    ("required parameter added", OK, with_parameters(query("q", required=True)), ["parameter-added-required"]),
    ("optional parameter added", OK, with_parameters(query("q")), ["parameter-added-optional"]),
    ("parameter removed", with_parameters(query("q")), OK, ["parameter-removed"]),
    ("parameter became required", with_parameters(query("q")), with_parameters(query("q", required=True)), ["parameter-became-required"]),
    ("parameter became optional", with_parameters(query("q", required=True)), with_parameters(query("q")), ["parameter-became-optional"]),
    ("parameter deprecated", with_parameters(query("q")), with_parameters(query("q", deprecated=True)), ["parameter-deprecated"]),
    ("parameter style", with_parameters(query("q")), with_parameters(query("q", explode=False)), ["parameter-serialization-changed"]),
    ("default style spelled out", with_parameters(query("q")), with_parameters(query("q", style="form", explode=True)), []),
    ("parameter type", with_parameters(query("q")), with_parameters(query("q", schema=INTEGER)), ["request-type-changed"]),
    (
        "header names ignore case",
        with_parameters({"name": "X-Trace", "in": "header", "schema": STRING}),
        with_parameters({"name": "x-trace", "in": "header", "schema": STRING}),
        [],
    ),
    (
        "reserved headers are not parameters",
        OK,
        with_parameters({"name": "Authorization", "in": "header", "required": True, "schema": STRING}),
        [],
    ),
    ("required body added", OK, with_body("application/json", required=True), ["request-body-added-required"]),
    ("optional body added", OK, with_body("application/json"), ["request-body-added-optional"]),
    ("body removed", with_body("application/json"), OK, ["request-body-removed"]),
    ("body became required", with_body("a/b"), with_body("a/b", required=True), ["request-body-became-required"]),
    ("body became optional", with_body("a/b", required=True), with_body("a/b"), ["request-body-became-optional"]),
    ("request media added", with_body("a/b"), with_body("a/b", "c/d"), ["request-media-type-added"]),
    ("request media removed", with_body("a/b", "c/d"), with_body("a/b"), ["request-media-type-removed"]),
    ("request media widened to a range", with_body("text/plain"), with_body("text/*"), ["request-media-type-added"]),
    ("media charset is ignored", with_body("text/plain"), with_body("Text/Plain; charset=utf-8"), []),
    ("success status added", with_responses(s200={}), with_responses(s200={}, s202={}), ["response-success-status-added"]),
    ("error status added", with_responses(s200={}), with_responses(s200={}, s404={}), ["response-error-status-added"]),
    ("success status removed", with_responses(s200={}, s201={}), with_responses(s200={}), ["response-success-status-removed"]),
    ("error status removed", with_responses(s200={}, s404={}), with_responses(s200={}), ["response-error-status-removed"]),
    ("status covered by a range", with_responses(s404={}), with_responses(s4XX={}), ["response-error-status-added"]),
    ("status covered by default", with_responses(s200={}, s404={}), with_responses(s200={}, default={}), ["response-error-status-added"]),
    ("response media added", with_responses(s200=media("a/b")), with_responses(s200=media("a/b", "c/d")), ["response-media-type-added"]),
    ("response media removed", with_responses(s200=media("a/b", "c/d")), with_responses(s200=media("a/b")), ["response-media-type-removed"]),
    ("header added", with_responses(s200={}), with_responses(s200=headers(X={"schema": STRING})), ["response-header-added"]),
    ("required header removed", with_responses(s200=headers(X={"required": True})), with_responses(s200={}), ["response-header-removed-required"]),
    ("optional header removed", with_responses(s200=headers(X={})), with_responses(s200={}), ["response-header-removed-optional"]),
    ("header became optional", with_responses(s200=headers(X={"required": True})), with_responses(s200=headers(x={})), ["response-header-became-optional"]),
    ("header became required", with_responses(s200=headers(X={})), with_responses(s200=headers(X={"required": True})), ["response-header-became-required"]),
    ("header type", with_responses(s200=headers(X={"schema": INTEGER})), with_responses(s200=headers(X={"schema": STRING})), ["response-type-changed"]),
    ("operation id", {**OK, "operationId": "a"}, {**OK, "operationId": "b"}, ["operation-id-changed"]),
    ("operation deprecated", OK, {**OK, "deprecated": True}, ["operation-deprecated"]),
    ("credentials now needed", OK, {**OK, "security": [{"key": []}]}, ["security-tightened"]),
    ("credentials no longer needed", {**OK, "security": [{"key": []}]}, OK, ["security-loosened"]),
    ("another way in", {**OK, "security": [{"key": []}]}, {**OK, "security": [{"key": []}, {"token": []}]}, ["security-loosened"]),
    ("one way in removed", {**OK, "security": [{"key": []}, {"token": []}]}, {**OK, "security": [{"key": []}]}, ["security-tightened"]),
    ("second credential needed", {**OK, "security": [{"key": []}]}, {**OK, "security": [{"key": [], "token": []}]}, ["security-tightened"]),
    ("scope needed", {**OK, "security": [{"o": ["read"]}]}, {**OK, "security": [{"o": ["read", "write"]}]}, ["security-tightened"]),
    ("scope dropped", {**OK, "security": [{"o": ["read", "write"]}]}, {**OK, "security": [{"o": ["read"]}]}, ["security-loosened"]),
]  # fmt: skip


@pytest.mark.parametrize(
    ("name", "old", "new", "expected"), OPERATION_CASES, ids=[case[0] for case in OPERATION_CASES]
)
def test_operation_change_is_named(name: str, old: Json, new: Json, expected: list[str]) -> None:
    assert diff(operation_document(old), operation_document(new)) == expected


def test_paths_and_operations() -> None:
    old = document({"/a": {"get": OK, "post": OK}, "/b": {"get": OK}})
    new = document({"/a": {"get": OK, "put": OK}, "/c": {"get": OK}})
    assert diff(old, new) == ["operation-added", "operation-removed", "path-added", "path-removed"]


def test_renamed_path_parameter_is_the_same_path() -> None:
    def item(name: str, schema: Json) -> Json:
        parameter: Json = {"name": name, "in": "path", "required": True, "schema": schema}
        return {"get": {**OK, "parameters": [parameter]}}

    old = document({"/a/{id}/b": item("id", STRING)})
    assert diff(old, document({"/a/{key}/b": item("key", STRING)})) == []
    assert diff(old, document({"/a/{key}/b": item("key", INTEGER)})) == ["request-type-changed"]


def test_path_level_parameters_are_inherited_and_overridden() -> None:
    shared: Json = [query("q", required=True)]
    old = document({"/a": {"get": OK}})
    assert diff(old, document({"/a": {"parameters": shared, "get": OK}})) == [
        "parameter-added-required"
    ]
    overridden: Json = {"parameters": shared, "get": with_parameters(query("q"))}
    assert diff(old, document({"/a": overridden})) == ["parameter-added-optional"]


def test_referenced_parts_resolve() -> None:
    components: Json = {
        "parameters": {"Q": query("q")},
        "requestBodies": {"B": {"content": {"a/b": {"schema": STRING}}}},
        "responses": {"R": {"description": "ok", **headers(X={"$ref": "#/components/headers/H"})}},
        "headers": {"H": {"schema": STRING}},
    }
    referenced: Json = {
        "parameters": [{"$ref": "#/components/parameters/Q"}],
        "requestBody": {"$ref": "#/components/requestBodies/B"},
        "responses": {"200": {"$ref": "#/components/responses/R"}},
    }
    inline: Json = {
        "parameters": [query("q")],
        "requestBody": {"content": {"a/b": {"schema": STRING}}},
        "responses": {"200": {"description": "ok", **headers(X={"schema": STRING})}},
    }
    assert diff(operation_document(referenced, components), operation_document(inline)) == []


def test_referenced_path_items_keep_their_siblings() -> None:
    item: Json = {"$ref": "#/components/pathItems/P", "post": OK}
    old = document({"/a": item}, {"pathItems": {"P": {"get": OK}}})
    assert diff(old, document({"/a": {"get": OK, "post": OK}})) == []


def test_root_security_applies_unless_overridden() -> None:
    locked: Json = [{"key": []}]
    paths: Json = {"/a": {"get": OK}, "/b": {"get": {**OK, "security": []}}}
    findings = compare_documents(document(paths), document(paths, security=locked))
    assert rules_of(findings) == ["security-tightened"]
    assert [usage.operation for usage in findings[0].usages] == ["GET /a"]


def test_security_scheme_definition_change() -> None:
    def build(scheme: Json) -> Document:
        used: Json = {**OK, "security": [{"key": []}]}
        return operation_document(used, {"securitySchemes": {"key": scheme}})

    old = build({"type": "apiKey", "in": "header", "name": "X-Key"})
    new = build({"type": "apiKey", "in": "query", "name": "key"})
    assert diff(old, new) == ["security-scheme-changed"]


def test_servers() -> None:
    old = document(servers=[{"url": "https://a.test/v1/"}])
    new = document(servers=[{"url": "https://a.test/v2"}])
    assert diff(old, new) == ["server-added", "server-removed"]
    assert diff(old, document(servers=[{"url": "https://a.test/v1"}])) == []


def outgoing(schema: Json, reply: Json) -> JsonObject:
    return {
        "post": {
            "requestBody": {"content": {"application/json": {"schema": schema}}},
            "responses": {"200": {"content": {"application/json": {"schema": reply}}}},
        }
    }


@pytest.mark.parametrize("kind", ["webhook", "callback"])
def test_calls_made_by_the_server_flip_the_direction(kind: str) -> None:
    def build(item: Json) -> Document:
        if kind == "webhook":
            return document(webhooks={"paid": item})
        return operation_document({**OK, "callbacks": {"paid": {"{$url}": item}}})

    needs: Json = {"type": "object", "required": ["a"], "properties": {"a": STRING}}
    empty: Json = {"type": "object"}
    old = build(outgoing(empty, empty))
    assert diff(old, build(outgoing(needs, empty))) == ["response-property-added-required"]
    assert diff(old, build(outgoing(empty, needs))) == ["request-property-added-required"]


def test_webhooks_come_and_go() -> None:
    hook: Json = outgoing(STRING, STRING)
    assert diff(document(webhooks={"a": hook}), document(webhooks={"b": hook})) == [
        "webhook-added",
        "webhook-removed",
    ]


def test_shared_component_is_one_finding_with_every_use() -> None:
    link: Json = {"$ref": "#/components/schemas/S"}
    body: Json = with_responses(s200={"content": {"application/json": {"schema": link}}})
    paths: Json = {f"/p{index}": {"get": body} for index in range(12)}
    old = document(paths, {"schemas": {"S": STRING}})
    new = document(paths, {"schemas": {"S": INTEGER}})
    findings = compare_documents(old, new)
    assert len(findings) == 1
    assert len(findings[0].usages) == 12


@pytest.mark.parametrize(
    ("paths", "message"),
    [
        ([], "#/paths: expected an object"),
        ({"/a": 3}, "#/paths/~1a: expected an object"),
        ({"/a": {"get": {"parameters": {}}}}, "expected an array"),
        ({"/a": {"get": {"parameters": [{"in": "query"}]}}}, "name: expected a string"),
        ({"/a": {"get": {"responses": {"200": {"$ref": "#/x"}}}}}, "points to nothing"),
        (
            {"/a": {"get": with_parameters(query("q", schema={"type": "strin"}))}},
            "unknown JSON type",
        ),
        ({"/a": {"get": with_parameters(query("q", schema={"minimum": "1"}))}}, "a number"),
        ({"/a": {"get": with_parameters(query("q", schema={"maxLength": -1}))}}, "non-negative"),
        ({"/a": {"get": with_parameters(query("q", schema={"multipleOf": 0}))}}, "positive"),
        ({"/a": {"get": with_parameters(query("q", schema=[]))}}, "expected an object"),
        (
            {"/a": {"get": with_parameters(query("q", schema={"$ref": "http://h/s"}))}},
            "only local refs",
        ),
    ],
)
def test_malformed_documents_name_the_place(paths: Json, message: str) -> None:
    broken = document(paths)
    with pytest.raises(DocumentError, match=message.replace("$", r"\$")):
        compare_documents(broken, broken)


def test_every_rule_in_the_catalog_can_be_triggered() -> None:
    seen = {rule for *_, rules in OPERATION_CASES for rule in rules}
    seen |= {f"{side}-{name}" for side in Direction for *_, names in CASES for name in names}
    covered_by_name = {
        "operation-added",
        "operation-removed",
        "path-added",
        "path-removed",
        "security-scheme-changed",
        "server-added",
        "server-removed",
        "webhook-added",
        "webhook-removed",
        "request-variants-overlap",
        "response-variants-overlap",
        "request-discriminator-changed",
        "response-discriminator-changed",
    }
    assert seen | covered_by_name == CATALOG.keys()


def test_catalog_ids_match_their_keys_and_explain_themselves() -> None:
    assert all(rule.id == key and rule.why.endswith(".") for key, rule in CATALOG.items())
