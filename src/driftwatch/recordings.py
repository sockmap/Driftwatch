import base64
import binascii
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from driftwatch.document import join_pointer, parse_text, read_text
from driftwatch.errors import DocumentError
from driftwatch.jsontypes import Json, JsonObject
from driftwatch.limits import DEFAULT_LIMITS, Limits


@dataclass(frozen=True, slots=True)
class Recording:
    source: str
    method: str
    path: str
    status: str
    headers: dict[str, str] = field(default_factory=dict)
    media_type: str = ""
    body: Json = None
    has_body: bool = False
    text: str | None = None
    is_truncated: bool = False


@dataclass(frozen=True, slots=True)
class RecordingSet:
    recordings: list[Recording]
    aborted: int


def load_recordings(source: str, limits: Limits = DEFAULT_LIMITS) -> RecordingSet:
    name = "stdin" if source == "-" else source
    root = parse_text(name, read_text(source, limits), limits).root
    if isinstance(root, dict) and isinstance(root.get("log"), dict):
        return _Reader(name).har(root)
    if isinstance(root, dict) and "responses" in root:
        return _Reader(name).plain(root)
    raise DocumentError(f"{name}: expected a HAR file or an object with a 'responses' list")


class _Reader:
    def __init__(self, name: str) -> None:
        self._name = name

    def har(self, root: JsonObject) -> RecordingSet:
        log = self._object(root["log"], "/log")
        recordings: list[Recording] = []
        aborted = 0
        for index, raw in enumerate(self._array(log.get("entries"), "/log/entries")):
            pointer = join_pointer("/log/entries", index)
            entry = self._object(raw, pointer)
            response = self._object(entry.get("response"), pointer + "/response")
            if response.get("status") == 0:
                aborted += 1
                continue
            recordings.append(self._har_entry(entry, response, pointer))
        return RecordingSet(recordings, aborted)

    def _har_entry(self, entry: JsonObject, response: JsonObject, pointer: str) -> Recording:
        request = self._object(entry.get("request"), pointer + "/request")
        headers: dict[str, str] = {}
        place = pointer + "/response/headers"
        for index, raw in enumerate(self._array(response.get("headers", []), place)):
            header = self._object(raw, join_pointer(place, index))
            name = self._text(header, "name", place)
            headers[name.lower()] = self._text(header, "value", place)
        content = self._object(response.get("content", {}), pointer + "/response/content")
        text = self._har_text(content, pointer + "/response/content")
        size = content.get("size")
        is_truncated = text is None and isinstance(size, int) and size > 0
        media_type = str(content.get("mimeType") or headers.get("content-type", ""))
        return Recording(
            source=f"entry {pointer.rsplit('/', 1)[-1]}",
            method=self._text(request, "method", pointer + "/request").lower(),
            path=self._url_path(self._text(request, "url", pointer + "/request"), pointer),
            status=self._status(response, pointer + "/response"),
            headers=headers,
            media_type=media_type,
            has_body=bool(text),
            text=text,
            is_truncated=is_truncated,
        )

    def _har_text(self, content: JsonObject, pointer: str) -> str | None:
        text = content.get("text")
        if text is None:
            return None
        if not isinstance(text, str):
            raise self._error(pointer + "/text", "expected a string")
        if content.get("encoding") != "base64":
            return text
        try:
            return base64.b64decode(text, validate=True).decode("utf-8", "replace")
        except (binascii.Error, ValueError) as error:
            raise self._error(pointer + "/text", "invalid base64") from error

    def plain(self, root: JsonObject) -> RecordingSet:
        recordings: list[Recording] = []
        for index, raw in enumerate(self._array(root["responses"], "/responses")):
            pointer = join_pointer("/responses", index)
            entry = self._object(raw, pointer)
            headers = {
                name.lower(): str(value)
                for name, value in self._object(
                    entry.get("headers", {}), pointer + "/headers"
                ).items()
            }
            has_body = "body" in entry
            fallback = "application/json" if has_body else ""
            recordings.append(
                Recording(
                    source=f"response {index}",
                    method=self._text(entry, "method", pointer).lower(),
                    path=self._url_path(self._text(entry, "path", pointer), pointer),
                    status=self._status(entry, pointer),
                    headers=headers,
                    media_type=headers.get("content-type", fallback),
                    body=entry.get("body"),
                    has_body=has_body,
                )
            )
        return RecordingSet(recordings, 0)

    def _url_path(self, url: str, pointer: str) -> str:
        try:
            return urlsplit(url).path or "/"
        except ValueError as error:
            raise self._error(pointer, f"invalid URL {url[:80]!r}") from error

    def _status(self, holder: JsonObject, pointer: str) -> str:
        status = holder.get("status")
        if isinstance(status, bool) or not isinstance(status, int) or not 100 <= status <= 599:
            raise self._error(pointer + "/status", "expected an HTTP status code")
        return str(status)

    def _object(self, value: Json, pointer: str) -> JsonObject:
        if isinstance(value, dict):
            return value
        raise self._error(pointer, "expected an object")

    def _array(self, value: Json, pointer: str) -> list[Json]:
        if isinstance(value, list):
            return value
        raise self._error(pointer, "expected a list")

    def _text(self, holder: JsonObject, key: str, pointer: str) -> str:
        value = holder.get(key)
        if isinstance(value, str):
            return value
        raise self._error(join_pointer(pointer, key), "expected a string")

    def _error(self, pointer: str, problem: str) -> DocumentError:
        return DocumentError(f"{self._name}: #{pointer}: {problem}")
