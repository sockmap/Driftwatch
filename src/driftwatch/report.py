from collections import Counter
from dataclasses import dataclass
from datetime import date

from driftwatch.document import Document
from driftwatch.findings import Finding, Side, Usage
from driftwatch.ignores import Ignore, IgnoreResult
from driftwatch.jsontypes import Json, JsonObject, preview
from driftwatch.rules import Severity

DIFF_SCHEMA = "driftwatch.diff/1"
MOST_USAGES = 100
_LONGEST_VALUE = 400


@dataclass(frozen=True, slots=True)
class DocumentInfo:
    name: str
    title: str
    api_version: str
    openapi: str

    @staticmethod
    def of(document: Document) -> "DocumentInfo":
        return DocumentInfo(document.name, document.title, document.api_version, document.version)


@dataclass(frozen=True, slots=True)
class Report:
    old: DocumentInfo
    new: DocumentInfo
    result: IgnoreResult
    as_of: date
    fail_on: Severity | None

    @property
    def counts(self) -> dict[Severity, int]:
        counted = Counter(finding.rule.severity for finding in self.result.active)
        return {severity: counted[severity] for severity in reversed(Severity)}

    @property
    def failed(self) -> bool:
        if self.fail_on is None:
            return False
        return any(finding.rule.severity >= self.fail_on for finding in self.result.active)


def report_to_json(report: Report) -> JsonObject:
    result = report.result
    return {
        "schema": DIFF_SCHEMA,
        "asOf": report.as_of.isoformat(),
        "failOn": report.fail_on.label if report.fail_on is not None else "never",
        "passed": not report.failed,
        "old": _document_json(report.old),
        "new": _document_json(report.new),
        "summary": {
            **{severity.label: count for severity, count in report.counts.items()},
            "ignored": len(result.ignored),
        },
        "findings": [_finding_json(finding) for finding in result.active],
        "ignored": [
            {**_finding_json(item.finding), "ignore": _ignore_json(item.ignore)}
            for item in result.ignored
        ],
        "expiredIgnores": [_ignore_json(ignore) for ignore in result.expired],
        "unusedIgnores": [_ignore_json(ignore) for ignore in result.unused],
    }


def _document_json(info: DocumentInfo) -> JsonObject:
    return {
        "file": info.name,
        "title": info.title,
        "version": info.api_version,
        "openapi": info.openapi,
    }


def _finding_json(finding: Finding) -> JsonObject:
    return {
        "rule": finding.rule.id,
        "severity": finding.rule.severity.label,
        "message": finding.message,
        "why": finding.rule.why,
        "old": _side_json(finding.old),
        "new": _side_json(finding.new),
        "usageCount": len(finding.usages),
        "usages": [_usage_json(usage) for usage in finding.usages[:MOST_USAGES]],
    }


def _side_json(side: Side) -> JsonObject:
    return {"pointer": "#" + side.pointer, "line": side.line, "value": _bounded(side.value)}


def _bounded(value: Json) -> Json:
    if isinstance(value, bool | int | float) or value is None:
        return value
    text = preview(value, _LONGEST_VALUE)
    return value if len(text) < _LONGEST_VALUE else text


def _usage_json(usage: Usage) -> JsonObject:
    return {"operation": usage.operation, "section": usage.section, "path": usage.path}


def _ignore_json(ignore: Ignore) -> JsonObject:
    return {
        "rule": ignore.rule,
        "operation": ignore.operation,
        "path": ignore.path,
        "reason": ignore.reason,
        "expires": ignore.expires.isoformat(),
    }
