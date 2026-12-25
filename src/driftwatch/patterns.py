import time

import regex

from driftwatch.errors import LimitError

_CLASS_ESCAPES = {"d": "0-9", "w": "A-Za-z0-9_"}
_ESCAPES = {"d": "[0-9]", "D": "[^0-9]", "w": "[A-Za-z0-9_]", "W": "[^A-Za-z0-9_]"}


def translate_ecma(pattern: str) -> str:
    parts: list[str] = []
    in_class = False
    index = 0
    while index < len(pattern):
        character = pattern[index]
        if character == "\\" and index + 1 < len(pattern):
            text, index = _translate_escape(pattern, index + 1, in_class)
            parts.append(text)
            continue
        if character == "[":
            parts.append("\\[" if in_class else "[")
            in_class = True
        elif character == "]":
            parts.append("]")
            in_class = False
        elif character == "$" and not in_class:
            parts.append(r"\Z")
        else:
            parts.append(character)
        index += 1
    return "".join(parts)


def _translate_escape(pattern: str, index: int, in_class: bool) -> tuple[str, int]:
    letter = pattern[index]
    if letter == "u" and pattern[index + 1 : index + 2] == "{":
        end = pattern.find("}", index)
        digits = pattern[index + 2 : end] if end > 0 else ""
        if digits and all(digit in "0123456789abcdefABCDEF" for digit in digits):
            code = int(digits[:8], 16)
            if code <= 0x10FFFF:
                return regex.escape(chr(code)), end + 1
    table = _CLASS_ESCAPES if in_class else _ESCAPES
    return table.get(letter, "\\" + letter), index + 1


class PatternRunner:
    def __init__(self, seconds: float) -> None:
        self._remaining = seconds
        self._compiled: dict[str, regex.Pattern[str] | None] = {}

    def is_valid(self, pattern: str) -> bool:
        return self._compile(pattern) is not None

    def finds(self, pattern: str, text: str) -> bool:
        compiled = self._compile(pattern)
        if compiled is None:
            return True
        started = time.perf_counter()
        try:
            return compiled.search(text, timeout=max(self._remaining, 0.001)) is not None
        except TimeoutError as error:
            raise LimitError(f"pattern {pattern[:80]!r} takes too long to match") from error
        finally:
            self._remaining -= time.perf_counter() - started

    def _compile(self, pattern: str) -> regex.Pattern[str] | None:
        if pattern not in self._compiled:
            try:
                self._compiled[pattern] = regex.compile(translate_ecma(pattern))
            except (regex.error, OverflowError, RecursionError):
                self._compiled[pattern] = None
        return self._compiled[pattern]
