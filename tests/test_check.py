import base64
import json
from pathlib import Path

import pytest

from driftwatch.check import CheckReport, ResponseChecker
from driftwatch.errors import DocumentError, LimitError
from driftwatch.jsontypes import Json, JsonObject
from driftwatch.recordings import load_recordings
from helpers import document

PET: JsonObject = {
    "type": "object",
    "required": ["id", "password"],
    "additionalProperties": False,
    "properties": {
        "id": {"type": "integer", "format": "int32"},
        "born": {"type": "string", "format": "date"},
        "password": {"type": "string", "writeOnly": True},
        "friends": {"type": "array", "items": {"$ref": "#/components/schemas/Pet"}},
    },
}
PATHS: JsonObject = {
    "/pets/mine": {"get": {"responses": {"204": {"description": "none"}}}},
    "/pets/{id}": {
        "get": {
            "responses": {
                "200": {
                    "description": "ok",
                    "headers": {
                        "X-Left": {"required": True, "schema": {"type": "integer"}},
                        "X-Tags": {"schema": {"type": "array", "items": {"enum": ["a", "b"]}}},
                    },
                    "content": {
                        "application/json": {"schema": {"$ref": "#/components/schemas/Pet"}}
                    },
                },
                "4XX": {
                    "description": "error",
                    "content": {"application/*": {"schema": {"required": ["error"]}}},
                },
            }
        }
    },
}
DOCUMENT = document(
    PATHS,
    {"schemas": {"Pet": PET}},
    servers=[{"url": "https://{host}/v1", "variables": {"host": {"default": "api.test"}}}],
)
LEFT: JsonObject = {"x-left": "3"}


def run(tmp_path: Path, recording: Json, allow_unmatched: bool = False) -> CheckReport:
    source = tmp_path / "recording.json"
    source.write_text(json.dumps(recording), encoding="utf-8")
    return ResponseChecker(DOCUMENT).run(load_recordings(str(source)), allow_unmatched)


def call(path: str = "/pets/1", status: int = 200, **extra: Json) -> JsonObject:
    return {"method": "GET", "path": path, "status": status, "headers": LEFT, **extra}


def kinds(report: CheckReport) -> list[str]:
    return [issue.kind for response in report.responses for issue in response.issues]


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        (call(body={"id": 1}), []),
        (call("/v1/pets/1", body={"id": 1}), []),
        (call("https://api.test/v1/pets/a%2Fb?x=1", body={"id": 1}), []),
        (call(body={"id": 1, "friends": [{"id": 2, "friends": []}]}), []),
        (call(body={"id": "1"}), ["schema-mismatch"]),
        (call(body={"id": 2**40}), ["schema-mismatch"]),
        (call(body={"id": 1, "born": "2026-02-30"}), ["schema-mismatch"]),
        (call(body={"id": 1, "extra": True}), ["schema-mismatch"]),
        (call(body={"id": 1, "friends": [{}]}), ["schema-mismatch"]),
        (call(body=None), ["schema-mismatch"]),
        (call(), ["missing-body"]),
        (call(body={"id": 1}, headers={}), ["missing-header"]),
        (call(body={"id": 1}, headers={"X-Left": "many"}), ["header-mismatch"]),
        (call(body={"id": 1}, headers={"X-Left": "1", "x-tags": "a, b"}), []),
        (call(body={"id": 1}, headers={"X-Left": "1", "x-tags": "a,c"}), ["header-mismatch"]),
        (call(status=404, body={"error": "x"}), []),
        (call(status=404, body={}), ["schema-mismatch"]),
        (call(status=500), ["undocumented-status"]),
        (call("/pets/mine", 204), []),
        (call("/pets/mine", 204, body=1), ["undocumented-body"]),
        (call("/cats"), ["undocumented-path"]),
        ({**call(), "method": "DELETE"}, ["undocumented-method"]),
        (
            call(body={"id": 1}, headers={**LEFT, "content-type": "text/csv"}),
            ["undocumented-media-type"],
        ),
    ],
)
def test_recorded_response(tmp_path: Path, entry: Json, expected: list[str]) -> None:
    report = run(tmp_path, {"responses": [entry]})
    assert kinds(report) == expected
    assert report.failed == bool(expected)


def test_mismatch_points_at_the_value_and_the_rule(tmp_path: Path) -> None:
    body: Json = {"id": 1, "friends": [{"id": 1}, {"id": "x"}]}
    issue = run(tmp_path, {"responses": [call(body=body)]}).responses[0].issues[0]
    assert issue.path == "/friends/1/id"
    assert issue.schema_pointer == "#/components/schemas/Pet/properties/id/type"
    assert issue.message == 'expected integer, found string "x"'


def test_unmatched_calls_can_be_allowed_but_not_alone(tmp_path: Path) -> None:
    good, stray = call(body={"id": 1}), call("/cats")
    assert run(tmp_path, {"responses": [good, stray]}).failed
    assert not run(tmp_path, {"responses": [good, stray]}, allow_unmatched=True).failed
    assert run(tmp_path, {"responses": [stray]}, allow_unmatched=True).failed
    assert run(tmp_path, {"responses": []}).failed


def har_entry(text: str | None, status: int = 200, **content: Json) -> JsonObject:
    body: JsonObject = {"mimeType": "application/json", **content}
    if text is not None:
        body["text"] = text
    return {
        "request": {"method": "GET", "url": "https://api.test/v1/pets/7"},
        "response": {
            "status": status,
            "headers": [{"name": "X-Left", "value": "3"}],
            "content": body,
        },
    }


def test_har_files(tmp_path: Path) -> None:
    encoded = base64.b64encode(b'{"id": 7}').decode()
    entries: Json = [
        har_entry('{"id": 7}'),
        har_entry(encoded, encoding="base64"),
        har_entry("{broken"),
        har_entry(None, size=90),
        har_entry(None, size=0),
        har_entry(None, status=0),
    ]
    report = run(tmp_path, {"log": {"entries": entries}})
    assert kinds(report) == ["invalid-json", "missing-body"]
    assert report.aborted == 1
    assert [response.body_checked for response in report.responses] == [
        True,
        True,
        True,
        False,
        False,
    ]


@pytest.mark.parametrize(
    ("recording", "message"),
    [
        ({}, "expected a HAR file"),
        ({"responses": {}}, "expected a list"),
        ({"responses": [{"method": "GET", "path": "/a", "status": 99}]}, "HTTP status"),
        ({"responses": [{"method": "GET", "path": "/a", "status": True}]}, "HTTP status"),
        ({"responses": [{"path": "/a", "status": 200}]}, "method: expected a string"),
        ({"responses": [{"method": "GET", "path": "http://[", "status": 200}]}, "invalid URL"),
        ({"log": {}}, "expected a list"),
        ({"log": {"entries": [har_entry("*", encoding="base64")]}}, "invalid base64"),
    ],
)
def test_malformed_recordings_are_refused(tmp_path: Path, recording: Json, message: str) -> None:
    with pytest.raises(DocumentError, match=message):
        run(tmp_path, recording)


def check_against(schema: Json, body: Json, tmp_path: Path, schemas: Json = None) -> CheckReport:
    content: Json = {"application/json": {"schema": schema}}
    api = document(
        {"/a": {"get": {"responses": {"200": {"content": content}}}}}, {"schemas": schemas or {}}
    )
    source = tmp_path / "recording.json"
    entry: Json = {"method": "GET", "path": "/a", "status": 200, "body": body}
    source.write_text(json.dumps({"responses": [entry]}), encoding="utf-8")
    return ResponseChecker(api).run(load_recordings(str(source)))


@pytest.mark.parametrize(
    ("schema", "schemas"),
    [
        ({"type": "string", "pattern": "^(a|a)*$"}, {}),
        (
            {"$ref": "#/components/schemas/A"},
            {"A": {"oneOf": [{"$ref": "#/components/schemas/A"}] * 2}},
        ),
        (
            {"$ref": "#/components/schemas/A"},
            {"A": {"not": {"$ref": "#/components/schemas/A"}}},
        ),
    ],
)
def test_hostile_schemas_stop_with_an_error(tmp_path: Path, schema: Json, schemas: Json) -> None:
    with pytest.raises(LimitError):
        check_against(schema, "a" * 40 + "!", tmp_path, schemas)


def test_nested_repeats_do_not_stall(tmp_path: Path) -> None:
    schema: Json = {"type": "string", "pattern": "^(a+)+$"}
    assert kinds(check_against(schema, "a" * 5000 + "!", tmp_path)) == ["schema-mismatch"]


def test_invalid_pattern_is_a_document_error(tmp_path: Path) -> None:
    with pytest.raises(DocumentError, match="not a valid regular expression"):
        check_against({"type": "string", "pattern": "("}, "a", tmp_path)
