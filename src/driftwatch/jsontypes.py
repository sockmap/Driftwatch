import json
from collections.abc import Mapping
from decimal import Decimal

type Json = bool | int | float | str | list[Json] | dict[str, Json] | None
type JsonObject = dict[str, Json]

JSON_TYPE_NAMES = ("null", "boolean", "integer", "number", "string", "array", "object")


def is_number(value: Json) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def is_integral(value: Json) -> bool:
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, float) and value.is_integer())


def json_type(value: Json) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if is_integral(value):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def exact(value: Json) -> Decimal:
    return Decimal(str(value))


def _canonical_form(value: Json) -> Json:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, list):
        return [_canonical_form(item) for item in value]
    if isinstance(value, dict):
        return {key: _canonical_form(item) for key, item in value.items()}
    return value


def canonical(value: Json) -> str:
    return json.dumps(_canonical_form(value), sort_keys=True, separators=(",", ":"))


def preview(value: Json, limit: int = 200) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def subset(source: Mapping[str, Json], keys: tuple[str, ...]) -> JsonObject:
    return {key: source[key] for key in keys if key in source}
