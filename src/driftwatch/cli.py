import argparse
import os
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from driftwatch import __version__, render
from driftwatch.check import ResponseChecker
from driftwatch.compare import compare_documents
from driftwatch.document import load_document
from driftwatch.errors import ConfigError, DriftwatchError
from driftwatch.ignores import apply_ignores, load_ignores, parse_day
from driftwatch.recordings import load_recordings
from driftwatch.report import DocumentInfo, Report
from driftwatch.rules import Severity

DEFAULT_CONFIG = ".driftwatch.yml"
_EXIT_CODES = "exit codes: 0 passed, 1 failed the check, 2 bad input or usage"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="driftwatch",
        description="Catches breaking changes between two OpenAPI documents.",
        epilog=_EXIT_CODES,
    )
    parser.add_argument("--version", action="version", version=f"driftwatch {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    diff = commands.add_parser("diff", help="compare two OpenAPI documents", epilog=_EXIT_CODES)
    diff.add_argument("old", help="the document clients use today, or - for stdin")
    diff.add_argument("new", help="the document you want to ship, or - for stdin")
    diff.add_argument("--format", choices=("terminal", "json", "markdown", "html"))
    diff.add_argument("--fail-on", choices=("breaking", "risky", "never"), default="breaking")
    diff.add_argument("--config", help=f"ignore rules (default: {DEFAULT_CONFIG} if it exists)")
    diff.add_argument("--as-of", metavar="DATE", help="judge expiry dates as of this day")
    diff.add_argument("--show-safe", action="store_true", help="list safe changes as well")
    _add_output_options(diff)

    check = commands.add_parser(
        "check", help="validate recorded responses against a document", epilog=_EXIT_CODES
    )
    check.add_argument("document", help="the OpenAPI document, or - for stdin")
    check.add_argument("recording", help="a HAR file or a driftwatch recording")
    check.add_argument("--format", choices=("terminal", "json", "markdown"))
    check.add_argument(
        "--allow-unmatched", action="store_true", help="accept calls the document does not cover"
    )
    _add_output_options(check)

    commands.add_parser("rules", help="list every rule with its severity and reason")
    return parser


def _add_output_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-o", "--output", help="write the report to a file")
    parser.add_argument("--no-color", action="store_true", help="never use terminal colors")


def _wants_color(options: argparse.Namespace) -> bool:
    return (
        not options.no_color
        and options.output is None
        and "NO_COLOR" not in os.environ
        and sys.stdout.isatty()
    )


def _format_for(options: argparse.Namespace) -> str:
    if options.format:
        return str(options.format)
    suffix = Path(options.output or "").suffix.lower()
    return {".json": "json", ".md": "markdown", ".html": "html"}.get(suffix, "terminal")


def _write(options: argparse.Namespace, text: str) -> None:
    if options.output is None:
        sys.stdout.buffer.write(text.encode("utf-8"))
        sys.stdout.buffer.flush()
        return
    try:
        Path(options.output).write_text(text, encoding="utf-8", newline="\n")
    except OSError as error:
        raise DriftwatchError(f"cannot write {options.output}: {error.strerror}") from error


def _config_source(options: argparse.Namespace) -> str | None:
    if options.config is not None:
        return str(options.config)
    return DEFAULT_CONFIG if Path(DEFAULT_CONFIG).is_file() else None


def _today(options: argparse.Namespace) -> date:
    if options.as_of is None:
        return datetime.now(UTC).date()
    return parse_day(options.as_of, "--as-of")


def _refuse_double_stdin(first: str, second: str) -> None:
    if first == second == "-":
        raise ConfigError("only one of the two inputs can come from stdin")


def run_diff(options: argparse.Namespace) -> int:
    _refuse_double_stdin(options.old, options.new)
    today = _today(options)
    config = _config_source(options)
    ignores = load_ignores(config) if config is not None else []
    old, new = load_document(options.old), load_document(options.new)
    result = apply_ignores(compare_documents(old, new), ignores, today)
    fail_on = None if options.fail_on == "never" else Severity[options.fail_on.upper()]
    report = Report(DocumentInfo.of(old), DocumentInfo.of(new), result, today, fail_on)
    match _format_for(options):
        case "json":
            text = render.diff_json(report)
        case "markdown":
            text = render.diff_markdown(report)
        case "html":
            text = render.diff_html(report)
        case _:
            text = render.diff_terminal(report, _wants_color(options), options.show_safe)
    _write(options, text)
    return int(report.failed)


def run_check(options: argparse.Namespace) -> int:
    _refuse_double_stdin(options.document, options.recording)
    checker = ResponseChecker(load_document(options.document))
    report = checker.run(load_recordings(options.recording), options.allow_unmatched)
    match _format_for(options):
        case "json":
            text = render.check_json(report)
        case "markdown":
            text = render.check_markdown(report)
        case "html":
            raise ConfigError("check reports have no HTML format; use json or markdown")
        case _:
            text = render.check_terminal(report, _wants_color(options))
    _write(options, text)
    return int(report.failed)


def run_rules() -> int:
    sys.stdout.write(render.rules_terminal())
    return 0


def main(arguments: list[str] | None = None) -> int:
    options = build_parser().parse_args(arguments)
    try:
        if options.command == "diff":
            return run_diff(options)
        if options.command == "check":
            return run_check(options)
        return run_rules()
    except (DriftwatchError, RecursionError, MemoryError) as error:
        reason = str(error) or type(error).__name__
        sys.stderr.write(f"driftwatch: {render.clean(reason)}\n")
        return 2
