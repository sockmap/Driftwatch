import ipaddress
import re
from collections.abc import Callable
from datetime import date, time

from driftwatch.jsontypes import Json, is_integral, is_number

_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_TIME = re.compile(r"([0-9]{2}:[0-9]{2}:)([0-9]{2})(?:\.[0-9]+)?(Z|z|[+-][0-9]{2}:[0-9]{2})")
_UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


def _is_date(text: str) -> bool:
    if not _DATE.fullmatch(text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def _is_time(text: str) -> bool:
    match = _TIME.fullmatch(text)
    if match is None:
        return False
    seconds = "59" if match[2] == "60" else match[2]
    zone = "+00:00" if match[3] in "Zz" else match[3]
    try:
        time.fromisoformat(match[1] + seconds + zone)
    except ValueError:
        return False
    return True


def _is_date_time(text: str) -> bool:
    return text[10:11] in ("T", "t", " ") and _is_date(text[:10]) and _is_time(text[11:])


def _is_address(kind: type[ipaddress.IPv4Address] | type[ipaddress.IPv6Address], text: str) -> bool:
    try:
        kind(text)
    except ValueError:
        return False
    return "%" not in text


_TEXT_FORMATS: dict[str, Callable[[str], bool]] = {
    "date": _is_date,
    "time": _is_time,
    "date-time": _is_date_time,
    "uuid": lambda text: _UUID.fullmatch(text) is not None,
    "ipv4": lambda text: _is_address(ipaddress.IPv4Address, text),
    "ipv6": lambda text: _is_address(ipaddress.IPv6Address, text),
}
_INTEGER_BITS = {"int32": 31, "int64": 63}
CHECKED_FORMATS = (*_TEXT_FORMATS, *_INTEGER_BITS)


def fits_format(name: str, value: Json) -> bool:
    if isinstance(value, str):
        check = _TEXT_FORMATS.get(name)
        return check is None or check(value)
    bits = _INTEGER_BITS.get(name)
    if bits is None or not is_number(value) or not is_integral(value):
        return True
    return isinstance(value, int | float) and -(2**bits) <= value < 2**bits
