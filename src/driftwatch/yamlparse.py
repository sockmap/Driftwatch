import re

import yaml

from driftwatch.errors import DocumentError
from driftwatch.jsonparse import parse_number
from driftwatch.jsontypes import Json
from driftwatch.limits import Limits
from driftwatch.tree import ParsedTree, TreeBuilder

_TAG = "tag:yaml.org,2002:"
_NULLS = frozenset({"", "~", "null", "Null", "NULL"})
_TRUE = frozenset({"true", "True", "TRUE"})
_FALSE = frozenset({"false", "False", "FALSE"})
_INTEGER = re.compile(r"[-+]?[0-9]+")
_PREFIXED = re.compile(r"0o[0-7]+|0x[0-9a-fA-F]+")
_FLOAT = re.compile(r"[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?")
_NON_FINITE = re.compile(r"[-+]?\.(?:inf|Inf|INF)|\.(?:nan|NaN|NAN)")

_LOADER: type = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def _plain_value(text: str, line: int) -> Json:
    if text in _NULLS:
        return None
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    if _INTEGER.fullmatch(text) or _FLOAT.fullmatch(text):
        return parse_number(text, line)
    if _PREFIXED.fullmatch(text):
        return int(text[2:], 8 if text[1] == "o" else 16)
    if _NON_FINITE.fullmatch(text):
        raise DocumentError(f"line {line}: {text} is not a JSON number")
    return text


def _scalar_value(event: yaml.ScalarEvent, line: int) -> Json:
    tag = event.tag
    if tag is None or tag == "!":
        plain = tag is None and event.style in (None, "")
        return _plain_value(event.value, line) if plain else str(event.value)
    if tag == _TAG + "str":
        return str(event.value)
    if tag in {_TAG + "int", _TAG + "float", _TAG + "bool", _TAG + "null"}:
        return _plain_value(event.value, line)
    raise DocumentError(f"line {line}: YAML tag {tag!r} is not allowed")


def _check_collection_tag(tag: str | None, allowed: str, line: int) -> None:
    if tag not in (None, "!", _TAG + allowed):
        raise DocumentError(f"line {line}: YAML tag {tag!r} is not allowed")


def _line_of(event: yaml.Event) -> int:
    return event.start_mark.line + 1 if event.start_mark is not None else 1


def _feed(builder: TreeBuilder, event: yaml.Event) -> None:
    line = _line_of(event)
    if isinstance(event, yaml.ScalarEvent):
        if builder.expects_key:
            is_merge = event.value == "<<" and event.style in (None, "")
            builder.key(event.value, line, merge=is_merge)
        else:
            builder.scalar(_scalar_value(event, line), line, event.anchor)
    elif isinstance(event, yaml.MappingStartEvent):
        _check_collection_tag(event.tag, "map", line)
        builder.open({}, line, event.anchor)
    elif isinstance(event, yaml.SequenceStartEvent):
        _check_collection_tag(event.tag, "seq", line)
        builder.open([], line, event.anchor)
    elif isinstance(event, yaml.CollectionEndEvent):
        builder.close()
    elif isinstance(event, yaml.AliasEvent):
        builder.alias(event.anchor or "", line)


def _describe(error: yaml.YAMLError) -> str:
    if isinstance(error, yaml.MarkedYAMLError) and error.problem_mark is not None:
        return f"line {error.problem_mark.line + 1}: {error.problem}"
    return " ".join(str(error).split())


def parse_yaml(text: str, limits: Limits) -> ParsedTree:
    builder = TreeBuilder(limits)
    documents = 0
    try:
        for event in yaml.parse(text, Loader=_LOADER):
            if isinstance(event, yaml.DocumentStartEvent):
                documents += 1
                if documents > 1:
                    raise DocumentError(
                        f"line {_line_of(event)}: only one YAML document per file is allowed"
                    )
            _feed(builder, event)
    except yaml.YAMLError as error:
        raise DocumentError(f"invalid YAML: {_describe(error)}") from error
    return builder.finish()
