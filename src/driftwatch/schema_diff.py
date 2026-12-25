from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from fractions import Fraction

from driftwatch.jsontypes import Json, canonical, json_type, preview
from driftwatch.limits import Budget
from driftwatch.rules import Direction, Rule, schema_rule
from driftwatch.schema import (
    OPAQUE_KEYWORDS,
    Bound,
    Branch,
    Node,
    Property,
    SchemaReader,
    Union,
    View,
    ViewKey,
)

type PairKey = tuple[Direction, ViewKey, ViewKey, bool]
type MatchedBranch = tuple[int, Branch, Branch]
type Identify = Callable[[Branch], str | None]

_WIDER_FORMAT = {"int32": "int64", "float": "double"}
_TYPE_OF_SIZE = {"Length": "string", "Items": "array", "Properties": "object"}
_MOST_ENUM_FINDINGS = 20
_UNION_NESTING = 3
_ANYTHING = Property((True,), "")


@dataclass(frozen=True, slots=True)
class SchemaChange:
    rule: Rule
    message: str
    old_pointer: str
    new_pointer: str
    old_value: Json = None
    new_value: Json = None
    suffix: str = ""


@dataclass(slots=True)
class _Pair:
    changes: list[SchemaChange]
    edges: list[tuple[str, PairKey]]


@dataclass(frozen=True, slots=True)
class Reached:
    change: SchemaChange
    path: str


def path_name(name: str) -> str:
    simple = name.replace("_", "a").replace("-", "a").replace("$", "a").isalnum()
    return f".{name}" if simple else f"[{canonical(name)}]"


def effective_types(node: Node) -> frozenset[str] | None:
    if node.types is not None or node.unions:
        return node.types
    if node.properties or node.required or node.extra or node.closed:
        return frozenset({"object"})
    if node.items or node.prefix:
        return frozenset({"array"})
    return None


def is_unconstrained(node: Node) -> bool:
    return not node.never and not node.unions and effective_types(node) is None


def show_types(node: Node) -> str:
    if node.never:
        return "nothing"
    types = effective_types(node)
    if types is None:
        return "any type"
    shown = types - {"integer"} if "number" in types else types
    return " or ".join(sorted(shown)) or "null"


class SchemaComparer:
    def __init__(self, old: SchemaReader, new: SchemaReader, budget: Budget) -> None:
        self._old = old
        self._new = new
        self._budget = budget
        self._pairs: dict[PairKey, _Pair] = {}
        self._pending: deque[tuple[PairKey, View, View]] = deque()
        self._productive: set[PairKey] | None = None
        self._reached: dict[PairKey, list[Reached]] = {}

    def register(self, direction: Direction, old: Property, new: Property) -> PairKey:
        key = self.link(direction, old, new)
        while self._pending:
            pair_key, old_view, new_view = self._pending.popleft()
            self._pairs[pair_key] = self._compare(pair_key, old_view, new_view)
            self._productive = None
        return key

    def reached_from(self, start: PairKey) -> list[Reached]:
        if start not in self._reached:
            self._reached[start] = list(self._walk(start))
        return self._reached[start]

    def _walk(self, start: PairKey) -> Iterator[Reached]:
        productive = self._productive_pairs()
        if start not in productive:
            return
        seen = {start}
        queue: deque[tuple[PairKey, str]] = deque([(start, "")])
        while queue:
            key, path = queue.popleft()
            pair = self._pairs[key]
            self._budget.spend(1 + len(pair.edges) + len(pair.changes))
            for change in pair.changes:
                yield Reached(change, (path + change.suffix).lstrip("."))
            for label, child in pair.edges:
                if child in productive and child not in seen:
                    seen.add(child)
                    queue.append((child, path + label))

    def _productive_pairs(self) -> set[PairKey]:
        if self._productive is not None:
            return self._productive
        parents: dict[PairKey, list[PairKey]] = {}
        for key, pair in self._pairs.items():
            for _, child in pair.edges:
                parents.setdefault(child, []).append(key)
        found = {key for key, pair in self._pairs.items() if pair.changes}
        pending = list(found)
        while pending:
            for parent in parents.get(pending.pop(), ()):
                if parent not in found:
                    found.add(parent)
                    pending.append(parent)
        self._productive = found
        return found

    def link(
        self, direction: Direction, old: Property, new: Property, *, null_handled: bool = False
    ) -> PairKey:
        old_view = self._old.view(old.raws, old.pointer)
        new_view = self._new.view(new.raws, new.pointer)
        key = (direction, old_view.key, new_view.key, null_handled)
        if key not in self._pairs:
            self._budget.spend()
            self._pairs[key] = _Pair([], [])
            self._pending.append((key, old_view, new_view))
        return key

    def _compare(self, key: PairKey, old: View, new: View) -> _Pair:
        comparison = _NodeComparison(self, key, (self._old, old), (self._new, new), self._budget)
        comparison.run()
        self._budget.spend(1 + len(comparison.changes) + len(comparison.edges))
        return _Pair(comparison.changes, comparison.edges)


class _NodeComparison:
    def __init__(
        self,
        comparer: SchemaComparer,
        key: PairKey,
        old: tuple[SchemaReader, View],
        new: tuple[SchemaReader, View],
        budget: Budget,
    ) -> None:
        self._comparer = comparer
        self._direction = key[0]
        self._null_handled = key[3]
        self._old_reader, old_view = old
        self._new_reader, new_view = new
        self._old = self._old_reader.node(old_view)
        self._new = self._new_reader.node(new_view)
        self._budget = budget
        self.changes: list[SchemaChange] = []
        self.edges: list[tuple[str, PairKey]] = []

    def run(self) -> None:
        if not self._compare_types():
            return
        self._compare_enum()
        self._compare_bounds()
        self._compare_sizes()
        self._compare_multiples()
        self._compare_patterns()
        self._compare_formats()
        self._compare_annotations()
        if self._both_allow("object"):
            self._compare_properties()
            self._compare_extra_properties()
            self._compare_pattern_properties()
        if self._both_allow("array"):
            self._compare_items()
        self._compare_unions()
        self._compare_opaque()

    def _report(
        self,
        change: str,
        message: str,
        old_pointer: str,
        new_pointer: str,
        old_value: Json = None,
        new_value: Json = None,
        suffix: str = "",
    ) -> None:
        self.changes.append(
            SchemaChange(
                schema_rule(self._direction, change),
                message,
                old_pointer,
                new_pointer,
                old_value,
                new_value,
                suffix,
            )
        )

    def _report_keyword(
        self, change: str, message: str, keyword: str, old_value: Json, new_value: Json
    ) -> None:
        old_pointer, new_pointer = self._old.at(keyword), self._new.at(keyword)
        self._report(change, message, old_pointer, new_pointer, old_value, new_value)

    def _link(
        self, label: str, old: Property, new: Property, *, null_handled: bool = False
    ) -> None:
        key = self._comparer.link(self._direction, old, new, null_handled=null_handled)
        self.edges.append((label, key))

    def _allows(self, node: Node, name: str) -> bool:
        types = effective_types(node)
        return not node.never and (types is None or name in types)

    def _both_allow(self, name: str) -> bool:
        return self._allows(self._old, name) and self._allows(self._new, name)

    def _compare_types(self) -> bool:
        old, new = self._old, self._new
        old_types = frozenset[str]() if old.never else effective_types(old)
        new_types = frozenset[str]() if new.never else effective_types(new)
        self._compare_nullable()
        if self._moves_into_union(old, new) or self._moves_into_union(new, old):
            return True
        old_text, new_text = show_types(old), show_types(new)
        message = f"type changed from {old_text} to {new_text}"
        if old_types != new_types:
            if old_types is None or (new_types is not None and new_types < old_types):
                change = "type-narrowed"
            elif new_types is None or old_types < new_types:
                change = "type-widened"
            else:
                change = "type-changed"
            self._report_keyword(change, message, "type", old_text, new_text)
        elif old.never != new.never:
            change = "type-narrowed" if new.never else "type-widened"
            self._report_keyword(change, message, "type", old_text, new_text)
        if old.never or new.never:
            return False
        if old_types is None or new_types is None:
            return True
        return bool(old_types & new_types) or old_types == new_types

    def _moves_into_union(self, plain: Node, union: Node) -> bool:
        return (
            not plain.unions
            and bool(union.unions)
            and effective_types(union) is None
            and effective_types(plain) is not None
        )

    def _compare_nullable(self) -> None:
        old_null, new_null = self._old.nullable, self._new.nullable
        if old_null == new_null or self._null_handled:
            return
        if any(node.never or is_unconstrained(node) for node in (self._old, self._new)):
            return
        change = "nullable-added" if new_null else "nullable-removed"
        message = "null is now allowed" if new_null else "null is no longer allowed"
        keyword = "nullable" if "nullable" in self._new.pointers else "type"
        self._report_keyword(change, message, keyword, old_null, new_null)

    def _compare_enum(self) -> None:
        old, new = self._old.enum, self._new.enum
        if old is None and new is None:
            return
        keyword = "enum" if "enum" in {**self._old.pointers, **self._new.pointers} else "const"
        if old is None and new is not None:
            values = list(new.values())
            message = "values are now limited to a fixed list"
            self._report_keyword("enum-introduced", message, keyword, None, values)
            return
        if new is None and old is not None:
            values = list(old.values())
            message = "values are no longer limited to a fixed list"
            self._report_keyword("enum-dropped", message, keyword, values, None)
            return
        assert old is not None and new is not None
        removed = _missing_values(old, new, lambda kind: self._allows(self._new, kind))
        added = _missing_values(new, old, lambda kind: self._allows(self._old, kind))
        for message, value in _describe_values(removed, "removed"):
            self._report_keyword("enum-value-removed", message, keyword, value, None)
        for message, value in _describe_values(added, "added"):
            self._report_keyword("enum-value-added", message, keyword, None, value)

    def _compare_bounds(self) -> None:
        if not (self._both_allow("integer") or self._both_allow("number")):
            return
        for label, old, new, is_lower in (
            ("minimum", self._old.lower, self._new.lower, True),
            ("maximum", self._old.upper, self._new.upper, False),
        ):
            order = _bound_order(old, new, is_lower)
            if order == 0:
                continue
            change = "constraint-tightened" if order > 0 else "constraint-loosened"
            old_text, new_text = _show_bound(old), _show_bound(new)
            self._report(
                change,
                f"{label} changed from {old_text} to {new_text}",
                old.pointer if old else self._old.pointer,
                new.pointer if new else self._new.pointer,
                old.shown if old else None,
                new.shown if new else None,
            )

    def _compare_sizes(self) -> None:
        for keyword in sorted({**self._old.sizes, **self._new.sizes}):
            if not self._both_allow(_TYPE_OF_SIZE[keyword[3:]]):
                continue
            is_lower = keyword.startswith("min")
            missing = 0 if is_lower else None
            old = self._old.sizes.get(keyword, missing)
            new = self._new.sizes.get(keyword, missing)
            if old == new:
                continue
            tightened = old is None if old is None or new is None else (new > old) == is_lower
            change = "constraint-tightened" if tightened else "constraint-loosened"
            message = f"{keyword} changed from {_show(old)} to {_show(new)}"
            self._report_keyword(change, message, keyword, old, new)
        if self._both_allow("array") and self._old.unique != self._new.unique:
            change = "constraint-tightened" if self._new.unique else "constraint-loosened"
            message = "items must now be unique" if self._new.unique else "items may now repeat"
            self._report_keyword(change, message, "uniqueItems", self._old.unique, self._new.unique)

    def _compare_multiples(self) -> None:
        old, new = self._old.multiples, self._new.multiples
        if old.keys() == new.keys() or not (
            self._both_allow("integer") or self._both_allow("number")
        ):
            return
        self._budget.spend(len(old) * len(new))
        old_steps = [Fraction(value) for value in old]
        new_steps = [Fraction(value) for value in new]
        self._ordered_change(
            "multipleOf",
            list(old.values()),
            list(new.values()),
            tightened=_implies(new_steps, old_steps),
            loosened=_implies(old_steps, new_steps),
        )

    def _compare_patterns(self) -> None:
        old, new = self._old.patterns, self._new.patterns
        if old.keys() == new.keys() or not self._both_allow("string"):
            return
        self._ordered_change(
            "pattern",
            list(old.values()),
            list(new.values()),
            tightened=old.keys() < new.keys(),
            loosened=new.keys() < old.keys(),
        )

    def _ordered_change(
        self, keyword: str, old: list[Json], new: list[Json], *, tightened: bool, loosened: bool
    ) -> None:
        change = "constraint-changed"
        if tightened != loosened:
            change = "constraint-tightened" if tightened else "constraint-loosened"
        old_value = old[0] if len(old) == 1 else (old or None)
        new_value = new[0] if len(new) == 1 else (new or None)
        message = f"{keyword} changed from {_show(old_value)} to {_show(new_value)}"
        self._report_keyword(change, message, keyword, old_value, new_value)

    def _compare_formats(self) -> None:
        old, new = self._old.formats, self._new.formats
        if old.keys() == new.keys():
            return
        old_name = ", ".join(sorted(old)) or None
        new_name = ", ".join(sorted(new)) or None
        if old_name is None:
            change = "format-introduced"
        elif new_name is None:
            change = "format-dropped"
        elif _WIDER_FORMAT.get(old_name) == new_name:
            change = "constraint-loosened"
        elif _WIDER_FORMAT.get(new_name) == old_name:
            change = "constraint-tightened"
        else:
            change = "format-changed"
        message = f"format changed from {_show(old_name)} to {_show(new_name)}"
        self._report_keyword(change, message, "format", old_name, new_name)

    def _compare_annotations(self) -> None:
        old, new = self._old, self._new
        if (old.has_default, canonical(old.default)) != (new.has_default, canonical(new.default)):
            old_text = _show(old.default) if old.has_default else "none"
            new_text = _show(new.default) if new.has_default else "none"
            message = f"default changed from {old_text} to {new_text}"
            self._report_keyword("default-changed", message, "default", old.default, new.default)
        if new.deprecated and not old.deprecated:
            message = "the value is now deprecated"
            self._report_keyword("deprecated", message, "deprecated", False, True)

    def _is_visible(self, reader: SchemaReader, prop: Property) -> bool:
        hidden = "readOnly" if self._direction is Direction.REQUEST else "writeOnly"
        return not reader.flag(prop, hidden)

    def _compare_properties(self) -> None:
        old, new = self._old, self._new
        old_visible = _visible(old, lambda prop: self._is_visible(self._old_reader, prop))
        new_visible = _visible(new, lambda prop: self._is_visible(self._new_reader, prop))
        for name, prop in old_visible.items():
            if name in new_visible:
                self._link(path_name(name), prop, new_visible[name])
                self._compare_required(name)
            else:
                hidden = name in new.properties
                self._report_removed(name, prop, hidden=hidden)
                if new.extra and not hidden:
                    self._link(path_name(name), prop, new.extra)
        for name, prop in new_visible.items():
            if name not in old_visible:
                self._report_added(name, prop)
                if old.extra and name not in old.properties:
                    self._link(path_name(name), old.extra, prop)
        for name in sorted(old.required.keys() | new.required.keys()):
            if name not in old.properties and name not in new.properties:
                self._compare_required(name)

    def _report_removed(self, name: str, prop: Property, *, hidden: bool) -> None:
        new = self._new
        change = "property-removed-optional"
        if new.closed and not hidden and not new.pattern_properties:
            change = "property-removed-from-closed-object"
        elif name in self._old.required:
            change = "property-removed-required"
        still_sent = name in new.required and not hidden
        if still_sent and self._direction is Direction.RESPONSE:
            return
        message = f"property {canonical(name)} was removed"
        if hidden:
            flag = "readOnly" if self._direction is Direction.REQUEST else "writeOnly"
            message = f"property {canonical(name)} is now {flag}"
        self._report(change, message, prop.pointer, new.at("properties"), suffix=path_name(name))

    def _report_added(self, name: str, prop: Property) -> None:
        old, new = self._old, self._new
        is_required = name in new.required
        change = "property-added-required" if is_required else "property-added-optional"
        if old.closed and (self._direction is Direction.RESPONSE or not is_required):
            change = "property-added-to-closed-object"
        if is_required and name in old.required and name not in old.properties:
            change = "property-added-optional"
        kind = "required" if is_required else "optional"
        message = f"{kind} property {canonical(name)} was added"
        self._report(change, message, old.at("properties"), prop.pointer, suffix=path_name(name))

    def _compare_required(self, name: str) -> None:
        old_place, new_place = self._old.required.get(name), self._new.required.get(name)
        if (old_place is None) == (new_place is None):
            return
        change = "property-became-required" if new_place else "property-became-optional"
        state = "required" if new_place else "optional"
        self._report(
            change,
            f"property {canonical(name)} became {state}",
            old_place or self._old.at("required"),
            new_place or self._new.at("required"),
            old_place is not None,
            new_place is not None,
            suffix=path_name(name),
        )

    def _compare_extra_properties(self) -> None:
        old, new = self._old, self._new
        keyword = "additionalProperties"
        if old.closed != new.closed:
            change = "extra-properties-closed" if new.closed else "extra-properties-opened"
            verb = "no longer" if new.closed else "now"
            message = f"undeclared properties are {verb} allowed"
            self._report_keyword(change, message, keyword, not old.closed, not new.closed)
        elif not old.closed and (old.extra or new.extra):
            self._link(".*", old.extra or _ANYTHING, new.extra or _ANYTHING)

    def _compare_pattern_properties(self) -> None:
        old, new = self._old.pattern_properties, self._new.pattern_properties
        for name in old.keys() & new.keys():
            self._link(f"[/{name}/]", old[name], new[name])
        if old.keys() != new.keys():
            message = "the patternProperties names changed"
            old_names: list[Json] = [*sorted(old)]
            new_names: list[Json] = [*sorted(new)]
            self._report_keyword(
                "composition-changed", message, "patternProperties", old_names, new_names
            )

    def _compare_items(self) -> None:
        old, new = self._old, self._new
        if old.items or new.items:
            self._link("[]", old.items or _ANYTHING, new.items or _ANYTHING)
        for index in range(max(len(old.prefix), len(new.prefix))):
            old_item = old.prefix[index] if index < len(old.prefix) else old.items
            new_item = new.prefix[index] if index < len(new.prefix) else new.items
            self._link(f"[{index}]", old_item or _ANYTHING, new_item or _ANYTHING)

    def _compare_unions(self) -> None:
        old, new = self._old.unions, self._new.unions
        self._report_overlaps()
        if len(old) == 1 and len(new) == 1:
            self._compare_union(old[0], new[0])
        elif not old and len(new) == 1 and self._moves_into_union(self._old, self._new):
            self._compare_plain_with_union(new[0], union_is_new=True)
        elif not new and len(old) == 1 and self._moves_into_union(self._new, self._old):
            self._compare_plain_with_union(old[0], union_is_new=False)
        elif len(old) == len(new):
            for before, after in zip(old, new, strict=True):
                self._compare_union(before, after)
        else:
            keyword = (new or old)[0].keyword
            message = f"groups of alternatives changed from {len(old)} to {len(new)}"
            self._report_keyword("variants-restructured", message, keyword, len(old), len(new))

    def _report_overlaps(self) -> None:
        is_request = self._direction is Direction.REQUEST
        strict = self._new if is_request else self._old
        reader = self._new_reader if is_request else self._old_reader
        known = _union_texts(self._old if is_request else self._new, self._other(reader))
        for union in strict.unions:
            if union.keyword != "oneOf" or _union_text(union, reader) in known:
                continue
            shared = _shared_types(union, reader)
            if shared:
                message = f"alternatives of oneOf overlap for {' and '.join(sorted(shared))} values"
                self._report_keyword("variants-overlap", message, "oneOf", None, None)

    def _other(self, reader: SchemaReader) -> SchemaReader:
        return self._old_reader if reader is self._new_reader else self._new_reader

    def _compare_union(self, old: Union, new: Union) -> None:
        self._compare_discriminator(old, new)
        if old.keyword != new.keyword:
            message = f"{old.keyword} became {new.keyword}"
            self._report(
                "variants-restructured", message, old.pointer, new.pointer, old.keyword, new.keyword
            )
        matched, removed, added = self._match_branches(old, new)
        for index, before, after in matched:
            self._link(
                f"<{_branch_name(after) or index + 1}>",
                Property((before.raw,), before.pointer),
                Property((after.raw,), after.pointer),
            )
        for branch in removed:
            message = f"alternative {_describe_branch(branch)} was removed"
            self._report("variant-removed", message, branch.pointer, new.pointer)
        for branch in added:
            message = f"alternative {_describe_branch(branch)} was added"
            self._report("variant-added", message, old.pointer, branch.pointer)

    def _compare_discriminator(self, old: Union, new: Union) -> None:
        change = "discriminator-changed"
        if old.discriminator != new.discriminator:
            if old.discriminator is None or new.discriminator is None:
                change = "variants-restructured"
            message = (
                f"discriminator changed from {_show(old.discriminator)}"
                f" to {_show(new.discriminator)}"
            )
        elif any(new.mapping.get(key, target) != target for key, target in old.mapping.items()):
            message = "discriminator values now select other alternatives"
        else:
            return
        self._report_keyword(change, message, "discriminator", old.discriminator, new.discriminator)

    def _match_branches(
        self, old: Union, new: Union
    ) -> tuple[list[MatchedBranch], list[Branch], list[Branch]]:
        matched: list[MatchedBranch] = []
        remaining = dict(enumerate(new.branches))
        unmatched = list(old.branches)
        stages: list[tuple[Identify, Identify]] = [(_branch_name, _branch_name)]
        if old.discriminator is None and new.discriminator is None:
            stages += [
                (_text_of(self._old_reader), _text_of(self._new_reader)),
                (_kind_of(self._old_reader), _kind_of(self._new_reader)),
            ]
        for name_old, name_new in stages:
            slots: dict[str, deque[int]] = {}
            for index, branch in remaining.items():
                name = name_new(branch)
                if name is not None:
                    slots.setdefault(name, deque()).append(index)
            still_unmatched: list[Branch] = []
            for branch in unmatched:
                candidates = slots.get(name_old(branch) or "")
                if candidates:
                    index = candidates.popleft()
                    matched.append((index, branch, remaining.pop(index)))
                else:
                    still_unmatched.append(branch)
            unmatched = still_unmatched
        return matched, unmatched, list(remaining.values())

    def _compare_plain_with_union(self, union: Union, *, union_is_new: bool) -> None:
        plain = self._old if union_is_new else self._new
        union_reader = self._new_reader if union_is_new else self._old_reader
        position = self._find_plain_branch(plain, union, union_reader)
        leaves = Property(plain.raws, plain.pointer)
        change = "variant-added" if union_is_new else "variant-removed"
        verb = "added" if union_is_new else "removed"
        if position is None:
            message = f"a single shape and {len(union.branches)} alternatives were swapped"
            old_pointer = plain.pointer if union_is_new else union.pointer
            new_pointer = union.pointer if union_is_new else plain.pointer
            self._report("type-changed", message, old_pointer, new_pointer)
            return
        for index, branch in enumerate(union.branches):
            if index == position:
                side = Property((branch.raw,), branch.pointer)
                label = f"<{_branch_name(branch) or index + 1}>"
                before, after = (leaves, side) if union_is_new else (side, leaves)
                self._link(label, before, after, null_handled=True)
                continue
            message = f"alternative {_describe_branch(branch)} was {verb}"
            old_pointer = plain.pointer if union_is_new else branch.pointer
            new_pointer = branch.pointer if union_is_new else plain.pointer
            self._report(change, message, old_pointer, new_pointer)

    def _find_plain_branch(
        self, plain: Node, union: Union, union_reader: SchemaReader
    ) -> int | None:
        wanted = effective_types(plain)
        best: tuple[int, int] | None = None
        for index, branch in enumerate(union.branches):
            node = union_reader.node(union_reader.view((branch.raw,), branch.pointer))
            types = effective_types(node)
            if types is None or wanted is None or not types & wanted:
                continue
            overlap = len(node.properties.keys() & plain.properties.keys())
            if best is None or overlap > best[0]:
                best = (overlap, index)
        return best[1] if best else None

    def _compare_opaque(self) -> None:
        old, new = self._old.opaque, self._new.opaque
        for keyword in OPAQUE_KEYWORDS:
            if old.get(keyword) != new.get(keyword):
                state = "changed"
                if keyword not in old:
                    state = "was added"
                elif keyword not in new:
                    state = "was removed"
                self._report_keyword(
                    "composition-changed", f"{keyword} {state}", keyword, None, None
                )


def _visible(node: Node, keep: Callable[[Property], bool]) -> dict[str, Property]:
    return {name: prop for name, prop in node.properties.items() if keep(prop)}


def _missing_values(
    source: dict[str, Json], target: dict[str, Json], allowed: Callable[[str], bool]
) -> list[Json]:
    return [
        value for key, value in source.items() if key not in target and allowed(json_type(value))
    ]


def _describe_values(values: list[Json], verb: str) -> list[tuple[str, Json]]:
    if len(values) > _MOST_ENUM_FINDINGS:
        return [(f"{len(values)} enum values were {verb}", values)]
    return [(f"enum value {_show(value)} was {verb}", value) for value in values]


def _show(value: Json) -> str:
    return "none" if value is None else preview(value, 60)


def _show_bound(bound: Bound | None) -> str:
    if bound is None:
        return "none"
    return f"{_show(bound.shown)} (exclusive)" if bound.exclusive else _show(bound.shown)


def _bound_order(old: Bound | None, new: Bound | None, is_lower: bool) -> int:
    if old is None or new is None:
        return int(new is not None) - int(old is not None)
    if old.value == new.value:
        return int(new.exclusive) - int(old.exclusive)
    return 1 if (new.value > old.value) == is_lower else -1


def _implies(stronger: list[Fraction], weaker: list[Fraction]) -> bool:
    return all(any(step % base == 0 for step in stronger) for base in weaker)


def _branch_name(branch: Branch) -> str | None:
    if not isinstance(branch.raw, dict):
        return None
    reference = branch.raw.get("$ref")
    if isinstance(reference, str):
        return reference.rsplit("/", 1)[-1]
    title = branch.raw.get("title")
    return title if isinstance(title, str) else None


def _describe_branch(branch: Branch) -> str:
    name = _branch_name(branch)
    if name is not None:
        return preview(name, 60)
    declared = branch.raw.get("type") if isinstance(branch.raw, dict) else None
    return preview(declared, 60) if declared is not None else f"at #{branch.pointer}"


def _union_text(union: Union, reader: SchemaReader) -> str:
    identify = _text_of(reader)
    return "|".join(sorted(identify(branch) or "" for branch in union.branches))


def _union_texts(node: Node, reader: SchemaReader) -> set[str]:
    return {_union_text(union, reader) for union in node.unions if union.keyword == "oneOf"}


def _possible_types(branch: Branch, reader: SchemaReader, nesting: int) -> frozenset[str]:
    key = (id(branch.raw), nesting)
    found = reader.possible_types.get(key)
    if found is None:
        found = _find_possible_types(branch, reader, nesting)
        reader.possible_types[key] = found
    return found


def _find_possible_types(branch: Branch, reader: SchemaReader, nesting: int) -> frozenset[str]:
    node = reader.node(reader.view((branch.raw,), branch.pointer))
    types = set(effective_types(node) or ())
    if nesting > 0:
        for union in node.unions:
            inner = {
                name
                for child in union.branches
                for name in _possible_types(child, reader, nesting - 1)
            }
            types = types & inner if types else inner
    if node.nullable:
        types.add("null")
    return frozenset(types)


def _shared_types(union: Union, reader: SchemaReader) -> set[str]:
    seen: set[str] = set()
    shared: set[str] = set()
    for branch in union.branches:
        types = _possible_types(branch, reader, _UNION_NESTING) - {"object"}
        shared |= types & seen
        seen |= types
    return shared


def _text_of(reader: SchemaReader) -> Identify:
    def identify(branch: Branch) -> str | None:
        view = reader.view((branch.raw,), branch.pointer)
        return "&".join(reader.text(leaf.raw) for leaf in view.leaves)

    return identify


def _kind_of(reader: SchemaReader) -> Identify:
    def identify(branch: Branch) -> str | None:
        types = effective_types(reader.node(reader.view((branch.raw,), branch.pointer)))
        return " ".join(sorted(types)) if types is not None else None

    return identify
