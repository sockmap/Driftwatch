from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from jsonschema import Draft202012Validator

from driftwatch.jsontypes import Json
from driftwatch.patterns import PatternRunner, translate_ecma
from driftwatch.validate import SchemaValidator
from helpers import document

NAMES = st.sampled_from(["a", "b", "c", "ab"])
COUNTS = st.integers(0, 3)
SCALARS = (
    st.none()
    | st.booleans()
    | st.integers(-4, 6)
    | st.sampled_from([0.5, 1.0, 2.5])
    | st.sampled_from(["", "a", "ab", "abc", "b1"])
)
INSTANCES = st.recursive(
    SCALARS,
    lambda children: st.lists(children, max_size=4) | st.dictionaries(NAMES, children, max_size=4),
    max_leaves=8,
)


def keywords(children: st.SearchStrategy[Any]) -> st.SearchStrategy[Any]:
    branches = st.lists(children, min_size=1, max_size=3)
    named = st.dictionaries(NAMES, children, max_size=3)
    return st.fixed_dictionaries(
        {},
        optional={
            "type": st.sampled_from(["object", "array", "string", "integer", "number"])
            | st.lists(
                st.sampled_from(["null", "boolean", "integer", "string", "object"]),
                min_size=1,
                max_size=3,
                unique=True,
            ),
            "enum": st.lists(SCALARS, min_size=1, max_size=4),
            "const": SCALARS,
            "minimum": st.integers(-3, 3),
            "exclusiveMaximum": st.integers(-3, 5),
            "multipleOf": st.sampled_from([1, 2, 3, 0.5]),
            "minLength": COUNTS,
            "maxLength": COUNTS,
            "pattern": st.sampled_from(["^a", "b$", "[0-9]", "^.b"]),
            "minItems": COUNTS,
            "maxItems": COUNTS,
            "uniqueItems": st.booleans(),
            "items": children,
            "prefixItems": branches,
            "contains": children,
            "minContains": COUNTS,
            "maxContains": COUNTS,
            "properties": named,
            "patternProperties": st.dictionaries(
                st.sampled_from(["^a", "b$"]), children, max_size=2
            ),
            "additionalProperties": children,
            "unevaluatedProperties": children,
            "propertyNames": children,
            "required": st.lists(NAMES, max_size=2, unique=True),
            "minProperties": COUNTS,
            "maxProperties": COUNTS,
            "dependentRequired": st.dictionaries(
                NAMES, st.lists(NAMES, max_size=2, unique=True), max_size=2
            ),
            "dependentSchemas": named,
            "allOf": branches,
            "anyOf": branches,
            "oneOf": branches,
            "not": children,
            "if": children,
            "then": children,
            "else": children,
        },
    )


SCHEMAS: st.SearchStrategy[Any] = st.recursive(st.booleans() | st.just({}), keywords, max_leaves=6)


@settings(max_examples=1500, deadline=None)
@given(SCHEMAS, INSTANCES)
def test_verdict_agrees_with_the_reference_validator(schema: Any, instance: Json) -> None:
    holder = document(components={"schemas": {"S": schema}})
    stored = holder.lookup("/components/schemas/S")
    ours = not SchemaValidator(holder).validate(stored, "/components/schemas/S", instance)
    assert ours == Draft202012Validator(schema).is_valid(instance)


@pytest.mark.parametrize(
    ("pattern", "text", "expected"),
    [
        ("^a$", "a\n", False),
        (r"^\d+$", "٣", False),
        (r"^[\d-]+$", "1-2", True),
        (r"^\w$", "é", False),
        (r"^\u{1F600}$", "😀", True),
        (r"^\p{L}+$", "é", True),
        (r"^[$]\$$", "$$", True),
        (r"^(?<year>\d{4})$", "2026", True),
        (r"a\/b", "a/b", True),
    ],
)
def test_patterns_follow_ecma_rules(pattern: str, text: str, expected: bool) -> None:
    runner = PatternRunner(1)
    assert runner.is_valid(pattern)
    assert runner.finds(pattern, text) is expected


@given(st.text(alphabet="\\[]$^ud{}1w-", max_size=12))
def test_pattern_translation_never_fails(pattern: str) -> None:
    assert isinstance(translate_ecma(pattern), str)
    PatternRunner(1).is_valid(pattern)
