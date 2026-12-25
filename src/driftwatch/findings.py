from dataclasses import dataclass, field

from driftwatch.document import Document
from driftwatch.jsontypes import Json
from driftwatch.rules import CATALOG, Rule


@dataclass(frozen=True, slots=True)
class Usage:
    operation: str
    section: str = ""
    path: str = ""


@dataclass(frozen=True, slots=True)
class Side:
    pointer: str
    line: int | None
    value: Json = None


@dataclass(slots=True)
class Finding:
    rule: Rule
    message: str
    old: Side
    new: Side
    usages: list[Usage] = field(default_factory=list)

    @property
    def first(self) -> Usage:
        return self.usages[0]


class Collector:
    def __init__(self, old: Document, new: Document) -> None:
        self._old = old
        self._new = new
        self._findings: dict[tuple[str, str, str, str], Finding] = {}

    def add(
        self,
        rule: Rule | str,
        message: str,
        usage: Usage,
        old_pointer: str,
        new_pointer: str,
        old_value: Json = None,
        new_value: Json = None,
    ) -> None:
        chosen = CATALOG[rule] if isinstance(rule, str) else rule
        key = (chosen.id, old_pointer, new_pointer, message)
        found = self._findings.get(key)
        if found is None:
            found = Finding(
                chosen,
                message,
                Side(old_pointer, self._old.line_of(old_pointer), old_value),
                Side(new_pointer, self._new.line_of(new_pointer), new_value),
            )
            self._findings[key] = found
        found.usages.append(usage)

    def sorted(self) -> list[Finding]:
        return sorted(
            self._findings.values(),
            key=lambda item: (
                -item.rule.severity,
                item.first.operation.split(" ")[-1],
                item.first.operation,
                item.first.section,
                item.first.path,
                item.rule.id,
                item.message,
            ),
        )
