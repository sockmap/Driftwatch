import pytest

from driftwatch.compare import compare_documents
from driftwatch.jsontypes import Json, JsonObject
from driftwatch.rules import Severity
from helpers import compare_schemas, rules_of, schema_document

STRING: JsonObject = {"type": "string"}
INTEGER: JsonObject = {"type": "integer"}
NUMBER: JsonObject = {"type": "number"}


def obj(properties: Json, *required: str, **extra: Json) -> Json:
    names: list[Json] = [*required]
    return {"type": "object", "properties": properties, "required": names, **extra}


A_STRING = obj({"a": STRING})
CLOSED = obj({"a": STRING}, additionalProperties=False)

CASES: list[tuple[str, Json, Json, list[str]]] = [
    ("integer to number", INTEGER, NUMBER, ["type-widened"]),
    ("number to integer", NUMBER, INTEGER, ["type-narrowed"]),
    ("string to integer", STRING, INTEGER, ["type-changed"]),
    ("anything to string", {}, STRING, ["type-narrowed"]),
    ("string to anything", STRING, True, ["type-widened"]),
    ("null added", STRING, {"type": ["string", "null"]}, ["nullable-added"]),
    ("null removed", {"type": ["string", "null"]}, STRING, ["nullable-removed"]),
    (
        "optional idiom adds null",
        STRING,
        {"anyOf": [STRING, {"type": "null"}]},
        ["nullable-added"],
    ),
    (
        "optional idiom equals a type list",
        {"type": ["string", "null"]},
        {"anyOf": [STRING, {"type": "null"}]},
        [],
    ),
    ("enum gains a value", {"enum": ["a"]}, {"enum": ["a", "b"]}, ["enum-value-added"]),
    ("enum loses a value", {"enum": ["a", "b"]}, {"enum": ["a"]}, ["enum-value-removed"]),
    ("enum reordered", {"enum": ["a", "b"]}, {"enum": ["b", "a"]}, []),
    ("enum number spelling", {"enum": [1, 2]}, {"enum": [1.0, 2.0]}, []),
    ("enum appears", STRING, {"type": "string", "enum": ["a"]}, ["enum-introduced"]),
    ("enum disappears", {"type": "string", "enum": ["a"]}, STRING, ["enum-dropped"]),
    ("const equals enum of one", {"const": "a"}, {"enum": ["a"]}, []),
    ("max length lowered", {**STRING, "maxLength": 9}, {**STRING, "maxLength": 5}, ["constraint-tightened"]),
    ("max length raised", {**STRING, "maxLength": 5}, {**STRING, "maxLength": 9}, ["constraint-loosened"]),
    ("min length appears", STRING, {**STRING, "minLength": 1}, ["constraint-tightened"]),
    ("min length zero is no limit", STRING, {**STRING, "minLength": 0}, []),
    ("minimum raised", {**INTEGER, "minimum": 1}, {**INTEGER, "minimum": 2}, ["constraint-tightened"]),
    ("minimum dropped", {**INTEGER, "minimum": 1}, INTEGER, ["constraint-loosened"]),
    ("maximum excluded", {**NUMBER, "maximum": 5}, {**NUMBER, "exclusiveMaximum": 5}, ["constraint-tightened"]),
    ("integer exclusive minimum", {**INTEGER, "exclusiveMinimum": 0}, {**INTEGER, "minimum": 1}, []),
    ("multiple tightened", {**INTEGER, "multipleOf": 2}, {**INTEGER, "multipleOf": 4}, ["constraint-tightened"]),
    ("multiple loosened", {**NUMBER, "multipleOf": 0.1}, {**NUMBER, "multipleOf": 0.01}, ["constraint-loosened"]),
    ("multiple unordered", {**INTEGER, "multipleOf": 2}, {**INTEGER, "multipleOf": 3}, ["constraint-changed"]),
    ("pattern added", STRING, {**STRING, "pattern": "^a"}, ["constraint-tightened"]),
    ("pattern removed", {**STRING, "pattern": "^a"}, STRING, ["constraint-loosened"]),
    ("pattern changed", {**STRING, "pattern": "^a"}, {**STRING, "pattern": "^b"}, ["constraint-changed"]),
    ("int32 to int64", {**INTEGER, "format": "int32"}, {**INTEGER, "format": "int64"}, ["constraint-loosened"]),
    ("double to float", {**NUMBER, "format": "double"}, {**NUMBER, "format": "float"}, ["constraint-tightened"]),
    ("date to date-time", {**STRING, "format": "date"}, {**STRING, "format": "date-time"}, ["format-changed"]),
    ("format appears", STRING, {**STRING, "format": "uuid"}, ["format-introduced"]),
    ("format disappears", {**STRING, "format": "uuid"}, STRING, ["format-dropped"]),
    ("optional property added", obj({}), A_STRING, ["property-added-optional"]),
    ("required property added", obj({}), obj({"a": STRING}, "a"), ["property-added-required"]),
    ("optional property removed", A_STRING, obj({}), ["property-removed-optional"]),
    ("required property removed", obj({"a": STRING}, "a"), obj({}), ["property-removed-required"]),
    (
        "property removed from closed object",
        CLOSED,
        obj({}, additionalProperties=False),
        ["property-removed-from-closed-object"],
    ),
    (
        "property added to closed object",
        CLOSED,
        obj({"a": STRING, "b": STRING}, additionalProperties=False),
        ["property-added-to-closed-object"],
    ),
    ("property became required", A_STRING, obj({"a": STRING}, "a"), ["property-became-required"]),
    ("property became optional", obj({"a": STRING}, "a"), A_STRING, ["property-became-optional"]),
    ("undeclared name became required", obj({}), obj({}, "a"), ["property-became-required"]),
    ("object closed", A_STRING, CLOSED, ["extra-properties-closed"]),
    ("object opened", CLOSED, A_STRING, ["extra-properties-opened"]),
    (
        "map values changed",
        {"type": "object", "additionalProperties": STRING},
        {"type": "object", "additionalProperties": INTEGER},
        ["type-changed"],
    ),
    (
        "declared field contradicts the map values",
        {"type": "object", "additionalProperties": STRING},
        {"type": "object", "additionalProperties": STRING, "properties": {"a": INTEGER}},
        ["property-added-optional", "type-changed"],
    ),
    (
        "items changed",
        {"type": "array", "items": STRING},
        {"type": "array", "items": INTEGER},
        ["type-changed"],
    ),
    (
        "tuple position changed",
        {"type": "array", "prefixItems": [STRING, STRING]},
        {"type": "array", "prefixItems": [STRING, INTEGER]},
        ["type-changed"],
    ),
    ("items became unique", {"type": "array"}, {"type": "array", "uniqueItems": True}, ["constraint-tightened"]),
    ("variant added", {"oneOf": [STRING, INTEGER]}, {"oneOf": [STRING, INTEGER, {"type": "boolean"}]}, ["variant-added"]),
    ("variant removed", {"oneOf": [STRING, INTEGER, {"type": "boolean"}]}, {"oneOf": [STRING, INTEGER]}, ["variant-removed"]),
    ("variants reordered", {"oneOf": [STRING, INTEGER]}, {"oneOf": [INTEGER, STRING]}, []),
    ("single shape becomes a union", STRING, {"oneOf": [STRING, INTEGER]}, ["variant-added"]),
    ("union becomes a single shape", {"oneOf": [STRING, INTEGER]}, STRING, ["variant-removed"]),
    (
        "nullable shape becomes a nullable union",
        {"type": ["string", "null"]},
        {"anyOf": [STRING, INTEGER, {"type": "null"}]},
        ["variant-added"],
    ),
    ("shape swapped for other union", {"type": "boolean"}, {"oneOf": [STRING, INTEGER]}, ["type-changed"]),
    ("oneOf became anyOf", {"oneOf": [STRING, INTEGER]}, {"anyOf": [STRING, INTEGER]}, ["variants-restructured"]),
    ("union of one", {"oneOf": [STRING]}, STRING, []),
    ("not changed", {"not": STRING}, {"not": INTEGER}, ["composition-changed"]),
    ("default changed", {**STRING, "default": "a"}, {**STRING, "default": "b"}, ["default-changed"]),
    ("deprecated", STRING, {**STRING, "deprecated": True}, ["deprecated"]),
    ("description only", STRING, {**STRING, "description": "text", "example": "x"}, []),
    ("inline to allOf", A_STRING, {"allOf": [A_STRING]}, []),
    (
        "split across allOf",
        obj({"a": STRING, "b": INTEGER}, "a"),
        {"allOf": [obj({"a": STRING}, "a"), obj({"b": INTEGER})]},
        [],
    ),
    (
        "pattern property names",
        {"type": "object", "patternProperties": {"^a": STRING}},
        {"type": "object", "patternProperties": {"^b": STRING}},
        ["composition-changed"],
    ),
]  # fmt: skip


@pytest.mark.parametrize("direction", ["request", "response"])
@pytest.mark.parametrize(("name", "old", "new", "changes"), CASES, ids=[c[0] for c in CASES])
def test_change_is_named(
    name: str, old: Json, new: Json, changes: list[str], direction: str
) -> None:
    expected = [f"{direction}-{change}" for change in changes]
    assert rules_of(compare_schemas(old, new, direction)) == expected


@pytest.mark.parametrize(
    ("old", "new", "request_severity", "response_severity"),
    [
        (obj({}), obj({"a": STRING}, "a"), Severity.BREAKING, Severity.SAFE),
        (obj({"a": STRING}, "a"), obj({"a": STRING}), Severity.SAFE, Severity.BREAKING),
        ({"enum": ["a"]}, {"enum": ["a", "b"]}, Severity.SAFE, Severity.RISKY),
        ({"enum": ["a", "b"]}, {"enum": ["a"]}, Severity.BREAKING, Severity.SAFE),
        (INTEGER, NUMBER, Severity.SAFE, Severity.BREAKING),
    ],
)
def test_direction_decides_severity(
    old: Json, new: Json, request_severity: Severity, response_severity: Severity
) -> None:
    assert [f.rule.severity for f in compare_schemas(old, new, "request")] == [request_severity]
    assert [f.rule.severity for f in compare_schemas(old, new, "response")] == [response_severity]


def test_read_only_fields_do_not_concern_requests() -> None:
    old = obj({"name": STRING})
    new = obj({"name": STRING, "id": {**INTEGER, "readOnly": True}}, "id")
    assert compare_schemas(old, new, "request") == []
    assert rules_of(compare_schemas(old, new, "response")) == ["response-property-added-required"]


def test_write_only_fields_do_not_concern_responses() -> None:
    old = obj({"name": STRING, "password": {**STRING, "writeOnly": True}}, "password")
    new = obj({"name": STRING})
    assert compare_schemas(old, new, "response") == []
    assert rules_of(compare_schemas(old, new, "request")) == ["request-property-removed-required"]


def test_field_that_turns_read_only_leaves_the_request() -> None:
    findings = compare_schemas(
        obj({"a": STRING}), obj({"a": {**STRING, "readOnly": True}}), "request"
    )
    assert [finding.message for finding in findings] == ['property "a" is now readOnly']


def test_nullable_reads_the_same_in_both_versions() -> None:
    old = obj({"a": {"type": "string", "nullable": True}})
    new = obj({"a": {"type": ["string", "null"]}})
    assert compare_schemas(old, new, "response", "3.0.3", "3.1.0") == []


def test_nullable_beside_all_of_counts_in_version_30() -> None:
    old: Json = {"allOf": [A_STRING]}
    new: Json = {"nullable": True, "allOf": [A_STRING]}
    findings = compare_schemas(old, new, "response", "3.0.3")
    assert rules_of(findings) == ["response-nullable-added"]


def test_boolean_exclusive_limits_of_version_30() -> None:
    old: Json = {"type": "number", "minimum": 5}
    new: Json = {"type": "number", "minimum": 5, "exclusiveMinimum": True}
    assert rules_of(compare_schemas(old, new, "request", "3.0.3")) == [
        "request-constraint-tightened"
    ]


def test_reference_siblings_only_count_in_version_31() -> None:
    schemas: Json = {"S": STRING}
    old: Json = {"$ref": "#/components/schemas/S"}
    new: Json = {"$ref": "#/components/schemas/S", "maxLength": 3}
    for version, expected in (("3.0.3", []), ("3.1.0", ["request-constraint-tightened"])):
        findings = compare_documents(
            schema_document(old, "request", version, schemas),
            schema_document(new, "request", version, schemas),
        )
        assert rules_of(findings) == expected


def tree_schema(leaf: Json) -> Json:
    link: Json = {"$ref": "#/components/schemas/Tree"}
    return obj({"value": leaf, "children": {"type": "array", "items": link}, "parent": link})


def test_recursive_schema_reports_each_change_once_at_its_shortest_path() -> None:
    link: Json = {"$ref": "#/components/schemas/Tree"}
    findings = compare_documents(
        schema_document(link, "response", schemas={"Tree": tree_schema(STRING)}),
        schema_document(link, "response", schemas={"Tree": tree_schema(INTEGER)}),
    )
    assert rules_of(findings) == ["response-type-changed"]
    assert findings[0].first.path == "value"
    assert findings[0].old.pointer == "/components/schemas/Tree/properties/value/type"


def test_recursion_hidden_behind_all_of_ends() -> None:
    link: Json = {"$ref": "#/components/schemas/Node"}
    looped: Json = {"allOf": [link, obj({"next": {"allOf": [link, link]}, "v": STRING})]}
    changed: Json = {"allOf": [link, obj({"next": {"allOf": [link, link]}, "v": INTEGER})]}
    findings = compare_documents(
        schema_document(link, "response", schemas={"Node": looped}),
        schema_document(link, "response", schemas={"Node": changed}),
    )
    assert rules_of(findings) == ["response-type-changed"]


def test_unrolled_recursion_equals_the_loop() -> None:
    link: Json = {"$ref": "#/components/schemas/Tree"}
    looped = schema_document(link, "response", schemas={"Tree": tree_schema(STRING)})
    unrolled = schema_document(
        tree_schema(STRING), "response", schemas={"Tree": tree_schema(STRING)}
    )
    assert compare_documents(looped, unrolled) == []


def test_renamed_variant_with_the_same_shape_is_no_change() -> None:
    old: Json = {"oneOf": [{"$ref": "#/components/schemas/Cat"}, INTEGER]}
    new: Json = {"oneOf": [{"$ref": "#/components/schemas/Feline"}, INTEGER]}
    findings = compare_documents(
        schema_document(old, "response", schemas={"Cat": A_STRING}),
        schema_document(new, "response", schemas={"Feline": A_STRING}),
    )
    assert findings == []


def pets(mapping: Json, *names: str) -> JsonObject:
    refs: Json = [{"$ref": f"#/components/schemas/{name}"} for name in names]
    return {"oneOf": refs, "discriminator": {"propertyName": "kind", "mapping": mapping}}


def test_discriminator_changes_are_breaking() -> None:
    schemas: Json = {"Cat": A_STRING, "Dog": A_STRING, "Hound": A_STRING}
    cat, dog = "#/components/schemas/Cat", "#/components/schemas/Dog"
    old = pets({"cat": cat, "dog": dog}, "Cat", "Dog")
    swapped = pets({"cat": dog, "dog": cat}, "Cat", "Dog")
    renamed = pets({"cat": cat}, "Cat", "Hound")

    def run(new: Json) -> list[str]:
        return rules_of(
            compare_documents(
                schema_document(old, "response", schemas=schemas),
                schema_document(new, "response", schemas=schemas),
            )
        )

    assert run(swapped) == ["response-discriminator-changed"]
    assert run({**old, "discriminator": {"propertyName": "type"}}) == [
        "response-discriminator-changed"
    ]
    assert run({"oneOf": old["oneOf"]}) == ["response-variants-restructured"]
    assert run(renamed) == ["response-variant-added", "response-variant-removed"]


def test_overlapping_alternatives_are_reported_where_they_are_enforced() -> None:
    plain: Json = {"oneOf": [STRING, INTEGER]}
    overlapping: Json = {"oneOf": [STRING, INTEGER, NUMBER]}
    assert rules_of(compare_schemas(plain, overlapping, "request")) == [
        "request-variant-added",
        "request-variants-overlap",
    ]
    assert rules_of(compare_schemas(overlapping, plain, "response")) == [
        "response-variant-removed",
        "response-variants-overlap",
    ]


def test_many_enum_changes_become_one_finding() -> None:
    old: Json = {"enum": [f"v{i}" for i in range(100)]}
    findings = compare_schemas(old, {"enum": ["v0"]}, "request")
    assert [finding.message for finding in findings] == ["99 enum values were removed"]


def test_property_names_with_symbols_are_quoted_in_paths() -> None:
    findings = compare_schemas(obj({"a.b c": STRING}), obj({"a.b c": INTEGER}), "request")
    assert findings[0].first.path == '["a.b c"]'
