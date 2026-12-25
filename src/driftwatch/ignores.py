from dataclasses import dataclass
from datetime import date

from driftwatch.document import parse_text, read_text
from driftwatch.errors import ConfigError, DriftwatchError
from driftwatch.findings import Finding, Usage
from driftwatch.jsontypes import Json, JsonObject
from driftwatch.rules import CATALOG

_FIELDS = frozenset({"rule", "operation", "path", "reason", "expires"})


def matches_glob(pattern: str, text: str) -> bool:
    first, *rest = pattern.split("*")
    if not rest:
        return pattern == text
    if not text.startswith(first):
        return False
    position = len(first)
    for part in rest[:-1]:
        found = text.find(part, position)
        if found < 0:
            return False
        position = found + len(part)
    return len(text) - position >= len(rest[-1]) and text.endswith(rest[-1])


@dataclass(frozen=True, slots=True)
class Ignore:
    rule: str
    operation: str
    path: str
    reason: str
    expires: date

    def is_expired(self, today: date) -> bool:
        return today > self.expires

    def matches(self, finding: Finding, usage: Usage) -> bool:
        return (
            matches_glob(self.rule, finding.rule.id)
            and matches_glob(self.operation, usage.operation)
            and matches_glob(self.path, usage.path)
        )


@dataclass(frozen=True, slots=True)
class IgnoredFinding:
    finding: Finding
    ignore: Ignore


@dataclass(frozen=True, slots=True)
class IgnoreResult:
    active: list[Finding]
    ignored: list[IgnoredFinding]
    expired: list[Ignore]
    unused: list[Ignore]


def load_ignores(source: str) -> list[Ignore]:
    try:
        root = parse_text(source, read_text(source)).root
    except DriftwatchError as error:
        raise ConfigError(str(error)) from error
    if not isinstance(root, dict) or set(root) - {"ignores"}:
        raise ConfigError(f"{source}: the only top-level key allowed is 'ignores'")
    entries = root.get("ignores") or []
    if not isinstance(entries, list):
        raise ConfigError(f"{source}: 'ignores' must be a list")
    return [_read_ignore(entry, f"{source}: ignore {i}") for i, entry in enumerate(entries, 1)]


def _read_ignore(entry: Json, place: str) -> Ignore:
    if not isinstance(entry, dict):
        raise ConfigError(f"{place}: expected a mapping")
    unknown = sorted(set(entry) - _FIELDS)
    if unknown:
        raise ConfigError(f"{place}: unknown field {unknown[0]!r}")
    rule = _text(entry, "rule", place)
    if not any(matches_glob(rule, known) for known in CATALOG):
        raise ConfigError(f"{place}: no rule is called {rule!r}; run 'driftwatch rules'")
    return Ignore(
        rule=rule,
        operation=_text(entry, "operation", place, "*"),
        path=_text(entry, "path", place, "*"),
        reason=_text(entry, "reason", place),
        expires=parse_day(_text(entry, "expires", place), place),
    )


def _text(entry: JsonObject, key: str, place: str, fallback: str | None = None) -> str:
    value = entry.get(key, fallback)
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{place}: '{key}' is needed and must be text")
    return value


def parse_day(text: str, place: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ConfigError(f"{place}: {text!r} is not a date like 2026-01-31") from None


def apply_ignores(findings: list[Finding], ignores: list[Ignore], today: date) -> IgnoreResult:
    current = [ignore for ignore in ignores if not ignore.is_expired(today)]
    used: set[int] = set()
    active: list[Finding] = []
    ignored: list[IgnoredFinding] = []
    for finding in findings:
        kept: list[Usage] = []
        dropped: dict[int, list[Usage]] = {}
        for usage in finding.usages:
            index = _first_match(current, finding, usage)
            if index is None:
                kept.append(usage)
            else:
                dropped.setdefault(index, []).append(usage)
        for index, usages in dropped.items():
            used.add(index)
            ignored.append(IgnoredFinding(_with_usages(finding, usages), current[index]))
        if kept:
            active.append(_with_usages(finding, kept))
    return IgnoreResult(
        active,
        ignored,
        [ignore for ignore in ignores if ignore.is_expired(today)],
        [ignore for index, ignore in enumerate(current) if index not in used],
    )


def _first_match(ignores: list[Ignore], finding: Finding, usage: Usage) -> int | None:
    return next((i for i, ignore in enumerate(ignores) if ignore.matches(finding, usage)), None)


def _with_usages(finding: Finding, usages: list[Usage]) -> Finding:
    return Finding(finding.rule, finding.message, finding.old, finding.new, usages)
