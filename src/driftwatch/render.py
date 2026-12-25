import json
from collections.abc import Callable, Iterable
from importlib import resources

from driftwatch.check import CheckReport, check_to_json
from driftwatch.errors import DriftwatchError
from driftwatch.findings import Finding, Side
from driftwatch.ignores import Ignore
from driftwatch.jsontypes import JsonObject
from driftwatch.report import DocumentInfo, Report, report_to_json
from driftwatch.rules import CATALOG, Severity

_MARKER = "__DRIFTWATCH_REPORT__"
_SHOWN_USAGES = 5
_COLORS = {Severity.BREAKING: "31;1", Severity.RISKY: "33;1", Severity.SAFE: "32"}
_MARKDOWN_SPECIAL = frozenset("\\`*_{}[]<>()#+!|~@&")


def clean(text: str) -> str:
    return "".join(
        character if character.isprintable() else f"\\u{ord(character):04x}" for character in text
    )


def escape_markdown(text: str) -> str:
    return "".join(
        "\\" + character if character in _MARKDOWN_SPECIAL else character
        for character in clean(text)
    )


def to_json_text(value: JsonObject) -> str:
    return json.dumps(value, indent=2, ensure_ascii=True) + "\n"


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _where(side: Side, document: DocumentInfo) -> str:
    line = f":{side.line}" if side.line else ""
    return f"{document.name}{line} #{side.pointer}"


def _usage_lines(finding: Finding) -> list[str]:
    shown = [
        " > ".join(part for part in (usage.operation, usage.section, usage.path) if part)
        for usage in finding.usages[:_SHOWN_USAGES]
    ]
    hidden = len(finding.usages) - len(shown)
    return [*shown, f"and {hidden} more"] if hidden else shown


def _summary(report: Report) -> str:
    parts = [f"{count} {severity.label}" for severity, count in report.counts.items()]
    if report.result.ignored:
        parts.append(f"{len(report.result.ignored)} ignored")
    return ", ".join(parts)


def _verdict(report: Report) -> str:
    if report.fail_on is None:
        return "REPORTED (never fails)"
    limit = f"fails on {report.fail_on.label}"
    return f"FAILED ({limit})" if report.failed else f"PASSED ({limit})"


def _ignore_notes(report: Report) -> list[str]:
    def describe(ignore: Ignore) -> str:
        return f"{ignore.rule} on {ignore.operation} {ignore.path} ({ignore.reason})"

    return [
        *(
            f"ignore expired on {ignore.expires}: {describe(ignore)}"
            for ignore in report.result.expired
        ),
        *(f"ignore matched nothing: {describe(ignore)}" for ignore in report.result.unused),
    ]


class _Painter:
    def __init__(self, enabled: bool) -> None:
        self._enabled = enabled

    def paint(self, text: str, code: str) -> str:
        return f"\x1b[{code}m{text}\x1b[0m" if self._enabled else text


def diff_terminal(report: Report, color: bool, show_safe: bool) -> str:
    painter = _Painter(color)
    lines = [
        f"{painter.paint('driftwatch', '1')}  {clean(report.old.name)} -> {clean(report.new.name)}",
        "",
    ]
    hidden = 0
    for finding in report.result.active:
        severity = finding.rule.severity
        if severity is Severity.SAFE and not show_safe:
            hidden += 1
            continue
        tag = painter.paint(severity.label.upper().ljust(8), _COLORS[severity])
        lines.append(f"{tag}  {clean(finding.message)}  {painter.paint(finding.rule.id, '2')}")
        lines += [f"          at   {clean(text)}" for text in _usage_lines(finding)]
        lines.append(f"          old  {clean(_where(finding.old, report.old))}")
        lines.append(f"          new  {clean(_where(finding.new, report.new))}")
        lines += [f"          why  {finding.rule.why}", ""]
    if hidden:
        lines += [f"{_plural(hidden, 'safe change')} hidden; add --show-safe to list them", ""]
    lines += [f"note: {clean(note)}" for note in _ignore_notes(report)]
    lines.append(f"{_verdict(report)}: {_summary(report)}")
    return "\n".join(lines) + "\n"


def diff_markdown(report: Report) -> str:
    lines = [
        "# API change report",
        "",
        f"**{_verdict(report)}**: {_summary(report)}",
        "",
        f"Compared {escape_markdown(report.old.name)} with {escape_markdown(report.new.name)}.",
        "",
    ]
    for severity in reversed(Severity):
        findings = [item for item in report.result.active if item.rule.severity is severity]
        if not findings:
            continue
        lines += [f"## {severity.label.capitalize()} ({len(findings)})", ""]
        for finding in findings:
            lines += _markdown_finding(finding, report)
    if report.result.ignored:
        lines += [f"## Ignored ({len(report.result.ignored)})", ""]
        for item in report.result.ignored:
            reason = escape_markdown(item.ignore.reason)
            message = escape_markdown(item.finding.message)
            lines.append(f"- {message}: {reason} (until {item.ignore.expires})")
        lines.append("")
    notes = _ignore_notes(report)
    if notes:
        lines += ["## Notes", "", *(f"- {escape_markdown(note)}" for note in notes), ""]
    return "\n".join(lines)


def _markdown_finding(finding: Finding, report: Report) -> list[str]:
    places = "; ".join(escape_markdown(text) for text in _usage_lines(finding))
    old, new = _where(finding.old, report.old), _where(finding.new, report.new)
    return [
        f"- **{escape_markdown(finding.message)}** ({escape_markdown(finding.rule.id)})",
        f"  - Where: {places}",
        f"  - Old: {escape_markdown(old)}",
        f"  - New: {escape_markdown(new)}",
        f"  - Why: {finding.rule.why}",
        "",
    ]


def diff_json(report: Report) -> str:
    return to_json_text(report_to_json(report))


def diff_html(report: Report) -> str:
    asset = resources.files("driftwatch") / "assets" / "report.html"
    try:
        template = asset.read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise DriftwatchError(
            "the HTML report template is missing; run 'npm ci' and 'npm run build' in ui/"
        ) from error
    if template.count(_MARKER) != 1:
        raise DriftwatchError("the HTML report template is damaged; build ui/ again")
    data = json.dumps(report_to_json(report), ensure_ascii=True, separators=(",", ":"))
    for character in "<>&":
        data = data.replace(character, f"\\u{ord(character):04x}")
    return template.replace(_MARKER, data)


def check_json(report: CheckReport) -> str:
    return to_json_text(check_to_json(report))


def _check_summary(report: CheckReport) -> str:
    verdict = "FAILED" if report.failed else "PASSED"
    counts = f"{report.valid} valid, {report.invalid} invalid, {report.unmatched} unmatched"
    aborted = f", {report.aborted} aborted" if report.aborted else ""
    empty = (
        " (no recorded response matched the document)"
        if not (report.valid + report.invalid)
        else ""
    )
    return f"{verdict}: {counts}{aborted}{empty}"


def check_terminal(report: CheckReport, color: bool) -> str:
    painter = _Painter(color)
    lines = [f"{painter.paint('driftwatch', '1')}  check {clean(report.document.name)}", ""]
    for response in report.responses:
        if not response.issues:
            continue
        is_minor = not response.is_matched and report.allow_unmatched
        tag = painter.paint(*(("SKIPPED", "33;1") if is_minor else ("INVALID", "31;1")))
        source = response.recording.source
        lines.append(f"{tag}  {clean(response.operation)} {response.recording.status} ({source})")
        for issue in response.issues:
            place = f"{issue.path or 'body'}: " if issue.schema_pointer else ""
            lines.append(
                f"         {clean(place + issue.message)}  {painter.paint(issue.kind, '2')}"
            )
            if issue.schema_pointer:
                lines.append(f"         rule {clean(issue.schema_pointer)}")
        lines.append("")
    lines.append(_check_summary(report))
    return "\n".join(lines) + "\n"


def check_markdown(report: CheckReport) -> str:
    lines = ["# Recorded response report", "", f"**{_check_summary(report)}**", ""]
    for response in report.responses:
        if not response.issues:
            continue
        title = f"{response.operation} {response.recording.status}"
        lines += [f"## {escape_markdown(title)} ({response.recording.source})", ""]
        for issue in response.issues:
            place = f" at {escape_markdown(issue.path or 'body')}" if issue.schema_pointer else ""
            lines.append(f"- {issue.kind}{place}: {escape_markdown(issue.message)}")
        lines.append("")
    return "\n".join(lines)


def rules_terminal() -> str:
    width = max(map(len, CATALOG))
    ordered = sorted(CATALOG.values(), key=lambda rule: (-rule.severity, rule.id))
    return _lines(ordered, lambda rule: f"{rule.severity.label:<9} {rule.id:<{width}}  {rule.why}")


def _lines[T](items: Iterable[T], show: Callable[[T], str]) -> str:
    return "".join(show(item) + "\n" for item in items)
