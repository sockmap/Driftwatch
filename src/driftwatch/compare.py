import re
from dataclasses import dataclass

from driftwatch.document import Document, join_pointer
from driftwatch.findings import Collector, Finding, Usage
from driftwatch.jsontypes import Json, JsonObject, canonical, subset
from driftwatch.limits import DEFAULT_LIMITS, Budget, Limits
from driftwatch.rules import Direction
from driftwatch.schema import Property, SchemaReader
from driftwatch.schema_diff import SchemaComparer

_USAGE_COST = 20
METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
_IGNORED_HEADERS = frozenset({"accept", "content-type", "authorization"})
_TEMPLATE = re.compile(r"\{([^{}/]*)\}")
_DEFAULT_STYLES = {"query": "form", "cookie": "form", "path": "simple", "header": "simple"}
_SCHEME_FIELDS = ("type", "scheme", "in", "name", "openIdConnectUrl")

type Located = tuple[JsonObject, str]


@dataclass(frozen=True, slots=True)
class Parameter:
    raw: JsonObject
    pointer: str
    place: str
    name: str

    @property
    def is_required(self) -> bool:
        return self.place == "path" or self.raw.get("required") is True


@dataclass(frozen=True, slots=True)
class Operation:
    raw: JsonObject
    pointer: str
    item: JsonObject
    item_pointer: str
    template: str


def template_shape(template: str) -> str:
    return _TEMPLATE.sub("{}", template)


def template_names(template: str) -> list[str]:
    return _TEMPLATE.findall(template)


def media_key(name: str) -> str:
    parts = [part.strip().lower() for part in name.split(";")]
    return ";".join([parts[0], *(part for part in parts[1:] if not part.startswith("charset="))])


def media_covers(wide: str, narrow: str) -> bool:
    if wide == narrow or wide == "*/*":
        return True
    return wide.endswith("/*") and narrow.startswith(wide[:-1])


def status_covers(wide: str, narrow: str) -> bool:
    return wide in (narrow, "default") or (_is_status_range(wide) and narrow[:1] == wide[0])


def wider_media(name: str) -> tuple[str, ...]:
    return (name, name.split("/")[0] + "/*", "*/*")


def wider_statuses(status: str) -> tuple[str, ...]:
    return (status, f"{status[:1]}XX", f"{status[:1]}xx", "default")


def _is_status_range(status: str) -> bool:
    return len(status) == 3 and status[1:].upper() == "XX"


def first_known(names: tuple[str, ...], options: dict[str, Located]) -> str | None:
    return next((name for name in names if name in options), None)


class ApiReader:
    def __init__(self, document: Document) -> None:
        self.document = document
        self.paths = self._items("paths")
        self.webhooks = self._items("webhooks")

    def _items(self, key: str) -> dict[str, Located]:
        document = self.document
        items: dict[str, Located] = {}
        for name, raw in document.object_at(document.root, key, "").items():
            if name.startswith("x-"):
                continue
            pointer = join_pointer("", key, name)
            holder = document.object(raw, pointer)
            if "$ref" not in holder:
                items[name] = (holder, pointer)
                continue
            target, target_pointer = document.follow(holder, pointer)
            siblings = {field: value for field, value in holder.items() if field != "$ref"}
            items[name] = ({**target, **siblings}, target_pointer)
        return items

    def operations(self, item: Located, template: str) -> dict[str, Operation]:
        raw, pointer = item
        found: dict[str, Operation] = {}
        for method in METHODS:
            if method in raw:
                place = join_pointer(pointer, method)
                operation = self.document.object(raw[method], place)
                found[method] = Operation(operation, place, raw, pointer, template)
        return found

    def parameters(self, operation: Operation) -> dict[tuple[str, str], Parameter]:
        document = self.document
        positions = {name: str(i) for i, name in enumerate(template_names(operation.template))}
        found: dict[tuple[str, str], Parameter] = {}
        for holder, pointer in (
            (operation.item, operation.item_pointer),
            (operation.raw, operation.pointer),
        ):
            for index, raw in enumerate(document.array_at(holder, "parameters", pointer)):
                target, place = document.follow(raw, join_pointer(pointer, "parameters", index))
                name = document.text_at(target, "name", place)
                location = document.text_at(target, "in", place)
                if location == "header" and name.lower() in _IGNORED_HEADERS:
                    continue
                key = name.lower() if location == "header" else name
                if location == "path":
                    key = positions.get(name, name)
                found[(location, key)] = Parameter(target, place, location, name)
        return found

    def contents(self, holder: JsonObject, pointer: str) -> dict[str, Located]:
        document = self.document
        place = join_pointer(pointer, "content")
        found: dict[str, Located] = {}
        for name, raw in document.object_at(holder, "content", pointer).items():
            here = join_pointer(place, name)
            found[media_key(name)] = (document.object(raw, here), here)
        return found

    def named(self, holder: JsonObject, key: str, pointer: str) -> dict[str, Located]:
        document = self.document
        return {
            name: document.follow(raw, join_pointer(pointer, key, name))
            for name, raw in document.object_at(holder, key, pointer).items()
            if not name.startswith("x-") or key == "headers"
        }

    def headers(self, holder: JsonObject, pointer: str) -> dict[str, Located]:
        headers = self.named(holder, "headers", pointer)
        return {name.lower(): item for name, item in headers.items() if name != "Content-Type"}

    def schema_side(self, holder: Located) -> Property:
        raw, pointer = holder
        if "schema" in raw:
            return Property((raw["schema"],), join_pointer(pointer, "schema"))
        for content in self.contents(raw, pointer).values():
            return self.schema_side(content)
        return Property((True,), pointer)


class ApiComparer:
    def __init__(self, old: Document, new: Document, limits: Limits) -> None:
        self._budget = Budget(limits.max_work)
        self._old = ApiReader(old)
        self._new = ApiReader(new)
        self._collector = Collector(old, new)
        self._schemas = SchemaComparer(
            SchemaReader(old, self._budget), SchemaReader(new, self._budget), self._budget
        )

    def run(self) -> list[Finding]:
        self._compare_servers()
        self._compare_paths()
        self._compare_webhooks()
        return self._collector.sorted()

    def _compare_schemas(
        self, direction: Direction, old: Located, new: Located, usage: Usage
    ) -> None:
        start = self._schemas.register(
            direction, self._old.schema_side(old), self._new.schema_side(new)
        )
        for reached in self._schemas.reached_from(start):
            self._budget.spend(_USAGE_COST)
            change = reached.change
            self._collector.add(
                change.rule,
                change.message,
                Usage(usage.operation, usage.section, reached.path),
                change.old_pointer,
                change.new_pointer,
                change.old_value,
                change.new_value,
            )

    def _compare_servers(self) -> None:
        old, new = self._server_urls(self._old), self._server_urls(self._new)
        usage = Usage("API", "servers")
        for url, pointer in old.items():
            if url not in new:
                message = f"server {canonical(url)} was removed"
                self._collector.add("server-removed", message, usage, pointer, "/servers", url)
        for url, pointer in new.items():
            if url not in old:
                message = f"server {canonical(url)} was added"
                self._collector.add("server-added", message, usage, "/servers", pointer, None, url)

    def _server_urls(self, reader: ApiReader) -> dict[str, str]:
        document = reader.document
        found: dict[str, str] = {}
        for index, raw in enumerate(document.array_at(document.root, "servers", "")):
            pointer = join_pointer("/servers", index)
            server = document.object(raw, pointer)
            found[document.text_at(server, "url", pointer).rstrip("/") or "/"] = pointer
        return found

    def _compare_paths(self) -> None:
        old, new = self._old.paths, self._new.paths
        shapes: dict[str, str] = {}
        for template in new:
            if template not in old:
                shapes.setdefault(template_shape(template), template)
        matched: set[str] = set()
        for template, item in old.items():
            partner = template if template in new else shapes.pop(template_shape(template), None)
            if partner is None:
                self._report_missing_path(template, item)
                continue
            matched.add(partner)
            self._compare_path(template, item, partner, new[partner])
        for template, item in new.items():
            if template not in matched:
                methods = ", ".join(self._new.operations(item, template)).upper()
                message = f"path {template} was added ({methods or 'no operations'})"
                self._collector.add("path-added", message, Usage(template), "/paths", item[1])

    def _report_missing_path(self, template: str, item: Located) -> None:
        methods = ", ".join(self._old.operations(item, template)).upper()
        message = f"path {template} was removed ({methods or 'no operations'})"
        self._collector.add("path-removed", message, Usage(template), item[1], "/paths")

    def _compare_path(
        self, old_template: str, old_item: Located, new_template: str, new_item: Located
    ) -> None:
        old = self._old.operations(old_item, old_template)
        new = self._new.operations(new_item, new_template)
        for method in METHODS:
            label = f"{method.upper()} {new_template}"
            if method in old and method in new:
                self._compare_operation(label, old[method], new[method])
            elif method in old:
                message = f"operation {label} was removed"
                self._collector.add(
                    "operation-removed", message, Usage(label), old[method].pointer, new_item[1]
                )
            elif method in new:
                message = f"operation {label} was added"
                self._collector.add(
                    "operation-added", message, Usage(label), old_item[1], new[method].pointer
                )

    def _compare_operation(self, label: str, old: Operation, new: Operation) -> None:
        self._budget.spend()
        self._compare_operation_labels(label, old, new)
        self._compare_parameters(label, old, new)
        self._compare_request_body(label, old, new)
        self._compare_responses(label, old, new)
        self._compare_security(label, old, new)
        self._compare_callbacks(label, old, new)

    def _compare_operation_labels(self, label: str, old: Operation, new: Operation) -> None:
        old_id, new_id = old.raw.get("operationId"), new.raw.get("operationId")
        if old_id is not None and old_id != new_id:
            self._collector.add(
                "operation-id-changed",
                f"operationId changed from {canonical(old_id)} to {canonical(new_id)}",
                Usage(label),
                join_pointer(old.pointer, "operationId"),
                join_pointer(new.pointer, "operationId") if new_id is not None else new.pointer,
                old_id,
                new_id,
            )
        if new.raw.get("deprecated") is True and old.raw.get("deprecated") is not True:
            self._collector.add(
                "operation-deprecated",
                f"operation {label} is now deprecated",
                Usage(label),
                old.pointer,
                join_pointer(new.pointer, "deprecated"),
            )

    def _compare_parameters(self, label: str, old: Operation, new: Operation) -> None:
        old_parameters = self._old.parameters(old)
        new_parameters = self._new.parameters(new)
        for key, parameter in old_parameters.items():
            if key in new_parameters:
                self._compare_parameter(label, parameter, new_parameters[key])
                continue
            message = f"{parameter.place} parameter {canonical(parameter.name)} was removed"
            self._collector.add(
                "parameter-removed",
                message,
                _usage(label, parameter),
                parameter.pointer,
                new.pointer,
            )
        for key, parameter in new_parameters.items():
            if key in old_parameters:
                continue
            kind = "required" if parameter.is_required else "optional"
            message = f"{kind} {parameter.place} parameter {canonical(parameter.name)} was added"
            self._collector.add(
                f"parameter-added-{kind}",
                message,
                _usage(label, parameter),
                old.pointer,
                parameter.pointer,
            )

    def _compare_parameter(self, label: str, old: Parameter, new: Parameter) -> None:
        usage = _usage(label, new)
        title = f"{new.place} parameter {canonical(new.name)}"
        if old.is_required != new.is_required:
            state = "required" if new.is_required else "optional"
            self._collector.add(
                f"parameter-became-{state}",
                f"{title} became {state}",
                usage,
                old.pointer,
                new.pointer,
                old.is_required,
                new.is_required,
            )
        old_style, new_style = _serialization(old), _serialization(new)
        if old_style != new_style:
            message = f"{title} is written as {new_style} instead of {old_style}"
            self._collector.add(
                "parameter-serialization-changed",
                message,
                usage,
                old.pointer,
                new.pointer,
                old_style,
                new_style,
            )
        if new.raw.get("deprecated") is True and old.raw.get("deprecated") is not True:
            place = join_pointer(new.pointer, "deprecated")
            message = f"{title} is now deprecated"
            self._collector.add("parameter-deprecated", message, usage, old.pointer, place)
        self._compare_schemas(
            Direction.REQUEST, (old.raw, old.pointer), (new.raw, new.pointer), usage
        )

    def _body(self, reader: ApiReader, operation: Operation) -> Located | None:
        if "requestBody" not in operation.raw:
            return None
        pointer = join_pointer(operation.pointer, "requestBody")
        return reader.document.follow(operation.raw["requestBody"], pointer)

    def _compare_request_body(self, label: str, old: Operation, new: Operation) -> None:
        before, after = self._body(self._old, old), self._body(self._new, new)
        usage = Usage(label, "request body")
        if before is None and after is not None:
            kind = "required" if after[0].get("required") is True else "optional"
            message = f"{kind} request body was added"
            self._collector.add(f"request-body-added-{kind}", message, usage, old.pointer, after[1])
        elif before is not None and after is None:
            message = "request body was removed"
            self._collector.add("request-body-removed", message, usage, before[1], new.pointer)
        elif before is not None and after is not None:
            was_required = before[0].get("required") is True
            is_required = after[0].get("required") is True
            if was_required != is_required:
                state = "required" if is_required else "optional"
                self._collector.add(
                    f"request-body-became-{state}",
                    f"request body became {state}",
                    usage,
                    before[1],
                    after[1],
                    was_required,
                    is_required,
                )
            self._compare_contents(Direction.REQUEST, before, after, usage)

    def _compare_contents(
        self, direction: Direction, old: Located, new: Located, usage: Usage
    ) -> None:
        old_media = self._old.contents(*old)
        new_media = self._new.contents(*new)
        self._budget.spend(1 + len(old_media) * len(new_media))
        for name, media in old_media.items():
            partner = first_known(wider_media(name), new_media)
            here = Usage(usage.operation, f"{usage.section} {name}")
            if partner is not None:
                self._compare_schemas(direction, media, new_media[partner], here)
            elif not any(media_covers(name, other) for other in new_media):
                message = f"media type {name} was removed"
                self._collector.add(
                    f"{direction}-media-type-removed", message, here, media[1], new[1]
                )
        for name, media in new_media.items():
            if name in old_media:
                continue
            here = Usage(usage.operation, f"{usage.section} {name}")
            partner = first_known(wider_media(name), old_media)
            if partner is not None:
                self._compare_schemas(direction, old_media[partner], media, here)
            else:
                message = f"media type {name} was added"
                self._collector.add(
                    f"{direction}-media-type-added", message, here, old[1], media[1]
                )

    def _compare_responses(self, label: str, old: Operation, new: Operation) -> None:
        old_responses = self._old.named(old.raw, "responses", old.pointer)
        new_responses = self._new.named(new.raw, "responses", new.pointer)
        self._budget.spend(1 + len(old_responses) * len(new_responses))
        for status, response in old_responses.items():
            usage = Usage(label, f"response {status}")
            partner = first_known(wider_statuses(status), new_responses)
            if partner is not None:
                self._compare_response(Direction.RESPONSE, response, new_responses[partner], usage)
            elif not any(status_covers(status, other) for other in new_responses):
                kind = _status_kind(status)
                self._collector.add(
                    f"response-{kind}-status-removed",
                    f"response status {status} was removed",
                    usage,
                    response[1],
                    join_pointer(new.pointer, "responses"),
                )
        for status, response in new_responses.items():
            if status in old_responses:
                continue
            usage = Usage(label, f"response {status}")
            partner = first_known(wider_statuses(status), old_responses)
            if partner is not None:
                self._compare_response(Direction.RESPONSE, old_responses[partner], response, usage)
            else:
                self._collector.add(
                    f"response-{_status_kind(status)}-status-added",
                    f"response status {status} was added",
                    usage,
                    join_pointer(old.pointer, "responses"),
                    response[1],
                )

    def _compare_response(
        self, direction: Direction, old: Located, new: Located, usage: Usage
    ) -> None:
        self._compare_headers(direction, old, new, usage)
        self._compare_contents(direction, old, new, usage)

    def _compare_headers(
        self, direction: Direction, old: Located, new: Located, usage: Usage
    ) -> None:
        old_headers, new_headers = self._old.headers(*old), self._new.headers(*new)
        for name, header in old_headers.items():
            here = Usage(usage.operation, f"{usage.section} header {name}")
            was_required = header[0].get("required") is True
            partner = new_headers.get(name)
            if partner is None:
                kind = "required" if was_required else "optional"
                message = f"response header {name} was removed"
                rule = f"response-header-removed-{kind}"
                self._collector.add(rule, message, here, header[1], new[1])
                continue
            is_required = partner[0].get("required") is True
            if was_required != is_required:
                state = "required" if is_required else "optional"
                message = f"response header {name} became {state}"
                rule = f"response-header-became-{state}"
                self._collector.add(
                    rule, message, here, header[1], partner[1], was_required, is_required
                )
            self._compare_schemas(direction, header, partner, here)
        for name, header in new_headers.items():
            if name not in old_headers:
                here = Usage(usage.operation, f"{usage.section} header {name}")
                message = f"response header {name} was added"
                self._collector.add("response-header-added", message, here, old[1], header[1])

    def _compare_security(self, label: str, old: Operation, new: Operation) -> None:
        before = SecurityRules(self._old.document, old)
        after = SecurityRules(self._new.document, new)
        usage = Usage(label, "security")
        self._budget.spend(1 + len(before.options) * len(after.options))
        refused = [option for option in before.options if not after.accepts(option)]
        gained = [option for option in after.options if not before.accepts(option)]
        for option in refused:
            message = f"access with {_show_option(option)} is no longer enough"
            self._collector.add(
                "security-tightened",
                message,
                usage,
                before.pointer,
                after.pointer,
                before.shown,
                after.shown,
            )
        if gained and not refused:
            for option in gained:
                message = f"access with {_show_option(option)} is now enough"
                self._collector.add(
                    "security-loosened",
                    message,
                    usage,
                    before.pointer,
                    after.pointer,
                    before.shown,
                    after.shown,
                )
        for name in sorted(before.schemes() & after.schemes()):
            self._compare_scheme(name, usage)

    def _compare_scheme(self, name: str, usage: Usage) -> None:
        old = _security_scheme(self._old.document, name)
        new = _security_scheme(self._new.document, name)
        if old is None or new is None:
            return
        before, after = subset(old[0], _SCHEME_FIELDS), subset(new[0], _SCHEME_FIELDS)
        if before != after:
            message = f"security scheme {canonical(name)} works differently"
            self._collector.add(
                "security-scheme-changed", message, usage, old[1], new[1], before, after
            )

    def _compare_callbacks(self, label: str, old: Operation, new: Operation) -> None:
        old_callbacks = self._old.named(old.raw, "callbacks", old.pointer)
        new_callbacks = self._new.named(new.raw, "callbacks", new.pointer)
        before = _callback_items(self._old, old_callbacks)
        after = _callback_items(self._new, new_callbacks)
        self._compare_outgoing(f"{label} callback", before, after, old.pointer, new.pointer)

    def _compare_webhooks(self) -> None:
        self._compare_outgoing("webhook", self._old.webhooks, self._new.webhooks, "", "")

    def _compare_outgoing(
        self,
        prefix: str,
        old: dict[str, Located],
        new: dict[str, Located],
        old_holder: str,
        new_holder: str,
    ) -> None:
        for name, item in old.items():
            usage = Usage(f"{prefix} {name}")
            if name not in new:
                message = f"{prefix} {name} was removed"
                self._collector.add("webhook-removed", message, usage, item[1], new_holder)
                continue
            self._compare_outgoing_item(usage, item, new[name])
        for name, item in new.items():
            if name not in old:
                message = f"{prefix} {name} was added"
                usage = Usage(f"{prefix} {name}")
                self._collector.add("webhook-added", message, usage, old_holder, item[1])

    def _compare_outgoing_item(self, usage: Usage, old_item: Located, new_item: Located) -> None:
        old = self._old.operations(old_item, "")
        new = self._new.operations(new_item, "")
        for method in METHODS:
            if method in old and method not in new:
                message = f"{usage.operation} no longer uses {method.upper()}"
                self._collector.add(
                    "webhook-removed", message, usage, old[method].pointer, new_item[1]
                )
            elif method in new and method not in old:
                message = f"{usage.operation} now uses {method.upper()}"
                self._collector.add(
                    "webhook-added", message, usage, old_item[1], new[method].pointer
                )
            elif method in old:
                self._compare_outgoing_call(usage, old[method], new[method])

    def _compare_outgoing_call(self, usage: Usage, old: Operation, new: Operation) -> None:
        before, after = self._body(self._old, old), self._body(self._new, new)
        if before is not None and after is not None:
            here = Usage(usage.operation, "outgoing body")
            self._compare_contents(Direction.RESPONSE, before, after, here)
        elif before is not None:
            message = f"{usage.operation} no longer sends a body"
            self._collector.add("webhook-removed", message, usage, before[1], new.pointer)
        old_replies = self._old.named(old.raw, "responses", old.pointer)
        new_replies = self._new.named(new.raw, "responses", new.pointer)
        for status in old_replies.keys() & new_replies.keys():
            here = Usage(usage.operation, f"receiver reply {status}")
            self._compare_contents(
                Direction.REQUEST, old_replies[status], new_replies[status], here
            )


class SecurityRules:
    def __init__(self, document: Document, operation: Operation) -> None:
        holder, pointer = operation.raw, operation.pointer
        if "security" not in holder:
            holder, pointer = document.root, ""
        raw = document.array_at(holder, "security", pointer)
        self.shown: Json = raw
        self.pointer = join_pointer(pointer, "security") if "security" in holder else pointer
        self.options = [self._option(document, item) for item in raw] or [{}]

    def _option(self, document: Document, raw: Json) -> dict[str, frozenset[str]]:
        entries = document.object(raw, self.pointer)
        return {
            name: frozenset(str(scope) for scope in document.array(scopes, self.pointer))
            for name, scopes in entries.items()
        }

    def accepts(self, held: dict[str, frozenset[str]]) -> bool:
        return any(
            all(name in held and scopes <= held[name] for name, scopes in option.items())
            for option in self.options
        )

    def schemes(self) -> set[str]:
        return {name for option in self.options for name in option}


def _security_scheme(document: Document, name: str) -> Located | None:
    components = document.object_at(document.root, "components", "")
    schemes = document.object_at(components, "securitySchemes", "/components")
    if name not in schemes:
        return None
    return document.follow(schemes[name], join_pointer("/components/securitySchemes", name))


def _show_option(option: dict[str, frozenset[str]]) -> str:
    if not option:
        return "no credentials"
    parts = [
        f"{name} ({', '.join(sorted(scopes))})" if scopes else name
        for name, scopes in option.items()
    ]
    return " and ".join(parts)


def _callback_items(reader: ApiReader, callbacks: dict[str, Located]) -> dict[str, Located]:
    return {
        f"{name} {expression}": reader.document.follow(raw, join_pointer(pointer, expression))
        for name, (callback, pointer) in callbacks.items()
        for expression, raw in callback.items()
        if not expression.startswith("x-")
    }


def _usage(label: str, parameter: Parameter) -> Usage:
    return Usage(label, f"{parameter.place} parameter {parameter.name}")


def _serialization(parameter: Parameter) -> str:
    if "content" in parameter.raw:
        content = parameter.raw["content"]
        return media_key(next(iter(content), "")) if isinstance(content, dict) else "content"
    style = parameter.raw.get("style", _DEFAULT_STYLES.get(parameter.place, "form"))
    explode = parameter.raw.get("explode", style == "form")
    return f"{style}, explode={canonical(explode)}"


def _status_kind(status: str) -> str:
    return "success" if status[:1] in ("1", "2", "3") else "error"


def compare_documents(
    old: Document, new: Document, limits: Limits = DEFAULT_LIMITS
) -> list[Finding]:
    return ApiComparer(old, new, limits).run()
