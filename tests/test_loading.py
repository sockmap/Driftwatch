import json
import time
from pathlib import Path

import pytest
import yaml
from hypothesis import given
from hypothesis import strategies as st

from driftwatch.document import document_from_text, load_document, parse_text
from driftwatch.errors import DocumentError, DriftwatchError, LimitError
from driftwatch.jsonparse import parse_json
from driftwatch.jsontypes import Json
from driftwatch.limits import DEFAULT_LIMITS, Limits
from driftwatch.yamlparse import parse_yaml

HEADER = 'openapi: 3.1.0\ninfo: {title: T, version: "1"}\n'

json_values = st.recursive(
    st.none()
    | st.booleans()
    | st.integers()
    | st.floats(allow_nan=False, allow_infinity=False)
    | st.text(st.characters(exclude_categories=("Cs",))),
    lambda children: (
        st.lists(children, max_size=4)
        | st.dictionaries(st.text(st.characters(exclude_categories=("Cs",))), children, max_size=4)
    ),
    max_leaves=25,
)


@given(json_values, st.sampled_from([None, 2]), st.booleans())
def test_json_reader_agrees_with_the_standard_library(
    value: Json, indent: int | None, ascii_only: bool
) -> None:
    text = json.dumps(value, indent=indent, ensure_ascii=ascii_only)
    assert parse_json(text, DEFAULT_LIMITS).root == value


@given(st.text(alphabet='{}[],:"\\ \n0123456789.eE+-truefalsn', max_size=40))
def test_json_reader_rejects_exactly_what_the_standard_library_rejects(text: str) -> None:
    def forbid_duplicates(pairs: list[tuple[str, Json]]) -> dict[str, Json]:
        if len({key for key, _ in pairs}) != len(pairs):
            raise ValueError("duplicate")
        return dict(pairs)

    try:
        expected = json.loads(text, object_pairs_hook=forbid_duplicates)
    except ValueError:
        with pytest.raises(DocumentError):
            parse_json(text, DEFAULT_LIMITS)
        return
    try:
        assert parse_json(text, DEFAULT_LIMITS).root == expected
    except DocumentError as error:
        assert "out of range" in str(error) or "surrogate" in str(error)


@given(json_values)
def test_json_text_in_a_yaml_file_is_read_as_json(value: Json) -> None:
    text = json.dumps([value], ensure_ascii=True)
    assert parse_text("api.yaml", text).root == [value]


@given(st.text(st.characters(exclude_categories=("Cs", "Cc"))), st.sampled_from(['"', "'", "|"]))
def test_yaml_reader_reads_strings_written_by_pyyaml(value: str, style: str) -> None:
    text = yaml.safe_dump({"value": value}, default_style=style)
    assert parse_yaml(text, DEFAULT_LIMITS).root == {"value": value}


@given(st.text(max_size=120))
def test_yaml_reader_never_leaks_foreign_errors(text: str) -> None:
    try:
        parse_yaml(text, DEFAULT_LIMITS)
    except DriftwatchError:
        return


def test_yaml_scalars_follow_the_json_schema_rules() -> None:
    text = "a: NO\nb: 2024-01-01\nc: 1:30\nd: 0x1F\ne: 0o17\nf: '12'\ng: 1.5e3\nh:\n200: ok\ni: yes"
    assert parse_yaml(text, DEFAULT_LIMITS).root == {
        "a": "NO",
        "b": "2024-01-01",
        "c": "1:30",
        "d": 31,
        "e": 15,
        "f": "12",
        "g": 1500.0,
        "h": None,
        "200": "ok",
        "i": "yes",
    }


def test_yaml_merge_keys_keep_local_values() -> None:
    text = "base: &b {x: 1, y: 2}\nother: &o {z: 3, y: 9}\nitem:\n  <<: [*b, *o]\n  x: 5"
    root = parse_yaml(text, DEFAULT_LIMITS).root
    assert isinstance(root, dict)
    assert root["item"] == {"x": 5, "y": 2, "z": 3}


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a: 1\na: 2", "duplicate key 'a'"),
        ("a: !!python/object/apply:os.system ['echo hi']", "not allowed"),
        ("a: !custom 1", "not allowed"),
        ("a: .inf", "not a JSON number"),
        ("a: 1e999", "out of range"),
        ("a: 1\n---\nb: 2", "only one YAML document"),
        ("a: &x [*x]", "contains itself"),
        ("a: *missing", "undefined"),
        ("? [1, 2]\n: 3", "plain scalars"),
        ("<<: 3", "needs a mapping"),
        ("a: [1, 2", "invalid YAML"),
        ("", "empty"),
        ("# only a comment", "empty"),
    ],
)
def test_yaml_problems_are_reported(text: str, message: str) -> None:
    with pytest.raises(DocumentError, match=message.replace("(", r"\(")):
        parse_yaml(text, DEFAULT_LIMITS)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('{"a": 1, "a": 2}', "duplicate key"),
        ('{"a": NaN}', "line 1"),
        ('{\n"a": 1,\n}', "line 3"),
        ('["\\ud800"]', "surrogate"),
        ('["\\x"]', "invalid escape"),
        ("[1] 2", "end of the file"),
        ("", "the file ends"),
        ("[" + "9" * 5000 + "]", "too many digits"),
    ],
)
def test_json_problems_are_reported(text: str, message: str) -> None:
    with pytest.raises(DocumentError, match=message):
        parse_json(text, DEFAULT_LIMITS)


def alias_bomb(levels: int, width: int) -> str:
    lines = ["l0: &l0 [x]"]
    for level in range(1, levels):
        aliases = ", ".join([f"*l{level - 1}"] * width)
        lines.append(f"l{level}: &l{level} [{aliases}]")
    return "\n".join(lines)


@pytest.mark.parametrize(
    "text",
    [
        alias_bomb(40, 9),
        "a: " + "[" * 100_000,
        "a: " + "{b: " * 100_000,
        "- " * 50_000 + "x",
        "\n".join(" " * depth + "k:" for depth in range(3000)),
    ],
)
def test_hostile_yaml_is_refused_quickly(text: str) -> None:
    started = time.perf_counter()
    with pytest.raises(DriftwatchError, match=r"nest|expand"):
        parse_yaml(text, DEFAULT_LIMITS)
    assert time.perf_counter() - started < 5


def test_alias_chains_cannot_hide_depth() -> None:
    lines = ["a0: &a0 [x]"] + [f"a{i}: &a{i} [*a{i - 1}]" for i in range(1, 400)]
    with pytest.raises(LimitError, match="nests deeper"):
        parse_yaml("\n".join(lines), DEFAULT_LIMITS)


@pytest.mark.parametrize("text", ["[" * 1_000_000, '{"a":' * 1_000_000])
def test_hostile_json_is_refused_quickly(text: str) -> None:
    started = time.perf_counter()
    with pytest.raises(LimitError, match="deeper"):
        parse_json(text, DEFAULT_LIMITS)
    assert time.perf_counter() - started < 2


def test_oversized_and_badly_encoded_files_are_refused(tmp_path: Path) -> None:
    big = tmp_path / "big.json"
    big.write_text("[" + "1," * 500 + "1]", encoding="utf-8")
    with pytest.raises(LimitError, match="larger than"):
        load_document(str(big), Limits(max_bytes=100))
    binary = tmp_path / "bad.yaml"
    binary.write_bytes(b"\xff\xfe\x00\x01")
    with pytest.raises(DocumentError, match="UTF-8"):
        load_document(str(binary))
    with pytest.raises(DocumentError, match="cannot read"):
        load_document(str(tmp_path / "absent.yaml"))


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('swagger: "2.0"', "Swagger 2.0"),
        ("openapi: 4.0.0", "3.0.x or 3.1.x"),
        ("info: {}", "3.0.x or 3.1.x"),
        ("[]", "top level"),
        ("just text", "top level"),
    ],
)
def test_wrong_document_kinds_are_refused(text: str, message: str) -> None:
    with pytest.raises(DocumentError, match=message):
        document_from_text("api.yaml", text)


def test_references_resolve_with_escapes_and_anchors() -> None:
    document = document_from_text(
        "api.yaml",
        HEADER + "components:\n  schemas:\n    a/b~c d: {type: string, $anchor: here}\n",
    )
    expected = {"type": "string", "$anchor": "here"}
    assert document.resolve("#/components/schemas/a~1b~0c%20d", "")[0] == expected
    assert document.resolve("#here", "") == (expected, "/components/schemas/a~1b~0c d")
    assert document.line_of("/components/schemas/a~1b~0c d") == 5


@pytest.mark.parametrize(
    "reference",
    ["https://example.com/a.yaml#/x", "other.yaml#/x", "file:///etc/passwd", "//host/share"],
)
def test_references_never_leave_the_document(reference: str) -> None:
    document = document_from_text("api.yaml", HEADER)
    with pytest.raises(DocumentError, match="only local refs are allowed"):
        document.resolve(reference, "")


def test_reference_chains_that_loop_are_reported() -> None:
    text = (
        HEADER
        + "components:\n  parameters:\n"
        + "    A: {$ref: '#/components/parameters/B'}\n"
        + "    B: {$ref: '#/components/parameters/A'}\n"
    )
    document = document_from_text("api.yaml", text)
    with pytest.raises(DocumentError, match="never reaches a definition"):
        document.follow({"$ref": "#/components/parameters/A"}, "")


def test_dangling_references_name_the_line() -> None:
    document = document_from_text("api.yaml", HEADER + "paths:\n  /a:\n    $ref: '#/nope'\n")
    with pytest.raises(DocumentError, match=r"api.yaml:4: #/paths/~1a: \$ref '#/nope' points"):
        document.follow(document.lookup("/paths/~1a"), "/paths/~1a")
