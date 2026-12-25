import io
import json
from datetime import date
from pathlib import Path

import pytest

from driftwatch.cli import main
from driftwatch.ignores import matches_glob
from driftwatch.render import escape_markdown
from driftwatch.rules import CATALOG

OLD = """\
openapi: 3.1.0
info: {title: Shop, version: "1"}
paths:
  /orders/{id}:
    get:
      responses:
        "200":
          description: ok
          content:
            application/json:
              schema: {$ref: "#/components/schemas/Order"}
    delete:
      responses: {"204": {description: gone}}
components:
  schemas:
    Order:
      type: object
      required: [id, total]
      properties:
        id: {type: string}
        total: {type: integer}
"""
NEW = OLD.replace("total: {type: integer}", "total: {type: string}").replace(
    '    delete:\n      responses: {"204": {description: gone}}\n', ""
)
SAFE = OLD.replace("id: {type: string}", "id: {type: string}\n        note: {type: string}")
RISKY = OLD.replace("info:", "servers: []\ninfo:").replace(
    "servers: []", 'servers: [{url: "https://b.test"}]'
)
RISKY_OLD = RISKY.replace("b.test", "a.test")


@pytest.fixture(autouse=True)
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    for name, text in {
        "old.yaml": OLD,
        "new.yaml": NEW,
        "safe.yaml": SAFE,
        "risky.yaml": RISKY,
        "risky-old.yaml": RISKY_OLD,
    }.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    return tmp_path


def ignore_file(path: Path, *rules: str, expires: str = "2026-06-30") -> None:
    entries = "".join(
        f"  - rule: {rule}\n    reason: agreed with the app team\n    expires: {expires}\n"
        for rule in rules
    )
    path.write_text("ignores:\n" + entries, encoding="utf-8")


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (["old.yaml", "old.yaml"], 0),
        (["old.yaml", "safe.yaml"], 0),
        (["old.yaml", "new.yaml"], 1),
        (["old.yaml", "new.yaml", "--fail-on", "never"], 0),
        (["risky-old.yaml", "risky.yaml"], 0),
        (["risky-old.yaml", "risky.yaml", "--fail-on", "risky"], 1),
        (["old.yaml", "missing.yaml"], 2),
        (["-", "-"], 2),
        (["old.yaml", "new.yaml", "--config", "missing.yml"], 2),
        (["old.yaml", "new.yaml", "--as-of", "tomorrow"], 2),
        (["old.yaml", "new.yaml", "-o", "no/such/folder.txt"], 2),
    ],
)
def test_exit_codes(arguments: list[str], expected: int) -> None:
    assert main(["diff", *arguments]) == expected


def test_usage_errors_exit_with_two() -> None:
    with pytest.raises(SystemExit) as stopped:
        main(["diff", "old.yaml"])
    assert stopped.value.code == 2


def test_terminal_report(capsys: pytest.CaptureFixture[str]) -> None:
    main(["diff", "old.yaml", "new.yaml"])
    output = capsys.readouterr().out
    assert "BREAKING  type changed from integer to string  response-type-changed" in output
    assert "at   GET /orders/{id} > response 200 application/json > total" in output
    assert "old  old.yaml:21 #/components/schemas/Order/properties/total/type" in output
    assert "FAILED (fails on breaking): 2 breaking, 0 risky, 0 safe" in output
    assert "\x1b" not in output


def test_safe_changes_are_counted_and_shown_on_request(capsys: pytest.CaptureFixture[str]) -> None:
    main(["diff", "old.yaml", "safe.yaml"])
    assert "1 safe change hidden" in capsys.readouterr().out
    main(["diff", "old.yaml", "safe.yaml", "--show-safe"])
    assert 'SAFE      optional property "note" was added' in capsys.readouterr().out


def test_json_report(capsys: pytest.CaptureFixture[str]) -> None:
    main(["diff", "old.yaml", "new.yaml", "--format", "json", "--as-of", "2026-01-02"])
    report = json.loads(capsys.readouterr().out)
    assert report["schema"] == "driftwatch.diff/1"
    assert report["asOf"] == "2026-01-02"
    assert report["passed"] is False
    assert report["summary"] == {"breaking": 2, "risky": 0, "safe": 0, "ignored": 0}
    assert {finding["rule"] for finding in report["findings"]} == {
        "operation-removed",
        "response-type-changed",
    }


def test_format_follows_the_output_file(workspace: Path) -> None:
    main(["diff", "old.yaml", "new.yaml", "-o", "report.md"])
    main(["diff", "old.yaml", "new.yaml", "-o", "report.json"])
    main(["diff", "old.yaml", "new.yaml", "-o", "report.html"])
    assert (workspace / "report.md").read_text(encoding="utf-8").startswith("# API change report")
    assert json.loads((workspace / "report.json").read_text(encoding="utf-8"))["passed"] is False
    assert (workspace / "report.html").read_text(encoding="utf-8").startswith("<!doctype html>")


def test_html_report_is_self_contained_and_cannot_be_broken_out_of(workspace: Path) -> None:
    attack = "</script><script>alert(1)</script><!--"
    hostile = SAFE.replace("note:", json.dumps(attack) + ":")
    (workspace / "hostile.yaml").write_text(hostile, encoding="utf-8")
    assert main(["diff", "old.yaml", "hostile.yaml", "-o", "report.html"]) == 0
    page = (workspace / "report.html").read_text(encoding="utf-8")
    assert attack not in page
    assert "\\u003c/script\\u003e\\u003cscript\\u003ealert(1)" in page
    assert "default-src 'none'" in page
    assert "<link" not in page
    assert " src=" not in page.split("<script", 1)[0]


def test_ignored_findings_stop_failing_until_they_expire(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ignore_file(workspace / ".driftwatch.yml", "operation-removed", "response-type-*")
    assert main(["diff", "old.yaml", "new.yaml", "--as-of", "2026-06-30"]) == 0
    assert "0 breaking, 0 risky, 0 safe, 2 ignored" in capsys.readouterr().out
    assert main(["diff", "old.yaml", "new.yaml", "--as-of", "2026-07-01"]) == 1
    assert "note: ignore expired on 2026-06-30: operation-removed" in capsys.readouterr().out


def test_unused_ignores_are_mentioned(workspace: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ignore_file(workspace / "rules.yml", "path-removed", expires=date.max.isoformat())
    main(["diff", "old.yaml", "new.yaml", "--config", "rules.yml"])
    assert "note: ignore matched nothing: path-removed" in capsys.readouterr().out


def test_ignore_for_one_operation_keeps_the_other_uses(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    extra = """\
  /orders:
    get:
      responses:
        "200":
          description: ok
          content:
            application/json:
              schema: {type: array, items: {$ref: "#/components/schemas/Order"}}
components:
"""
    for name in ("old.yaml", "new.yaml"):
        source = workspace / name
        text = source.read_text(encoding="utf-8").replace("components:\n", extra)
        source.write_text(text, encoding="utf-8")
    (workspace / "rules.yml").write_text(
        "ignores:\n  - {rule: '*', operation: 'GET /orders', path: '[].total', "
        "reason: list is internal, expires: 2026-06-30}\n",
        encoding="utf-8",
    )
    options = ["--config", "rules.yml", "--as-of", "2026-01-01", "--format", "json"]
    assert main(["diff", "old.yaml", "new.yaml", *options]) == 1
    report = json.loads(capsys.readouterr().out)
    kept = next(item for item in report["findings"] if item["rule"] == "response-type-changed")
    assert [usage["operation"] for usage in kept["usages"]] == ["GET /orders/{id}"]
    assert [usage["path"] for usage in report["ignored"][0]["usages"]] == ["[].total"]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("ignores: 3", "must be a list"),
        ("ignore: []", "only top-level key"),
        ("ignores: [3]", "expected a mapping"),
        ("ignores: [{rule: path-removed, reason: x}]", "'expires' is needed"),
        ("ignores: [{rule: path-removed, expires: 2026-01-01}]", "'reason' is needed"),
        ("ignores: [{rule: path-removed, reason: x, expires: soon}]", "not a date"),
        ("ignores: [{rule: path-gone, reason: x, expires: 2026-01-01}]", "no rule is called"),
        ("ignores: [{rul: x}]", "unknown field 'rul'"),
        ("ignores: [", "invalid YAML"),
    ],
)
def test_bad_ignore_files_are_refused(
    workspace: Path, capsys: pytest.CaptureFixture[str], text: str, message: str
) -> None:
    (workspace / ".driftwatch.yml").write_text(text, encoding="utf-8")
    assert main(["diff", "old.yaml", "new.yaml"]) == 2
    assert message in capsys.readouterr().err


def test_document_from_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    class Input:
        buffer = io.BytesIO(OLD.encode())

    monkeypatch.setattr("sys.stdin", Input)
    assert main(["diff", "-", "new.yaml"]) == 1


def test_control_characters_never_reach_the_terminal(
    workspace: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    hostile = SAFE.replace("note:", '"\\e[2Jgone":')
    (workspace / "hostile.yaml").write_text(hostile, encoding="utf-8")
    main(["diff", "old.yaml", "hostile.yaml", "--show-safe"])
    assert "\x1b" not in capsys.readouterr().out


def test_check_command(workspace: Path, capsys: pytest.CaptureFixture[str]) -> None:
    entry = {"method": "GET", "path": "/orders/1", "status": 200, "body": {"id": "1", "total": 5}}
    recording = workspace / "recording.json"
    recording.write_text(json.dumps({"responses": [entry]}), encoding="utf-8")
    assert main(["check", "old.yaml", "recording.json"]) == 0
    assert "PASSED: 1 valid, 0 invalid, 0 unmatched" in capsys.readouterr().out
    assert main(["check", "new.yaml", "recording.json"]) == 1
    assert "/total: expected string, found integer 5" in capsys.readouterr().out
    assert main(["check", "new.yaml", "recording.json", "--format", "json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["responses"][0]["issues"][0]["path"] == "/total"
    assert main(["check", "new.yaml", "recording.json", "--format", "markdown"]) == 1
    assert "- schema-mismatch at /total: expected string" in capsys.readouterr().out
    assert main(["check", "new.yaml", "recording.json", "-o", "report.html"]) == 2


def test_rules_command_lists_the_catalog(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["rules"]) == 0
    assert len(capsys.readouterr().out.splitlines()) == len(CATALOG)


@pytest.mark.parametrize(
    ("pattern", "text", "expected"),
    [
        ("*", "", True),
        ("a*c", "abc", True),
        ("a*c", "ac", True),
        ("ab*bc", "abc", False),
        ("*[].x", "items[].x", True),
        ("GET /a/*", "GET /b/1", False),
        ("a*b*c", "aXbYc", True),
        ("a*b*c", "acb", False),
    ],
)
def test_glob(pattern: str, text: str, expected: bool) -> None:
    assert matches_glob(pattern, text) is expected


def test_markdown_is_escaped() -> None:
    assert escape_markdown("<b>|`x`\n") == "\\<b\\>\\|\\`x\\`\\\\u000a"
