from dataclasses import dataclass, field, replace
from decimal import Decimal

from driftwatch.document import Document, join_pointer
from driftwatch.jsontypes import (
    JSON_TYPE_NAMES,
    Json,
    JsonObject,
    canonical,
    exact,
    is_number,
    json_type,
)
from driftwatch.limits import Budget

type Raws = tuple[Json, ...]
type ViewKey = tuple[tuple[int, bool], ...] | None

UNION_KEYWORDS = ("oneOf", "anyOf")
SIZE_KEYWORDS = (
    "minLength",
    "maxLength",
    "minItems",
    "maxItems",
    "minProperties",
    "maxProperties",
)
OPAQUE_KEYWORDS = (
    "not",
    "if",
    "then",
    "else",
    "contains",
    "minContains",
    "maxContains",
    "dependentRequired",
    "dependentSchemas",
    "propertyNames",
    "unevaluatedItems",
)
_ANNOTATIONS = frozenset({"title", "description", "nullable"})


@dataclass(frozen=True, slots=True)
class Leaf:
    raw: JsonObject
    null_exempt: bool


@dataclass(frozen=True, slots=True)
class View:
    leaves: tuple[Leaf, ...]
    pointer: str
    never: bool = False

    @property
    def key(self) -> ViewKey:
        if self.never:
            return None
        return tuple(sorted((id(leaf.raw), leaf.null_exempt) for leaf in self.leaves))


@dataclass(frozen=True, slots=True)
class Bound:
    value: Decimal
    exclusive: bool
    shown: Json
    pointer: str


@dataclass(frozen=True, slots=True)
class Property:
    raws: Raws
    pointer: str


@dataclass(frozen=True, slots=True)
class Branch:
    raw: Json
    pointer: str


@dataclass(frozen=True, slots=True)
class Union:
    keyword: str
    branches: tuple[Branch, ...]
    pointer: str
    discriminator: str | None
    mapping: dict[str, str]


@dataclass(slots=True)
class Node:
    pointer: str
    raws: Raws = ()
    never: bool = False
    types: frozenset[str] | None = None
    nullable: bool = False
    enum: dict[str, Json] | None = None
    lower: Bound | None = None
    upper: Bound | None = None
    sizes: dict[str, int] = field(default_factory=dict)
    multiples: dict[Decimal, Json] = field(default_factory=dict)
    patterns: dict[str, Json] = field(default_factory=dict)
    formats: dict[str, Json] = field(default_factory=dict)
    unique: bool = False
    properties: dict[str, Property] = field(default_factory=dict)
    required: dict[str, str] = field(default_factory=dict)
    closed: bool = False
    extra: Property | None = None
    pattern_properties: dict[str, Property] = field(default_factory=dict)
    items: Property | None = None
    prefix: tuple[Property, ...] = ()
    unions: tuple[Union, ...] = ()
    opaque: dict[str, str] = field(default_factory=dict)
    default: Json = None
    has_default: bool = False
    deprecated: bool = False
    pointers: dict[str, str] = field(default_factory=dict)

    def at(self, keyword: str) -> str:
        return self.pointers.get(keyword, self.pointer)


def _is_null_only(raw: Json) -> bool:
    if not isinstance(raw, dict):
        return False
    meaning = {key: value for key, value in raw.items() if key not in _ANNOTATIONS}
    return meaning in ({"type": "null"}, {"enum": [None]}, {"const": None}, {"type": ["null"]})


def _mentions_null(raw: Json) -> bool:
    declared = raw.get("type") if isinstance(raw, dict) else None
    return _is_null_only(raw) or (isinstance(declared, list) and "null" in declared)


def _expand_types(types: set[str]) -> frozenset[str]:
    return frozenset(types | {"integer"}) if "number" in types else frozenset(types)


class SchemaReader:
    def __init__(self, document: Document, budget: Budget) -> None:
        self.document = document
        self._budget = budget
        self._views: dict[tuple[int, ...], View] = {}
        self._nodes: dict[ViewKey, Node] = {}
        self._texts: dict[int, str] = {}
        self.possible_types: dict[tuple[int, int], frozenset[str]] = {}

    def view(self, raws: Raws, pointer: str) -> View:
        self._budget.spend()
        key = tuple(id(raw) for raw in raws)
        found = self._views.get(key)
        if found is None:
            found = self._flatten(raws, pointer)
            self._views[key] = found
        return found if found.leaves else replace(found, pointer=pointer)

    def node(self, view: View) -> Node:
        if view.never or not view.leaves:
            return Node(pointer=view.pointer, never=view.never)
        found = self._nodes.get(view.key)
        if found is None:
            found = _NodeBuilder(self, self._budget, view).build()
            self._nodes[view.key] = found
        return found

    def flag(self, prop: Property, name: str) -> bool:
        return any(leaf.raw.get(name) is True for leaf in self.view(prop.raws, prop.pointer).leaves)

    def text(self, raw: Json) -> str:
        if not isinstance(raw, dict | list):
            return canonical(raw)
        found = self._texts.get(id(raw))
        if found is None:
            found = canonical(raw)
            self._budget.spend(1 + len(found) // 16)
            self._texts[id(raw)] = found
        return found

    def _flatten(self, raws: Raws, pointer: str) -> View:
        document = self.document
        leaves: list[Leaf] = []
        seen: set[tuple[int, bool]] = set()
        pending: list[tuple[Json, bool, str]] = [(raw, False, pointer) for raw in reversed(raws)]
        while pending:
            raw, exempt, here = pending.pop()
            self._budget.spend()
            if raw is True:
                continue
            if raw is False:
                return View((), pointer, never=True)
            schema = document.object(raw, here)
            if (id(raw), exempt) in seen:
                continue
            seen.add((id(raw), exempt))
            if "$dynamicRef" in schema:
                raise document.error(here, "$dynamicRef is not supported")
            nested: list[tuple[Json, bool, str]] = []
            if "$ref" in schema:
                target, target_pointer = document.resolve(schema["$ref"], here)
                nested.append((target, exempt, target_pointer))
            if "$ref" not in schema or not document.is_30:
                nested.extend(self._conjuncts(schema, exempt, here))
                leaves.append(Leaf(schema, exempt))
            pending.extend(reversed(nested))
        return View(tuple(leaves), document.pointer_of(leaves[0].raw) if leaves else pointer)

    def _conjuncts(
        self, schema: JsonObject, exempt: bool, pointer: str
    ) -> list[tuple[Json, bool, str]]:
        found: list[tuple[Json, bool, str]] = []
        for index, child in enumerate(self.document.array_at(schema, "allOf", pointer)):
            found.append((child, exempt, join_pointer(pointer, "allOf", index)))
        for keyword in UNION_KEYWORDS:
            branches = self.document.array_at(schema, keyword, pointer)
            meaningful = [i for i, branch in enumerate(branches) if not _is_null_only(branch)]
            if len(meaningful) == 1:
                index = meaningful[0]
                has_null = len(branches) > 1
                place = join_pointer(pointer, keyword, index)
                found.append((branches[index], exempt or has_null, place))
        self._budget.spend(len(found))
        return found


class _NodeBuilder:
    def __init__(self, reader: SchemaReader, budget: Budget, view: View) -> None:
        self._text = reader.text
        self._document = reader.document
        self._budget = budget
        self._view = view
        self._node = Node(view.pointer, tuple(leaf.raw for leaf in view.leaves))
        self._properties: dict[str, list[tuple[Json, str]]] = {}
        self._patterned: dict[str, list[tuple[Json, str]]] = {}
        self._extras: list[tuple[Json, str]] = []
        self._items: list[tuple[Json, str]] = []
        self._prefixes: list[list[tuple[Json, str]]] = []
        self._unions: list[Union] = []

    def build(self) -> Node:
        for leaf in self._view.leaves:
            self._budget.spend(1 + len(leaf.raw))
            self._read_leaf(leaf.raw, self._document.pointer_of(leaf.raw))
        node = self._node
        self._read_types()
        self._read_enum()
        self._tighten_integer_bounds()
        node.properties = {name: _join(parts) for name, parts in self._properties.items()}
        node.pattern_properties = {name: _join(parts) for name, parts in self._patterned.items()}
        node.extra = _join(self._extras) if self._extras else None
        node.items = _join(self._items) if self._items else None
        node.prefix = tuple(_join(parts) for parts in self._prefixes)
        node.unions = tuple(self._unions)
        return node

    def _read_leaf(self, raw: JsonObject, pointer: str) -> None:
        node = self._node
        for keyword in raw:
            node.pointers.setdefault(keyword, join_pointer(pointer, keyword))
        self._read_bounds(raw, pointer)
        self._read_sizes(raw, pointer)
        self._read_text_rules(raw, pointer)
        self._read_object(raw, pointer)
        self._read_array(raw, pointer)
        self._read_unions(raw, pointer)
        node.unique = node.unique or raw.get("uniqueItems") is True
        node.deprecated = node.deprecated or raw.get("deprecated") is True
        if "default" in raw and not node.has_default:
            node.default, node.has_default = raw["default"], True
        for keyword in OPAQUE_KEYWORDS:
            if keyword in raw:
                text = self._text(raw[keyword])
                node.opaque[keyword] = "&".join(filter(None, [node.opaque.get(keyword), text]))

    def _number(self, raw: JsonObject, keyword: str, pointer: str) -> Json:
        value = raw[keyword]
        if not is_number(value):
            raise self._document.error(join_pointer(pointer, keyword), "expected a number")
        return value

    def _read_bounds(self, raw: JsonObject, pointer: str) -> None:
        for keyword, exclusive_keyword, is_lower in (
            ("minimum", "exclusiveMinimum", True),
            ("maximum", "exclusiveMaximum", False),
        ):
            flag = raw.get(exclusive_keyword)
            if keyword in raw:
                value = self._number(raw, keyword, pointer)
                place = join_pointer(pointer, keyword)
                self._narrow(Bound(exact(value), flag is True, value, place), is_lower)
            if exclusive_keyword in raw and not isinstance(flag, bool):
                value = self._number(raw, exclusive_keyword, pointer)
                place = join_pointer(pointer, exclusive_keyword)
                self._narrow(Bound(exact(value), True, value, place), is_lower)

    def _narrow(self, bound: Bound, is_lower: bool) -> None:
        node = self._node
        current = node.lower if is_lower else node.upper
        if current is None or _is_tighter(bound, current, is_lower):
            if is_lower:
                node.lower = bound
            else:
                node.upper = bound

    def _read_sizes(self, raw: JsonObject, pointer: str) -> None:
        sizes = self._node.sizes
        for keyword in SIZE_KEYWORDS:
            if keyword not in raw:
                continue
            value = self._number(raw, keyword, pointer)
            if json_type(value) != "integer" or not isinstance(value, int | float) or value < 0:
                raise self._document.error(
                    join_pointer(pointer, keyword), "expected a non-negative integer"
                )
            choose = max if keyword.startswith("min") else min
            sizes[keyword] = choose(sizes.get(keyword, int(value)), int(value))

    def _read_text_rules(self, raw: JsonObject, pointer: str) -> None:
        node = self._node
        if "pattern" in raw:
            pattern = self._document.text_at(raw, "pattern", pointer)
            node.patterns[pattern] = pattern
        if "format" in raw:
            name = self._document.text_at(raw, "format", pointer)
            node.formats[name] = name
        if "multipleOf" in raw:
            value = self._number(raw, "multipleOf", pointer)
            if exact(value) <= 0:
                raise self._document.error(join_pointer(pointer, "multipleOf"), "must be positive")
            node.multiples[exact(value)] = value

    def _read_object(self, raw: JsonObject, pointer: str) -> None:
        document = self._document
        node = self._node
        for keyword, target in (
            ("properties", self._properties),
            ("patternProperties", self._patterned),
        ):
            children = document.object_at(raw, keyword, pointer)
            self._budget.spend(len(children))
            for name, child in children.items():
                target.setdefault(name, []).append((child, join_pointer(pointer, keyword, name)))
        for index, item in enumerate(document.array_at(raw, "required", pointer)):
            place = join_pointer(pointer, "required", index)
            if not isinstance(item, str):
                raise document.error(place, "expected a property name")
            node.required.setdefault(item, place)
        for keyword in ("additionalProperties", "unevaluatedProperties"):
            extra = raw.get(keyword, True)
            if extra is False:
                node.closed = True
            elif extra is not True:
                self._extras.append((extra, join_pointer(pointer, keyword)))

    def _read_array(self, raw: JsonObject, pointer: str) -> None:
        for index, child in enumerate(self._document.array_at(raw, "prefixItems", pointer)):
            self._budget.spend()
            if index == len(self._prefixes):
                self._prefixes.append([])
            self._prefixes[index].append((child, join_pointer(pointer, "prefixItems", index)))
        if "items" in raw:
            self._items.append((raw["items"], join_pointer(pointer, "items")))

    def _read_unions(self, raw: JsonObject, pointer: str) -> None:
        document = self._document
        for keyword in UNION_KEYWORDS:
            children = document.array_at(raw, keyword, pointer)
            self._budget.spend(len(children))
            branches = tuple(
                Branch(child, join_pointer(pointer, keyword, index))
                for index, child in enumerate(children)
                if not _is_null_only(child)
            )
            if len(branches) < 2:
                continue
            discriminator = document.object_at(raw, "discriminator", pointer)
            place = join_pointer(pointer, "discriminator")
            name = document.text_at(discriminator, "propertyName", place) if discriminator else None
            mapping = {
                key: str(value)
                for key, value in document.object_at(discriminator, "mapping", place).items()
            }
            here = join_pointer(pointer, keyword)
            self._unions.append(Union(keyword, branches, here, name, mapping))

    def _declared_types(self, raw: JsonObject) -> set[str] | None:
        declared = raw.get("type")
        if declared is None:
            return None
        names = declared if isinstance(declared, list) else [declared]
        types = {name for name in names if isinstance(name, str)}
        if len(types) != len(names) or not types <= set(JSON_TYPE_NAMES):
            pointer = join_pointer(self._document.pointer_of(raw), "type")
            raise self._document.error(pointer, "unknown JSON type")
        if self._document.is_30 and raw.get("nullable") is True:
            types.add("null")
        return types

    def _read_types(self) -> None:
        node = self._node
        allowed: frozenset[str] | None = None
        null_allowed = True
        null_mentioned = False
        for leaf in self._view.leaves:
            types = self._declared_types(leaf.raw)
            if self._document.is_30 and leaf.raw.get("nullable") is True:
                null_mentioned = True
            if types is None:
                continue
            if "null" in types:
                null_mentioned = True
            elif not leaf.null_exempt:
                null_allowed = self._document.is_30 and self._has_loose_nullable()
            expanded = _expand_types(types) - {"null"}
            allowed = expanded if allowed is None else allowed & expanded
        exempted = any(leaf.null_exempt for leaf in self._view.leaves)
        node.types = allowed
        node.nullable = null_allowed and (null_mentioned or exempted or self._union_has_null())

    def _has_loose_nullable(self) -> bool:
        return any(
            leaf.raw.get("nullable") is True and "type" not in leaf.raw
            for leaf in self._view.leaves
        )

    def _union_has_null(self) -> bool:
        return any(
            _mentions_null(branch)
            for leaf in self._view.leaves
            for keyword in UNION_KEYWORDS
            for branch in self._document.array_at(
                leaf.raw, keyword, self._document.pointer_of(leaf.raw)
            )
        )

    def _read_enum(self) -> None:
        node = self._node
        allowed: dict[str, Json] | None = None
        null_listed = True
        for leaf in self._view.leaves:
            for values in self._value_lists(leaf.raw):
                self._budget.spend(len(values))
                listed = {canonical(value): value for value in values}
                if "null" not in listed and not leaf.null_exempt:
                    null_listed = False
                listed.pop("null", None)
                allowed = (
                    listed
                    if allowed is None
                    else {key: value for key, value in allowed.items() if key in listed}
                )
        node.enum = allowed
        if allowed is None:
            return
        if node.types is None:
            node.types = frozenset(json_type(value) for value in allowed.values())
            node.nullable = null_listed or node.nullable
        elif not self._document.is_30:
            node.nullable = node.nullable and null_listed

    def _value_lists(self, raw: JsonObject) -> list[list[Json]]:
        lists: list[list[Json]] = []
        if "enum" in raw:
            lists.append(self._document.array_at(raw, "enum", self._document.pointer_of(raw)))
        if "const" in raw:
            lists.append([raw["const"]])
        return lists

    def _tighten_integer_bounds(self) -> None:
        node = self._node
        if node.types != frozenset({"integer"}):
            return
        if node.lower and node.lower.exclusive and _is_whole(node.lower.value):
            node.lower = replace(node.lower, value=node.lower.value + 1, exclusive=False)
        if node.upper and node.upper.exclusive and _is_whole(node.upper.value):
            node.upper = replace(node.upper, value=node.upper.value - 1, exclusive=False)


def _is_whole(value: Decimal) -> bool:
    return value == value.to_integral_value()


def _is_tighter(candidate: Bound, current: Bound, is_lower: bool) -> bool:
    if candidate.value == current.value:
        return candidate.exclusive and not current.exclusive
    return (candidate.value > current.value) == is_lower


def _join(parts: list[tuple[Json, str]]) -> Property:
    return Property(tuple(raw for raw, _ in parts), parts[0][1])
