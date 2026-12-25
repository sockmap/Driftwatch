import sys
from pathlib import Path
from urllib.parse import unquote

from driftwatch.errors import DocumentError, LimitError
from driftwatch.jsonparse import parse_json
from driftwatch.jsontypes import Json, JsonObject
from driftwatch.limits import DEFAULT_LIMITS, Limits
from driftwatch.tree import ParsedTree
from driftwatch.yamlparse import parse_yaml

_LONGEST_REFERENCE_CHAIN = 100


def escape_token(token: str) -> str:
    return token.replace("~", "~0").replace("/", "~1")


def join_pointer(base: str, *tokens: str | int) -> str:
    return base + "".join("/" + escape_token(str(token)) for token in tokens)


def split_pointer(pointer: str) -> list[str]:
    return [part.replace("~1", "/").replace("~0", "~") for part in pointer.split("/")[1:]]


def _step(value: Json, token: str) -> Json:
    if isinstance(value, dict):
        return value[token]
    if isinstance(value, list) and token.isascii() and token.isdigit() and len(token) < 10:
        return value[int(token)]
    raise KeyError(token)


class Document:
    def __init__(self, name: str, tree: ParsedTree) -> None:
        if not isinstance(tree.root, dict):
            raise DocumentError(f"{name}: the top level must be an object")
        self.name = name
        self.root: JsonObject = tree.root
        self._tree = tree
        self.version = self._read_version()
        self._pointers: dict[int, str] = {}
        self._anchors: dict[str, str] = {}
        self._index_containers()

    @property
    def is_30(self) -> bool:
        return self.version.startswith("3.0")

    @property
    def title(self) -> str:
        return self._info("title")

    @property
    def api_version(self) -> str:
        return self._info("version")

    def pointer_of(self, container: Json) -> str:
        return self._pointers.get(id(container), "")

    def lookup(self, pointer: str) -> Json:
        value: Json = self.root
        for token in split_pointer(pointer):
            value = _step(value, token)
        return value

    def line_of(self, pointer: str) -> int | None:
        tokens = split_pointer(pointer)
        if not tokens:
            return 1
        try:
            parent = self.lookup(join_pointer("", *tokens[:-1]))
        except (KeyError, IndexError):
            return None
        key = int(tokens[-1]) if isinstance(parent, list) else tokens[-1]
        return self._tree.lines.get((id(parent), key))

    def resolve(self, reference: Json, holder: str) -> tuple[Json, str]:
        if not isinstance(reference, str):
            raise self.error(holder, "$ref must be a string")
        if not reference.startswith("#"):
            raise self.error(
                holder, f"$ref {reference[:120]!r} leaves the document; only local refs are allowed"
            )
        pointer = unquote(reference[1:])
        if pointer and not pointer.startswith("/"):
            anchored = self._anchors.get(pointer)
            if anchored is None:
                raise self.error(holder, f"$ref {reference[:120]!r} points to nothing")
            pointer = anchored
        try:
            return self.lookup(pointer), pointer
        except (KeyError, IndexError):
            raise self.error(holder, f"$ref {reference[:120]!r} points to nothing") from None

    def follow(self, value: Json, pointer: str) -> tuple[JsonObject, str]:
        seen: set[int] = set()
        while isinstance(value, dict) and "$ref" in value:
            if len(seen) > _LONGEST_REFERENCE_CHAIN:
                raise LimitError(f"{self.name}: #{pointer}: $ref chain is too long")
            if id(value) in seen:
                raise self.error(pointer, "$ref chain never reaches a definition")
            seen.add(id(value))
            value, pointer = self.resolve(value["$ref"], pointer)
        return self.object(value, pointer), pointer

    def object(self, value: Json, pointer: str) -> JsonObject:
        if isinstance(value, dict):
            return value
        raise self.error(pointer, "expected an object")

    def array(self, value: Json, pointer: str) -> list[Json]:
        if isinstance(value, list):
            return value
        raise self.error(pointer, "expected an array")

    def object_at(self, holder: JsonObject, key: str, pointer: str) -> JsonObject:
        return self.object(holder[key], join_pointer(pointer, key)) if key in holder else {}

    def array_at(self, holder: JsonObject, key: str, pointer: str) -> list[Json]:
        return self.array(holder[key], join_pointer(pointer, key)) if key in holder else []

    def text_at(self, holder: JsonObject, key: str, pointer: str) -> str:
        value = holder.get(key)
        if not isinstance(value, str):
            raise self.error(join_pointer(pointer, key), "expected a string")
        return value

    def error(self, pointer: str, problem: str) -> DocumentError:
        line = self.line_of(pointer)
        place = f"{self.name}:{line}" if line else self.name
        return DocumentError(f"{place}: #{pointer}: {problem}")

    def _info(self, key: str) -> str:
        info = self.root.get("info")
        value = info.get(key) if isinstance(info, dict) else None
        return str(value) if isinstance(value, str | int | float) else ""

    def _read_version(self) -> str:
        if "swagger" in self.root:
            raise DocumentError(f"{self.name}: Swagger 2.0 is not supported; convert it to 3.x")
        version = str(self.root.get("openapi", ""))
        if version not in ("3.0", "3.1") and not version.startswith(("3.0.", "3.1.")):
            raise DocumentError(
                f"{self.name}: 'openapi' must be 3.0.x or 3.1.x, found {version[:40]!r}"
            )
        return version

    def _index_containers(self) -> None:
        pending: list[tuple[Json, str]] = [(self.root, "")]
        while pending:
            value, pointer = pending.pop()
            if not isinstance(value, dict | list) or id(value) in self._pointers:
                continue
            self._pointers[id(value)] = pointer
            if isinstance(value, dict):
                anchor = value.get("$anchor")
                if isinstance(anchor, str):
                    self._anchors.setdefault(anchor, pointer)
                children = [(child, join_pointer(pointer, key)) for key, child in value.items()]
            else:
                children = [(child, f"{pointer}/{index}") for index, child in enumerate(value)]
            pending.extend(reversed(children))


def _parse_by_kind(name: str, text: str, limits: Limits) -> ParsedTree:
    suffix = Path(name).suffix.lower()
    if suffix == ".json":
        return parse_json(text, limits)
    if text.lstrip()[:1] in ("{", "["):
        try:
            return parse_json(text, limits)
        except DocumentError:
            return parse_yaml(text, limits)
    return parse_yaml(text, limits)


def parse_text(name: str, text: str, limits: Limits = DEFAULT_LIMITS) -> ParsedTree:
    try:
        return _parse_by_kind(name, text, limits)
    except DocumentError as error:
        raise DocumentError(f"{name}: {error}") from error
    except LimitError as error:
        raise LimitError(f"{name}: {error}") from error


def read_text(source: str, limits: Limits = DEFAULT_LIMITS) -> str:
    try:
        if source == "-":
            data = sys.stdin.buffer.read(limits.max_bytes + 1)
        else:
            with Path(source).open("rb") as stream:
                data = stream.read(limits.max_bytes + 1)
    except OSError as error:
        raise DocumentError(f"cannot read {source}: {error.strerror or error}") from error
    if len(data) > limits.max_bytes:
        raise LimitError(f"{source}: file is larger than {limits.max_bytes} bytes")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise DocumentError(f"{source}: file is not valid UTF-8") from error


def load_document(source: str, limits: Limits = DEFAULT_LIMITS) -> Document:
    name = "stdin" if source == "-" else source
    return Document(name, parse_text(name, read_text(source, limits), limits))


def document_from_text(name: str, text: str, limits: Limits = DEFAULT_LIMITS) -> Document:
    return Document(name, parse_text(name, text, limits))
