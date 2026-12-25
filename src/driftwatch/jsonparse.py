import json
import math
import re

from driftwatch.errors import DocumentError
from driftwatch.jsontypes import Json
from driftwatch.limits import Limits
from driftwatch.tree import ParsedTree, TreeBuilder

_TOKEN = re.compile(
    r"[ \t\r\n]*+(?:"
    r"(?P<punct>[{}\[\],:])"
    r'|(?P<string>"[^"\\\x00-\x1f]*+(?:\\.[^"\\\x00-\x1f]*+)*+")'
    r"|(?P<number>-?(?:0|[1-9][0-9]*+)(?:\.[0-9]++)?(?:[eE][+-]?[0-9]++)?)"
    r"|(?P<word>true|false|null)"
    r")"
)
_BLANK = re.compile(r"[ \t\r\n]*+")
_WORDS: dict[str, Json] = {"true": True, "false": False, "null": None}

_VALUE = "a value"
_VALUE_OR_END = "a value or ']'"
_KEY = "a quoted key"
_KEY_OR_END = "a quoted key or '}'"
_COLON = "':'"
_SEPARATOR = "',' or a closing bracket"
_NOTHING = "the end of the file"


class _JsonReader:
    def __init__(self, text: str, limits: Limits) -> None:
        self._text = text
        self._builder = TreeBuilder(limits)
        self._closers: list[str] = []
        self._expected = _VALUE
        self._line = 1
        self._counted_to = 0

    def read(self) -> ParsedTree:
        position = 0
        end = len(self._text)
        while True:
            match = _TOKEN.match(self._text, position)
            if match is None:
                break
            self._advance(match.end() - len(match[0].lstrip(" \t\r\n")))
            self._accept(match)
            position = match.end()
        blank = _BLANK.match(self._text, position)
        stop = blank.end() if blank else position
        if stop < end or self._expected != _NOTHING:
            self._advance(stop)
            self._fail("the file ends" if stop >= end else "unexpected text")
        return self._builder.finish()

    def _advance(self, position: int) -> None:
        self._line += self._text.count("\n", self._counted_to, position)
        self._counted_to = position

    def _fail(self, problem: str) -> None:
        raise DocumentError(f"line {self._line}: {problem} where {self._expected} was expected")

    def _accept(self, match: re.Match[str]) -> None:
        kind = match.lastgroup
        token = match[kind or 0]
        if kind == "punct":
            self._punctuation(token)
        elif self._expected in (_KEY, _KEY_OR_END):
            if kind != "string":
                self._fail(f"{token[:40]!r} found")
            self._builder.key(self._decode(token), self._line)
            self._expected = _COLON
        elif self._expected in (_VALUE, _VALUE_OR_END):
            self._builder.scalar(self._scalar(kind or "", token), self._line)
            self._after_value()
        else:
            self._fail(f"{token[:40]!r} found")

    def _punctuation(self, token: str) -> None:
        expected = self._expected
        takes_value = expected in (_VALUE, _VALUE_OR_END)
        if token == "{" and takes_value:
            self._builder.open({}, self._line, None)
            self._closers.append("}")
            self._expected = _KEY_OR_END
        elif token == "[" and takes_value:
            self._builder.open([], self._line, None)
            self._closers.append("]")
            self._expected = _VALUE_OR_END
        elif token == ":" and expected == _COLON:
            self._expected = _VALUE
        elif token == "," and expected == _SEPARATOR:
            self._expected = _KEY if self._closers[-1] == "}" else _VALUE
        elif token in "]}" and self._can_close(token):
            self._closers.pop()
            self._builder.close()
            self._after_value()
        else:
            self._fail(f"{token!r} found")

    def _can_close(self, token: str) -> bool:
        if not self._closers or self._closers[-1] != token:
            return False
        return self._expected in (_SEPARATOR, _VALUE_OR_END, _KEY_OR_END)

    def _after_value(self) -> None:
        self._expected = _SEPARATOR if self._closers else _NOTHING

    def _decode(self, token: str) -> str:
        if "\\" not in token:
            return token[1:-1]
        try:
            return str(json.loads(token))
        except ValueError as error:
            raise DocumentError(f"line {self._line}: invalid escape in a string") from error

    def _scalar(self, kind: str, token: str) -> Json:
        if kind == "string":
            return self._decode(token)
        if kind == "word":
            return _WORDS[token]
        return parse_number(token, self._line)


def parse_number(token: str, line: int) -> int | float:
    try:
        if token.lstrip("+-").isdigit():
            return int(token)
        value = float(token)
    except ValueError as error:
        raise DocumentError(f"line {line}: number has too many digits") from error
    if not math.isfinite(value):
        raise DocumentError(f"line {line}: number {token[:40]} is out of range")
    return value


def parse_json(text: str, limits: Limits) -> ParsedTree:
    return _JsonReader(text, limits).read()
