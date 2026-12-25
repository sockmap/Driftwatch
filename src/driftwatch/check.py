from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from driftwatch.compare import (
    ApiReader,
    Located,
    Operation,
    first_known,
    media_key,
    template_shape,
    wider_media,
    wider_statuses,
)
from driftwatch.document import Document
from driftwatch.errors import DocumentError
from driftwatch.ignores import matches_glob
from driftwatch.jsonparse import parse_json
from driftwatch.jsontypes import Json, JsonObject
from driftwatch.limits import DEFAULT_LIMITS, Budget, Limits
from driftwatch.recordings import Recording, RecordingSet
from driftwatch.report import DocumentInfo
from driftwatch.validate import Mismatch, SchemaValidator

CHECK_SCHEMA = "driftwatch.check/1"
MOST_ISSUES = 20


@dataclass(frozen=True, slots=True)
class Issue:
    kind: str
    message: str
    path: str = ""
    schema_pointer: str = ""


@dataclass(frozen=True, slots=True)
class CheckedResponse:
    recording: Recording
    operation: str
    issues: list[Issue]
    is_matched: bool
    body_checked: bool


@dataclass(frozen=True, slots=True)
class CheckReport:
    document: DocumentInfo
    responses: list[CheckedResponse]
    aborted: int
    allow_unmatched: bool

    @property
    def unmatched(self) -> int:
        return sum(not response.is_matched for response in self.responses)

    @property
    def invalid(self) -> int:
        return sum(response.is_matched and bool(response.issues) for response in self.responses)

    @property
    def valid(self) -> int:
        return len(self.responses) - self.unmatched - self.invalid

    @property
    def failed(self) -> bool:
        nothing_checked = self.valid + self.invalid == 0
        return (
            self.invalid > 0 or nothing_checked or (self.unmatched > 0 and not self.allow_unmatched)
        )


@dataclass(frozen=True, slots=True)
class _Route:
    template: str
    segments: tuple[str, ...]
    item: Located

    def accepts(self, segments: list[str]) -> bool:
        return len(segments) == len(self.segments) and all(
            _segment_fits(wanted, given)
            for wanted, given in zip(self.segments, segments, strict=True)
        )


def _segment_fits(wanted: str, given: str) -> bool:
    if "{}" not in wanted:
        return wanted == given
    return bool(given) and matches_glob(wanted.replace("{}", "*"), given)


def _is_json(media: str) -> bool:
    kind = media.split(";")[0]
    return kind.endswith(("/json", "+json"))


class ResponseChecker:
    def __init__(self, document: Document, limits: Limits = DEFAULT_LIMITS) -> None:
        self._document = document
        self._limits = limits
        self._reader = ApiReader(document)
        self._validator = SchemaValidator(document, limits)
        self._budget = Budget(limits.max_work)
        self._bases = self._base_paths()
        routes = [
            _Route(template, tuple(template_shape(template).split("/")), item)
            for template, item in self._reader.paths.items()
        ]
        self._routes = sorted(
            routes, key=lambda route: ["{}" in segment for segment in route.segments]
        )

    def run(self, recorded: RecordingSet, allow_unmatched: bool = False) -> CheckReport:
        return CheckReport(
            DocumentInfo.of(self._document),
            [self._check(recording) for recording in recorded.recordings],
            recorded.aborted,
            allow_unmatched,
        )

    def _base_paths(self) -> list[str]:
        document = self._document
        bases = {""}
        for index, raw in enumerate(document.array_at(document.root, "servers", "")):
            pointer = f"/servers/{index}"
            server = document.object(raw, pointer)
            url = document.text_at(server, "url", pointer)
            variables = document.object_at(server, "variables", pointer)
            for name, variable in variables.items():
                value = document.object(variable, pointer).get("default", "")
                url = url.replace("{" + name + "}", str(value))
            try:
                bases.add(urlsplit(url).path.rstrip("/"))
            except ValueError as error:
                raise document.error(pointer, "the server URL is invalid") from error
        return sorted(bases, key=len, reverse=True)

    def _find_route(self, path: str) -> _Route | None:
        for base in self._bases:
            if not path.startswith(base + "/"):
                continue
            segments = [unquote(segment) for segment in path[len(base) :].split("/")]
            for route in self._routes:
                self._budget.spend(1 + len(segments))
                if route.accepts(segments):
                    return route
        return None

    def _check(self, recording: Recording) -> CheckedResponse:
        method = recording.method.upper()
        route = self._find_route(recording.path)
        if route is None:
            issue = Issue("undocumented-path", f"no documented path fits {recording.path}")
            return CheckedResponse(recording, f"{method} {recording.path}", [issue], False, False)
        label = f"{method} {route.template}"
        operation = self._reader.operations(route.item, route.template).get(recording.method)
        if operation is None:
            issue = Issue("undocumented-method", f"{method} is not documented for the path")
            return CheckedResponse(recording, label, [issue], False, False)
        issues, body_checked = self._check_operation(operation, recording)
        return CheckedResponse(recording, label, issues, True, body_checked)

    def _check_operation(
        self, operation: Operation, recording: Recording
    ) -> tuple[list[Issue], bool]:
        responses = self._reader.named(operation.raw, "responses", operation.pointer)
        status = first_known(wider_statuses(recording.status), responses)
        if status is None:
            message = f"status {recording.status} is not documented"
            return [Issue("undocumented-status", message)], False
        issues = self._check_headers(responses[status], recording)
        if recording.method == "head":
            return issues, False
        body_issues, body_checked = self._check_body(responses[status], recording)
        return issues + body_issues, body_checked

    def _check_headers(self, response: Located, recording: Recording) -> list[Issue]:
        issues: list[Issue] = []
        for name, header in self._reader.headers(*response).items():
            text = recording.headers.get(name)
            if text is None:
                if header[0].get("required") is True:
                    issues.append(Issue("missing-header", f"required header {name} is missing"))
                continue
            if "schema" not in header[0]:
                continue
            side = self._reader.schema_side(header)
            attempts = [
                self._validator.validate(side.raws[0], side.pointer, value)
                for value in _header_values(text)
            ]
            if all(attempts):
                issues.extend(_issues("header-mismatch", attempts[0], f"header {name}: "))
        return issues

    def _check_body(self, response: Located, recording: Recording) -> tuple[list[Issue], bool]:
        contents = self._reader.contents(*response)
        if not recording.has_body:
            if contents and not recording.is_truncated:
                return [Issue("missing-body", "a body is documented but none was sent")], False
            return [], False
        if not contents:
            return [Issue("undocumented-body", "a body was sent but none is documented")], False
        media = media_key(recording.media_type)
        partner = first_known(wider_media(media), contents) or first_known(
            wider_media(media.split(";")[0]), contents
        )
        if partner is None:
            message = f"media type {media or 'unknown'} is not documented"
            return [Issue("undocumented-media-type", message)], False
        if not _is_json(media):
            return [], False
        body = recording.body
        if recording.text is not None:
            try:
                body = parse_json(recording.text, self._limits).root
            except DocumentError as error:
                return [Issue("invalid-json", f"the body is not valid JSON: {error}")], True
        side = self._reader.schema_side(contents[partner])
        mismatches = self._validator.validate(side.raws[0], side.pointer, body)
        return _issues("schema-mismatch", mismatches), True


def _header_values(text: str) -> list[Json]:
    values: list[Json] = [text]
    try:
        parsed = parse_json(text, DEFAULT_LIMITS).root
    except DocumentError:
        parsed = None
    if isinstance(parsed, bool | int | float):
        values.append(parsed)
    values.append([part.strip() for part in text.split(",")])
    return values


def _issues(kind: str, mismatches: list[Mismatch], prefix: str = "") -> list[Issue]:
    issues = [
        Issue(kind, prefix + item.message, item.path, "#" + item.schema_pointer)
        for item in mismatches[:MOST_ISSUES]
    ]
    if len(mismatches) > MOST_ISSUES:
        issues.append(Issue(kind, f"{len(mismatches) - MOST_ISSUES} more mismatches"))
    return issues


def check_to_json(report: CheckReport) -> JsonObject:
    return {
        "schema": CHECK_SCHEMA,
        "passed": not report.failed,
        "document": {
            "file": report.document.name,
            "title": report.document.title,
            "version": report.document.api_version,
            "openapi": report.document.openapi,
        },
        "summary": {
            "valid": report.valid,
            "invalid": report.invalid,
            "unmatched": report.unmatched,
            "aborted": report.aborted,
        },
        "responses": [_response_json(response) for response in report.responses],
    }


def _response_json(response: CheckedResponse) -> JsonObject:
    return {
        "source": response.recording.source,
        "operation": response.operation,
        "status": response.recording.status,
        "matched": response.is_matched,
        "bodyChecked": response.body_checked,
        "issues": [
            {
                "kind": issue.kind,
                "message": issue.message,
                "path": issue.path,
                "schemaPointer": issue.schema_pointer,
            }
            for issue in response.issues
        ],
    }
