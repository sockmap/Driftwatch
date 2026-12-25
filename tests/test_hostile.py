import time
from collections.abc import Callable

import pytest

from driftwatch.compare import compare_documents
from driftwatch.document import Document
from driftwatch.errors import DriftwatchError
from driftwatch.jsontypes import Json, JsonObject
from helpers import document, schema_document

SECONDS_ALLOWED = 60


def ref(name: str) -> JsonObject:
    return {"$ref": f"#/components/schemas/{name}"}


def self_references(leaf: str) -> Document:
    return schema_document(ref("A"), "response", schemas={"A": {"allOf": [ref("A"), ref("A")]}})


def pure_cycle(leaf: str) -> Document:
    return schema_document(ref("A"), "response", schemas={"A": ref("B"), "B": ref("A")})


def subset_explosion(leaf: str) -> Document:
    count = 22
    schemas: JsonObject = {}
    for index in range(count):
        others: Json = [ref(f"S{(index * 2 + 1) % count}"), ref(f"S{(index * 3 + 2) % count}")]
        schemas[f"S{index}"] = {
            "properties": {"x": {"allOf": others}, "y": ref(f"S{(index + 1) % count}")},
            "type": leaf if index == 0 else "object",
        }
    everything: Json = {"allOf": [ref(f"S{index}") for index in range(1, count)]}
    return schema_document(everything, "response", schemas=schemas)


def dense_unions(leaf: str) -> Document:
    count = 60
    schemas: JsonObject = {
        f"S{index}": {
            "title": f"{leaf}{index}",
            "oneOf": [ref(f"S{other}") for other in range(count)],
        }
        for index in range(count)
    }
    return schema_document(ref("S0"), "response", schemas=schemas)


def long_chain(leaf: str) -> Document:
    count = 20_000
    schemas: JsonObject = {f"S{index}": ref(f"S{index + 1}") for index in range(count)}
    schemas[f"S{count}"] = {"type": leaf}
    return schema_document(ref("S0"), "response", schemas=schemas)


def many_operations_over_a_dense_graph(leaf: str) -> Document:
    count = 150
    schemas: JsonObject = {
        f"S{index}": {
            "type": "object",
            "properties": {
                "leaf": {"type": leaf},
                **{f"p{other}": ref(f"S{other}") for other in range(count)},
            },
        }
        for index in range(count)
    }

    def operation(index: int) -> Json:
        content: Json = {"application/json": {"schema": {"items": ref(f"S{index % count}")}}}
        return {"get": {"responses": {"200": {"description": "ok", "content": content}}}}

    paths: Json = {f"/p{index}": operation(index) for index in range(2000)}
    return document(paths, {"schemas": schemas})


def many_statuses(leaf: str) -> Document:
    prefix = "1" if leaf == "string" else "2"
    responses: Json = {f"{prefix}{index:07}": {"description": ""} for index in range(20_000)}
    return document({"/a": {"get": {"responses": responses}}})


@pytest.mark.parametrize(
    "build",
    [
        self_references,
        pure_cycle,
        subset_explosion,
        dense_unions,
        long_chain,
        many_operations_over_a_dense_graph,
        many_statuses,
    ],
)
def test_hostile_document_ends_in_bounded_time(build: Callable[[str], Document]) -> None:
    old, new = build("string"), build("integer")
    started = time.perf_counter()
    try:
        compare_documents(old, new)
    except DriftwatchError as error:
        assert "complex" in str(error) or "chain" in str(error)
    assert time.perf_counter() - started < SECONDS_ALLOWED


def test_endless_parameter_reference_chain_is_refused() -> None:
    chain: JsonObject = {
        f"P{index}": {"$ref": f"#/components/parameters/P{index + 1}"} for index in range(500)
    }
    api = document(
        {"/a": {"get": {"parameters": [{"$ref": "#/components/parameters/P0"}]}}},
        {"parameters": chain},
    )
    with pytest.raises(DriftwatchError, match="too long"):
        compare_documents(api, api)
