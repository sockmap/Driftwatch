import copy
import json
import random
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from driftwatch.compare import compare_documents
from driftwatch.document import document_from_text
from driftwatch.errors import DriftwatchError
from driftwatch.jsontypes import Json
from driftwatch.rules import Severity
from driftwatch.validate import SchemaValidator
from helpers import compare_schemas, document, rules_of, schema_document

NAMES = ("a", "b", "c", "d")
KINDS = ("string", "integer", "number", "boolean", "object", "array")
LINK: Json = {"$ref": "#/components/schemas/Loop"}


def random_schema(rng: random.Random, depth: int) -> dict[str, Any]:
    if depth > 0 and rng.random() < 0.12:
        kinds = rng.sample(["string", "integer", "boolean"], rng.randint(2, 3))
        return {"oneOf": [{"type": kind} for kind in kinds]}
    kind = rng.choice(KINDS if depth > 0 else KINDS[:4])
    schema: dict[str, Any] = {"type": [kind, "null"] if rng.random() < 0.2 else kind}
    if kind == "string":
        if rng.random() < 0.3:
            schema["enum"] = rng.sample(["x", "y", "z", "xyz"], rng.randint(1, 3))
        for keyword, low in (("minLength", 0), ("maxLength", 2)):
            if rng.random() < 0.3:
                schema[keyword] = low + rng.randint(0, 2)
    elif kind in ("integer", "number"):
        for keyword in ("minimum", "exclusiveMinimum"):
            if rng.random() < 0.2:
                schema[keyword] = rng.randint(-3, 0)
        for keyword in ("maximum", "exclusiveMaximum"):
            if rng.random() < 0.2:
                schema[keyword] = rng.randint(1, 4)
        if rng.random() < 0.2:
            schema["multipleOf"] = rng.choice([1, 2, 4])
    elif kind == "object":
        names = rng.sample(NAMES, rng.randint(0, 3))
        schema["properties"] = {name: random_schema(rng, depth - 1) for name in names}
        schema["required"] = [name for name in names if rng.random() < 0.4]
        roll = rng.random()
        if roll < 0.3:
            schema["additionalProperties"] = False
        elif roll < 0.5:
            schema["additionalProperties"] = random_schema(rng, 0)
    elif kind == "array":
        schema["items"] = random_schema(rng, depth - 1)
        for keyword, low in (("minItems", 0), ("maxItems", 1)):
            if rng.random() < 0.3:
                schema[keyword] = low + rng.randint(0, 2)
    return schema


def schemas_inside(schema: dict[str, Any]) -> list[dict[str, Any]]:
    children = [*schema.get("properties", {}).values(), *schema.get("oneOf", [])]
    children += [schema[key] for key in ("items", "additionalProperties") if key in schema]
    found = [schema]
    for child in children:
        if isinstance(child, dict):
            found += schemas_inside(child)
    return found


def mutate(schema: dict[str, Any], rng: random.Random) -> dict[str, Any]:
    changed = copy.deepcopy(schema)
    for _ in range(rng.randint(1, 2)):
        target = rng.choice(schemas_inside(changed))
        donor = random_schema(rng, 1)
        if rng.random() < 0.3:
            removable = [key for key in target if key not in ("type", "oneOf")]
            if removable:
                del target[rng.choice(removable)]
        elif target.get("type") == "object" and rng.random() < 0.6:
            name = rng.choice(NAMES)
            target.setdefault("properties", {})[name] = donor
            if rng.random() < 0.3:
                target["required"] = sorted({*target.get("required", []), name})
        else:
            target.clear()
            target.update(donor)
    return changed


def random_value(schema: dict[str, Any], rng: random.Random) -> Any:
    if "oneOf" in schema:
        return random_value(rng.choice(schema["oneOf"]), rng)
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = rng.choice(kind)
    if "enum" in schema and rng.random() < 0.9:
        return rng.choice(schema["enum"])
    if kind == "string":
        return "xyzxyz"[: rng.randint(0, 5)]
    if kind == "integer":
        return rng.randint(-4, 5)
    if kind == "number":
        return rng.choice([rng.randint(-4, 5), 0.5, 2.5])
    if kind == "boolean":
        return rng.random() < 0.5
    if kind == "array":
        return [random_value(schema.get("items", {}), rng) for _ in range(rng.randint(0, 3))]
    if kind == "object":
        required = schema.get("required", [])
        return {
            name: random_value(child, rng)
            for name, child in schema.get("properties", {}).items()
            if name in required or rng.random() < 0.6
        }
    return None


def accepts(schema: dict[str, Any], value: Any) -> bool:
    holder = document(components={"schemas": {"S": schema}})
    pointer = "/components/schemas/S"
    return not SchemaValidator(holder).validate(holder.lookup(pointer), pointer, value)


@settings(max_examples=3000, deadline=None)
@given(st.integers(0, 2**48), st.sampled_from(["request", "response"]))
def test_a_change_called_safe_never_breaks_a_real_value(seed: int, direction: str) -> None:
    rng = random.Random(seed)
    old = random_schema(rng, 2)
    new = mutate(old, rng)
    findings = compare_schemas(old, new, direction)
    if any(finding.rule.severity is not Severity.SAFE for finding in findings):
        return
    source, target = (old, new) if direction == "request" else (new, old)
    for _ in range(8):
        value = random_value(source, rng)
        if accepts(source, value):
            assert accepts(target, value), (old, new, value, rules_of(findings))


@settings(max_examples=300, deadline=None)
@given(st.integers(0, 2**48), st.sampled_from(["request", "response"]))
def test_a_document_never_differs_from_itself(seed: int, direction: str) -> None:
    schema = random_schema(random.Random(seed), 3)
    assert compare_schemas(schema, copy.deepcopy(schema), direction) == []


@settings(max_examples=500, deadline=None)
@given(st.integers(0, 2**48))
def test_swapping_documents_swaps_breaking_and_safe_type_changes(seed: int) -> None:
    rng = random.Random(seed)
    old = random_schema(rng, 2)
    new = mutate(old, rng)
    forward = {rule.split("-", 1)[1] for rule in rules_of(compare_schemas(old, new, "request"))}
    backward = {rule.split("-", 1)[1] for rule in rules_of(compare_schemas(new, old, "request"))}
    for one, other in (
        ("type-widened", "type-narrowed"),
        ("nullable-added", "nullable-removed"),
        ("property-became-required", "property-became-optional"),
        ("extra-properties-closed", "extra-properties-opened"),
        ("constraint-tightened", "constraint-loosened"),
    ):
        assert (one in forward) == (other in backward)
        assert (other in forward) == (one in backward)


JUNK = st.recursive(
    st.none()
    | st.booleans()
    | st.integers(-2, 2)
    | st.sampled_from(["", "string", "#/components/schemas/Loop", "#/paths", "x"]),
    lambda children: (
        st.lists(children, max_size=3)
        | st.dictionaries(
            st.sampled_from(
                ["$ref", "type", "allOf", "oneOf", "properties", "items", "enum", "in", "name"]
            ),
            children,
            max_size=3,
        )
    ),
    max_leaves=6,
)
VALID = json.loads(
    json.dumps(
        schema_document(
            {"type": "object", "properties": {"loop": LINK}, "allOf": [LINK]},
            "request",
            schemas={"Loop": {"oneOf": [LINK, {"type": "array", "items": LINK}]}},
        ).root
    )
)


def places(value: Any, path: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    found = [path] if path else []
    items = value.items() if isinstance(value, dict) else enumerate(value)
    for key, child in items:
        found.append((*path, key))
        if isinstance(child, dict | list):
            found += places(child, (*path, key))
    return found


@settings(max_examples=1500, deadline=None)
@given(st.sampled_from(places(VALID)), JUNK)
def test_corrupted_documents_only_raise_our_own_errors(place: tuple[Any, ...], junk: Any) -> None:
    broken = copy.deepcopy(VALID)
    holder = broken
    for key in place[:-1]:
        holder = holder[key]
    holder[place[-1]] = junk
    try:
        old = document_from_text("old.json", json.dumps(VALID))
        new = document_from_text("new.json", json.dumps(broken))
        compare_documents(old, new)
        compare_documents(new, old)
    except DriftwatchError:
        return
