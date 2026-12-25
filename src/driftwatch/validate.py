from dataclasses import dataclass
from fractions import Fraction

from driftwatch.document import Document, join_pointer
from driftwatch.errors import LimitError
from driftwatch.formats import fits_format
from driftwatch.jsontypes import Json, JsonObject, canonical, exact, is_number, json_type, preview
from driftwatch.limits import DEFAULT_LIMITS, Budget, Limits
from driftwatch.patterns import PatternRunner

type Conjuncts = list[tuple[JsonObject, str]] | None

_CHECK_COST = 20
_SIZES = {
    "string": ("minLength", "maxLength", "characters"),
    "array": ("minItems", "maxItems", "items"),
    "object": ("minProperties", "maxProperties", "properties"),
}


@dataclass(frozen=True, slots=True)
class Mismatch:
    path: str
    message: str
    schema_pointer: str


class SchemaValidator:
    def __init__(self, document: Document, limits: Limits = DEFAULT_LIMITS) -> None:
        self._document = document
        self._max_work = limits.max_work
        self._budget = Budget(limits.max_work)
        self._patterns = PatternRunner(limits.max_pattern_seconds)
        self._max_depth = limits.max_validation_depth
        self._conjuncts: dict[int, Conjuncts] = {}
        self._enums: dict[int, frozenset[str]] = {}

    def validate(self, schema: Json, pointer: str, value: Json) -> list[Mismatch]:
        self._budget = Budget(self._max_work)
        try:
            return self._check(schema, pointer, value, "", 0)
        except RecursionError as error:
            raise LimitError(f"{self._document.name}: #{pointer}: schema is too deep") from error

    def _check(
        self, schema: Json, pointer: str, value: Json, path: str, depth: int
    ) -> list[Mismatch]:
        if depth > self._max_depth:
            raise LimitError(
                f"{self._document.name}: #{pointer}: schema recursion does not end within "
                f"{self._max_depth} levels"
            )
        conjuncts = self._flatten(schema, pointer)
        if conjuncts is None:
            return [Mismatch(path, "no value is allowed here", pointer)]
        if value is None and self._document.is_30 and self._is_loosely_nullable(conjuncts):
            return []
        found: list[Mismatch] = []
        for raw, place in conjuncts:
            self._budget.spend(_CHECK_COST + len(raw))
            found.extend(_Check(self, raw, place, value, path, depth + 1).run())
        return found

    def _is_loosely_nullable(self, conjuncts: list[tuple[JsonObject, str]]) -> bool:
        return any(raw.get("nullable") is True and "type" not in raw for raw, _ in conjuncts)

    def _flatten(self, schema: Json, pointer: str) -> Conjuncts:
        if schema is True:
            return []
        if schema is False:
            return None
        key = id(schema)
        if key not in self._conjuncts:
            self._conjuncts[key] = self._expand(schema, pointer)
        return self._conjuncts[key]

    def _expand(self, schema: Json, pointer: str) -> Conjuncts:
        document = self._document
        found: list[tuple[JsonObject, str]] = []
        seen: set[int] = set()
        pending: list[tuple[Json, str]] = [(schema, pointer)]
        while pending:
            raw, here = pending.pop()
            self._budget.spend()
            if raw is True:
                continue
            if raw is False:
                return None
            current = document.object(raw, here)
            if id(current) in seen:
                continue
            seen.add(id(current))
            if "$dynamicRef" in current:
                raise document.error(here, "$dynamicRef is not supported")
            nested: list[tuple[Json, str]] = []
            if "$ref" in current:
                nested.append(document.resolve(current["$ref"], here))
            if "$ref" not in current or not document.is_30:
                found.append((current, here))
                nested.extend(
                    (child, join_pointer(here, "allOf", index))
                    for index, child in enumerate(document.array_at(current, "allOf", here))
                )
            pending.extend(reversed(nested))
        return found

    def enum_of(self, values: list[Json]) -> frozenset[str]:
        key = id(values)
        if key not in self._enums:
            self._budget.spend(len(values))
            self._enums[key] = frozenset(canonical(value) for value in values)
        return self._enums[key]

    def evaluated_names(
        self, schema: Json, pointer: str, value: JsonObject, path: str, depth: int
    ) -> set[str]:
        names: set[str] = set()
        for raw, place in self._flatten(schema, pointer) or []:
            names |= _Check(self, raw, place, value, path, depth + 1).evaluated(value)
        return names


class _Check:
    def __init__(
        self,
        owner: SchemaValidator,
        raw: JsonObject,
        pointer: str,
        value: Json,
        path: str,
        depth: int,
    ) -> None:
        self._owner = owner
        self._document = owner._document
        self._budget = owner._budget
        self._patterns = owner._patterns
        self._raw = raw
        self._pointer = pointer
        self._value = value
        self._path = path
        self._depth = depth
        self._found: list[Mismatch] = []

    def run(self) -> list[Mismatch]:
        value = self._value
        if not self._check_type():
            return self._found
        self._check_listed_values()
        if is_number(value):
            self._check_number(value)
        elif isinstance(value, str):
            self._check_size("string", len(value))
            self._check_pattern(value)
        elif isinstance(value, list):
            self._check_size("array", len(value))
            self._check_array(value)
        elif isinstance(value, dict):
            self._check_size("object", len(value))
            self._check_object(value)
        self._check_format()
        self._check_combinators()
        return self._found

    def _fail(self, message: str, keyword: str, path: str | None = None) -> None:
        place = join_pointer(self._pointer, keyword)
        self._found.append(Mismatch(self._path if path is None else path, message, place))

    def _place(self, *tokens: str | int) -> str:
        return join_pointer(self._pointer, *tokens)

    def _matches(self, schema: Json, pointer: str, value: Json) -> bool:
        return not self._owner._check(schema, pointer, value, self._path, self._depth)

    def _descend(self, schema: Json, pointer: str, value: Json, path: str) -> None:
        self._found.extend(self._owner._check(schema, pointer, value, path, self._depth))

    def _check_type(self) -> bool:
        declared = self._raw.get("type")
        if declared is None:
            return True
        names = declared if isinstance(declared, list) else [declared]
        actual = json_type(self._value)
        if actual in names or (actual == "integer" and "number" in names):
            return True
        if self._accepts_null():
            return True
        wanted = " or ".join(str(name) for name in names)
        self._fail(f"expected {wanted}, found {actual} {preview(self._value, 60)}", "type")
        return False

    def _accepts_null(self) -> bool:
        return self._value is None and self._document.is_30 and self._raw.get("nullable") is True

    def _check_listed_values(self) -> None:
        if self._accepts_null():
            return
        if "enum" in self._raw:
            values = self._document.array_at(self._raw, "enum", self._pointer)
            if canonical(self._value) not in self._owner.enum_of(values):
                listed = preview(values, 80)
                self._fail(f"{preview(self._value, 60)} is not one of {listed}", "enum")
        if "const" in self._raw and canonical(self._value) != canonical(self._raw["const"]):
            wanted = preview(self._raw["const"], 60)
            self._fail(f"expected {wanted}, found {preview(self._value, 60)}", "const")

    def _limit(self, keyword: str) -> Json:
        value = self._raw.get(keyword)
        if value is not None and not is_number(value):
            raise self._document.error(self._place(keyword), "expected a number")
        return value

    def _check_number(self, value: Json) -> None:
        number = exact(value)
        shown = preview(value, 60)
        for keyword, flag_keyword, sign in (
            ("minimum", "exclusiveMinimum", 1),
            ("maximum", "exclusiveMaximum", -1),
        ):
            word = "below the minimum" if sign > 0 else "above the maximum"
            is_strict = self._raw.get(flag_keyword) is True
            limit = self._limit(keyword)
            if limit is not None:
                distance = number.compare(exact(limit)) * sign
                if distance < 0 or (is_strict and distance == 0):
                    self._fail(f"{shown} is {word} {preview(limit, 60)}", keyword)
            if flag_keyword in self._raw and not isinstance(self._raw[flag_keyword], bool):
                strict_limit = self._limit(flag_keyword)
                if number.compare(exact(strict_limit)) * sign <= 0:
                    message = f"{shown} is {word} {preview(strict_limit, 60)} (exclusive)"
                    self._fail(message, flag_keyword)
        step = self._limit("multipleOf")
        if step is not None:
            if exact(step) <= 0:
                raise self._document.error(self._place("multipleOf"), "must be positive")
            if Fraction(number) % Fraction(exact(step)) != 0:
                self._fail(f"{shown} is not a multiple of {preview(step, 60)}", "multipleOf")

    def _check_size(self, kind: str, size: int) -> None:
        smallest, largest, noun = _SIZES[kind]
        low, high = self._limit(smallest), self._limit(largest)
        if isinstance(low, int | float) and size < low:
            self._fail(f"has {size} {noun}, needs at least {low}", smallest)
        if isinstance(high, int | float) and size > high:
            self._fail(f"has {size} {noun}, allows at most {high}", largest)

    def _pattern(self, pattern: str, pointer: str) -> str:
        if not self._patterns.is_valid(pattern):
            raise self._document.error(pointer, "the pattern is not a valid regular expression")
        return pattern

    def _check_pattern(self, value: str) -> None:
        if "pattern" not in self._raw:
            return
        text = self._document.text_at(self._raw, "pattern", self._pointer)
        pattern = self._pattern(text, self._place("pattern"))
        if not self._patterns.finds(pattern, value):
            self._fail(f"{preview(value, 60)} does not match {preview(pattern, 80)}", "pattern")

    def _check_format(self) -> None:
        name = self._raw.get("format")
        if isinstance(name, str) and not fits_format(name, self._value):
            self._fail(f"{preview(self._value, 60)} is not a valid {name}", "format")

    def _check_array(self, value: list[Json]) -> None:
        prefix = self._document.array_at(self._raw, "prefixItems", self._pointer)
        self._budget.spend(len(value))
        for index, item in enumerate(value):
            path = join_pointer(self._path, index)
            if index < len(prefix):
                self._descend(prefix[index], self._place("prefixItems", index), item, path)
            elif "items" in self._raw:
                self._descend(self._raw["items"], self._place("items"), item, path)
        if self._raw.get("uniqueItems") is True:
            texts = {canonical(item) for item in value}
            if len(texts) != len(value):
                self._fail("items must be unique", "uniqueItems")
        self._check_contains(value)

    def _check_contains(self, value: list[Json]) -> None:
        if "contains" not in self._raw:
            return
        place = self._place("contains")
        count = sum(self._matches(self._raw["contains"], place, item) for item in value)
        low, high = self._limit("minContains"), self._limit("maxContains")
        least = low if isinstance(low, int | float) else 1
        if count < least:
            self._fail(f"{count} items match 'contains', needs at least {least}", "contains")
        if isinstance(high, int | float) and count > high:
            self._fail(f"{count} items match 'contains', allows at most {high}", "maxContains")

    def _check_object(self, value: JsonObject) -> None:
        properties = self._document.object_at(self._raw, "properties", self._pointer)
        for name in self._document.array_at(self._raw, "required", self._pointer):
            self._budget.spend()
            if (
                isinstance(name, str)
                and name not in value
                and not self._is_write_only(properties, name)
            ):
                self._fail(f"required property {preview(name, 60)} is missing", "required")
        patterned = self._document.object_at(self._raw, "patternProperties", self._pointer)
        self._budget.spend(len(value) * (1 + len(patterned)))
        for name, item in value.items():
            self._check_member(name, item, properties, patterned)
        self._check_dependents(value)
        if "unevaluatedProperties" in self._raw:
            self._check_unevaluated(value)

    def _is_write_only(self, properties: JsonObject, name: str) -> bool:
        if name not in properties:
            return False
        place = self._place("properties", name)
        conjuncts = self._owner._flatten(properties[name], place) or []
        return any(raw.get("writeOnly") is True for raw, _ in conjuncts)

    def _check_member(
        self, name: str, item: Json, properties: JsonObject, patterned: JsonObject
    ) -> None:
        path = join_pointer(self._path, name)
        is_known = name in properties
        if is_known:
            self._descend(properties[name], self._place("properties", name), item, path)
        for pattern, schema in patterned.items():
            place = self._place("patternProperties", pattern)
            if self._patterns.finds(self._pattern(pattern, place), name):
                is_known = True
                self._descend(schema, place, item, path)
        if not is_known and "additionalProperties" in self._raw:
            extra = self._raw["additionalProperties"]
            if extra is False:
                message = f"property {preview(name, 60)} is not declared"
                self._fail(message, "additionalProperties", path)
            else:
                self._descend(extra, self._place("additionalProperties"), item, path)
        if "propertyNames" in self._raw:
            place = self._place("propertyNames")
            self._descend(self._raw["propertyNames"], place, name, path)

    def _check_dependents(self, value: JsonObject) -> None:
        document = self._document
        dependents = document.object_at(self._raw, "dependentRequired", self._pointer)
        for name, needed in dependents.items():
            place = self._place("dependentRequired", name)
            if name not in value:
                continue
            for other in document.array(needed, place):
                if isinstance(other, str) and other not in value:
                    message = f"{preview(name, 60)} also needs property {preview(other, 60)}"
                    self._fail(message, "dependentRequired")
        schemas = document.object_at(self._raw, "dependentSchemas", self._pointer)
        for name, schema in schemas.items():
            if name in value:
                self._descend(schema, self._place("dependentSchemas", name), value, self._path)

    def _check_unevaluated(self, value: JsonObject) -> None:
        extra = self._raw["unevaluatedProperties"]
        known = self.evaluated(value, include_own_rest=False)
        known |= self._names_through_references(value)
        for name, item in value.items():
            if name not in known:
                path = join_pointer(self._path, name)
                self._descend(extra, self._place("unevaluatedProperties"), item, path)

    def _names_through_references(self, value: JsonObject) -> set[str]:
        names: set[str] = set()
        if "$ref" in self._raw:
            target, place = self._document.resolve(self._raw["$ref"], self._pointer)
            names |= self._owner.evaluated_names(target, place, value, self._path, self._depth)
        for index, child in enumerate(self._document.array_at(self._raw, "allOf", self._pointer)):
            place = self._place("allOf", index)
            names |= self._owner.evaluated_names(child, place, value, self._path, self._depth)
        return names

    def evaluated(self, value: JsonObject, include_own_rest: bool = True) -> set[str]:
        raw = self._raw
        self._budget.spend(1 + len(value))
        if "additionalProperties" in raw or (include_own_rest and "unevaluatedProperties" in raw):
            return set(value)
        names = set(value) & set(self._document.object_at(raw, "properties", self._pointer))
        patterned = self._document.object_at(raw, "patternProperties", self._pointer)
        self._budget.spend(len(value) * len(patterned))
        for pattern in patterned:
            place = self._place("patternProperties", pattern)
            usable = self._pattern(pattern, place)
            names |= {name for name in value if self._patterns.finds(usable, name)}
        for schema, place in self._active_subschemas(value):
            names |= self._owner.evaluated_names(schema, place, value, self._path, self._depth)
        return names

    def _active_subschemas(self, value: JsonObject) -> list[tuple[Json, str]]:
        raw = self._raw
        found: list[tuple[Json, str]] = []
        for keyword in ("anyOf", "oneOf"):
            for index, branch in enumerate(self._document.array_at(raw, keyword, self._pointer)):
                place = self._place(keyword, index)
                if self._matches(branch, place, value):
                    found.append((branch, place))
        if "if" in raw:
            holds = self._matches(raw["if"], self._place("if"), value)
            chosen = "then" if holds else "else"
            if holds:
                found.append((raw["if"], self._place("if")))
            if chosen in raw:
                found.append((raw[chosen], self._place(chosen)))
        schemas = self._document.object_at(raw, "dependentSchemas", self._pointer)
        found.extend(
            (schema, self._place("dependentSchemas", name))
            for name, schema in schemas.items()
            if name in value
        )
        return found

    def _check_combinators(self) -> None:
        raw = self._raw
        if "anyOf" in raw:
            self._check_alternatives("anyOf")
        if "oneOf" in raw:
            self._check_alternatives("oneOf")
        if "not" in raw and self._matches(raw["not"], self._place("not"), self._value):
            self._fail("the value matches a schema it must not match", "not")
        if "if" in raw:
            holds = self._matches(raw["if"], self._place("if"), self._value)
            chosen = "then" if holds else "else"
            if chosen in raw:
                self._descend(raw[chosen], self._place(chosen), self._value, self._path)

    def _check_alternatives(self, keyword: str) -> None:
        branches = self._document.array_at(self._raw, keyword, self._pointer)
        attempts = [
            self._owner._check(
                branch, self._place(keyword, index), self._value, self._path, self._depth
            )
            for index, branch in enumerate(branches)
        ]
        matching = sum(not attempt for attempt in attempts)
        if matching == 0:
            closest = min(attempts, key=len, default=[])
            detail = f"; closest: {closest[0].message}" if closest else ""
            self._fail(f"matches none of the {len(branches)} alternatives{detail}", keyword)
        elif keyword == "oneOf" and matching > 1:
            self._fail(f"matches {matching} alternatives, exactly one is allowed", keyword)
