import re
from dataclasses import dataclass, field

from driftwatch.errors import DocumentError, LimitError
from driftwatch.jsontypes import Json, JsonObject
from driftwatch.limits import Limits

type LineIndex = dict[tuple[int, str | int], int]

_SURROGATE = re.compile("[\ud800-\udfff]")


@dataclass(frozen=True, slots=True)
class ParsedTree:
    root: Json
    lines: LineIndex
    retained: tuple[Json, ...]


@dataclass(slots=True)
class _Frame:
    container: JsonObject | list[Json]
    anchor: str | None
    size: int = 1
    height: int = 1
    key: str | None = None
    key_line: int = 0
    merging: bool = False
    merged: list[JsonObject] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _Anchored:
    value: Json
    size: int
    height: int


class TreeBuilder:
    def __init__(self, limits: Limits) -> None:
        self._limits = limits
        self._stack: list[_Frame] = []
        self._anchors: dict[str, _Anchored] = {}
        self._lines: LineIndex = {}
        self._retained: list[Json] = []
        self._count = 0
        self._finished = False
        self._root: Json = None

    @property
    def expects_key(self) -> bool:
        if not self._stack:
            return False
        frame = self._stack[-1]
        return isinstance(frame.container, dict) and frame.key is None and not frame.merging

    def open(self, container: JsonObject | list[Json], line: int, anchor: str | None) -> None:
        if self.expects_key:
            raise DocumentError(f"line {line}: mapping keys must be plain scalars")
        if len(self._stack) >= self._limits.max_depth:
            raise LimitError(f"line {line}: nesting is deeper than {self._limits.max_depth} levels")
        self._count_node(line)
        self._mark_line(line)
        self._forget(anchor)
        self._stack.append(_Frame(container, anchor))

    def close(self) -> None:
        frame = self._stack.pop()
        if isinstance(frame.container, dict):
            self._apply_merges(frame)
        self._remember(frame.anchor, frame.container, frame.size, frame.height)
        self._attach(frame.container, frame.size, frame.height)

    def key(self, text: str, line: int, merge: bool = False) -> None:
        self._count_node(line)
        self._reject_surrogates(text, line)
        frame = self._stack[-1]
        frame.key_line = line
        if merge:
            frame.merging = True
            return
        if text in frame.container:
            raise DocumentError(f"line {line}: duplicate key {text!r}")
        frame.key = text

    def scalar(self, value: Json, line: int, anchor: str | None = None) -> None:
        self._count_node(line)
        if isinstance(value, str):
            self._reject_surrogates(value, line)
        self._mark_line(line)
        self._remember(anchor, value, 1, 0)
        self._attach(value, 1, 0)

    def alias(self, name: str, line: int) -> None:
        if self.expects_key:
            raise DocumentError(f"line {line}: an alias cannot be used as a key")
        target = self._anchors.get(name)
        if target is None:
            raise DocumentError(f"line {line}: alias *{name} is undefined or contains itself")
        if len(self._stack) + target.height > self._limits.max_depth:
            raise LimitError(
                f"line {line}: alias *{name} nests deeper than {self._limits.max_depth} levels"
            )
        self._count_node(line)
        self._mark_line(line)
        self._attach(target.value, target.size, target.height)

    def finish(self) -> ParsedTree:
        if not self._finished:
            raise DocumentError("the document is empty")
        return ParsedTree(self._root, self._lines, tuple(self._retained))

    def _count_node(self, line: int) -> None:
        self._count += 1
        if self._count > self._limits.max_nodes:
            raise LimitError(f"line {line}: more than {self._limits.max_nodes} values")

    def _reject_surrogates(self, text: str, line: int) -> None:
        if not text.isascii() and _SURROGATE.search(text):
            raise DocumentError(f"line {line}: text contains an unpaired surrogate")

    def _forget(self, anchor: str | None) -> None:
        if anchor is not None:
            self._anchors.pop(anchor, None)

    def _remember(self, anchor: str | None, value: Json, size: int, height: int) -> None:
        if anchor is not None:
            self._anchors[anchor] = _Anchored(value, size, height)

    def _mark_line(self, line: int) -> None:
        if not self._stack:
            return
        frame = self._stack[-1]
        if isinstance(frame.container, list):
            self._lines[(id(frame.container), len(frame.container))] = line
        elif frame.key is not None:
            self._lines[(id(frame.container), frame.key)] = frame.key_line

    def _attach(self, value: Json, size: int, height: int) -> None:
        if not self._stack:
            self._root = value
            self._finished = True
            return
        frame = self._stack[-1]
        frame.size += size
        frame.height = max(frame.height, height + 1)
        if frame.size > self._limits.max_nodes:
            raise LimitError(f"aliases expand to more than {self._limits.max_nodes} values")
        if isinstance(frame.container, list):
            frame.container.append(value)
        elif frame.merging:
            frame.merging = False
            self._collect_merge(frame, value)
        elif frame.key is not None:
            frame.container[frame.key] = value
            frame.key = None

    def _collect_merge(self, frame: _Frame, value: Json) -> None:
        self._retained.append(value)
        sources = value if isinstance(value, list) else [value]
        for source in sources:
            if not isinstance(source, dict):
                raise DocumentError(f"line {frame.key_line}: '<<' needs a mapping to merge")
            frame.merged.append(source)

    def _apply_merges(self, frame: _Frame) -> None:
        target = frame.container
        if not isinstance(target, dict):
            return
        for source in frame.merged:
            for key, value in source.items():
                if key not in target:
                    target[key] = value
                    line = self._lines.get((id(source), key))
                    if line is not None:
                        self._lines[(id(target), key)] = line
