from dataclasses import dataclass
from enum import IntEnum, StrEnum


class Severity(IntEnum):
    SAFE = 0
    RISKY = 1
    BREAKING = 2

    @property
    def label(self) -> str:
        return self.name.lower()


class Direction(StrEnum):
    REQUEST = "request"
    RESPONSE = "response"


@dataclass(frozen=True, slots=True)
class Rule:
    id: str
    severity: Severity
    why: str


_SAFE = Severity.SAFE
_RISKY = Severity.RISKY
_BREAKING = Severity.BREAKING

type _Verdict = tuple[Severity, str]

_SCHEMA_RULES: dict[str, tuple[_Verdict, _Verdict]] = {
    "type-widened": (
        (_SAFE, "The server accepts everything it accepted before."),
        (_BREAKING, "Clients can receive a type they never had to parse."),
    ),
    "type-narrowed": (
        (_BREAKING, "Clients that send the dropped type are now rejected."),
        (_SAFE, "Clients already handle every type that is still sent."),
    ),
    "type-changed": (
        (_BREAKING, "Clients keep sending the old type, which is now rejected."),
        (_BREAKING, "Clients parse the old type and receive a different one."),
    ),
    "nullable-added": (
        (_SAFE, "Null is accepted in addition to the old values."),
        (_BREAKING, "Clients that never expected null can now receive it."),
    ),
    "nullable-removed": (
        (_BREAKING, "Clients that send null are now rejected."),
        (_SAFE, "Clients that handle null simply stop seeing it."),
    ),
    "enum-value-added": (
        (_SAFE, "The new value is optional for clients to use."),
        (
            _RISKY,
            "Clients with an exhaustive switch or a closed enum type can fail on a new value.",
        ),
    ),
    "enum-value-removed": (
        (_BREAKING, "Clients that send the removed value are now rejected."),
        (_SAFE, "Clients simply stop receiving the removed value."),
    ),
    "enum-introduced": (
        (_BREAKING, "Values outside the new list used to be accepted and are now rejected."),
        (_SAFE, "The listed values were already possible."),
    ),
    "enum-dropped": (
        (_SAFE, "The server accepts everything it accepted before."),
        (_RISKY, "Clients that rely on the fixed list can receive any value."),
    ),
    "constraint-tightened": (
        (_BREAKING, "Values that used to be accepted are now rejected."),
        (_SAFE, "Every value sent now was already possible."),
    ),
    "constraint-loosened": (
        (_SAFE, "The server accepts everything it accepted before."),
        (_RISKY, "Clients sized or validated for the old limit can receive values outside it."),
    ),
    "constraint-changed": (
        (_RISKY, "The old and new rules cannot be ordered, so some old values may be rejected."),
        (_RISKY, "The old and new rules cannot be ordered, so unseen values may arrive."),
    ),
    "format-changed": (
        (_BREAKING, "Clients keep sending the old wire format."),
        (_BREAKING, "Clients parse the old wire format and receive another."),
    ),
    "format-introduced": (
        (_RISKY, "A server that checks the format rejects values it used to accept."),
        (_SAFE, "The format describes values clients already receive."),
    ),
    "format-dropped": (
        (_SAFE, "The server no longer promises to check the format."),
        (_RISKY, "Clients that parse the old format can receive other text."),
    ),
    "property-added-required": (
        (_BREAKING, "Existing clients do not send the field, so their requests are rejected."),
        (_SAFE, "Clients ignore fields they do not know."),
    ),
    "property-added-optional": (
        (_SAFE, "Existing clients can keep leaving the field out."),
        (_SAFE, "Clients ignore fields they do not know."),
    ),
    "property-added-to-closed-object": (
        (_SAFE, "Existing clients never sent the field."),
        (_RISKY, "The old document promised no extra fields, so strict clients can reject it."),
    ),
    "property-removed-required": (
        (_RISKY, "Clients still send the field and the server no longer documents what it does."),
        (_BREAKING, "Clients were promised the field and no longer receive it."),
    ),
    "property-removed-optional": (
        (_RISKY, "Clients may still send the field and the server silently ignores it."),
        (_RISKY, "Clients that use the field when it is present lose it."),
    ),
    "property-removed-from-closed-object": (
        (_BREAKING, "The object rejects unknown fields, so clients that send it are rejected."),
        (_BREAKING, "The object forbids the field that clients used to read."),
    ),
    "property-became-required": (
        (_BREAKING, "Clients that leave the field out are now rejected."),
        (_SAFE, "Clients that handled a missing field always receive it."),
    ),
    "property-became-optional": (
        (_SAFE, "Clients that always send the field are still accepted."),
        (_BREAKING, "Clients that rely on the field can receive an object without it."),
    ),
    "extra-properties-closed": (
        (_BREAKING, "Requests with extra fields used to be accepted and are now rejected."),
        (_SAFE, "Clients stop receiving extra fields."),
    ),
    "extra-properties-opened": (
        (_SAFE, "The server accepts everything it accepted before."),
        (_RISKY, "Strict clients can receive fields the old document ruled out."),
    ),
    "variant-added": (
        (_SAFE, "The new shape is optional for clients to use."),
        (_BREAKING, "Clients can receive a shape they do not know how to read."),
    ),
    "variant-removed": (
        (_BREAKING, "Clients that send the removed shape are now rejected."),
        (_SAFE, "Clients simply stop receiving the removed shape."),
    ),
    "variants-restructured": (
        (_RISKY, "The alternatives moved, so equivalence with the old shape cannot be shown."),
        (_RISKY, "The alternatives moved, so equivalence with the old shape cannot be shown."),
    ),
    "variants-overlap": (
        (
            _RISKY,
            "A value that fits two alternatives of oneOf is rejected, even one that passed.",
        ),
        (_RISKY, "Clients that enforce oneOf reject a value that fits two of its alternatives."),
    ),
    "discriminator-changed": (
        (_BREAKING, "The server picks the variant from a field old clients do not set this way."),
        (_BREAKING, "Clients pick the variant from a field that no longer works this way."),
    ),
    "composition-changed": (
        (_RISKY, "The keyword is compared as text, so the effect on clients needs a human look."),
        (_RISKY, "The keyword is compared as text, so the effect on clients needs a human look."),
    ),
    "default-changed": (
        (_RISKY, "Clients that leave the value out now get different behaviour."),
        (_SAFE, "The value on the wire is unchanged; only the documented default moved."),
    ),
    "deprecated": (
        (_SAFE, "Nothing stops working yet, but clients should plan to move."),
        (_SAFE, "Nothing stops working yet, but clients should plan to move."),
    ),
}

_API_RULES: dict[str, _Verdict] = {
    "path-removed": (_BREAKING, "Every call to the path now fails."),
    "path-added": (_SAFE, "Existing clients never call it."),
    "operation-removed": (_BREAKING, "Every call to the operation now fails."),
    "operation-added": (_SAFE, "Existing clients never call it."),
    "operation-deprecated": (_SAFE, "Nothing stops working yet, but clients should plan to move."),
    "operation-id-changed": (
        _RISKY,
        "Generated clients name their methods after it, so regenerated code no longer compiles.",
    ),
    "parameter-added-required": (_BREAKING, "Existing clients do not send it and are rejected."),
    "parameter-added-optional": (_SAFE, "Existing clients can keep leaving it out."),
    "parameter-removed": (_RISKY, "Clients still send it and the server silently ignores it."),
    "parameter-became-required": (_BREAKING, "Clients that leave it out are now rejected."),
    "parameter-became-optional": (_SAFE, "Clients that always send it are still accepted."),
    "parameter-serialization-changed": (
        _BREAKING,
        "The server parses the value differently from how clients write it.",
    ),
    "parameter-deprecated": (_SAFE, "Nothing stops working yet, but clients should plan to move."),
    "request-body-added-required": (_BREAKING, "Existing clients send no body and are rejected."),
    "request-body-added-optional": (_SAFE, "Existing clients can keep sending no body."),
    "request-body-removed": (_RISKY, "Clients still send a body and the server ignores it."),
    "request-body-became-required": (_BREAKING, "Clients that send no body are now rejected."),
    "request-body-became-optional": (_SAFE, "Clients that always send a body are still accepted."),
    "request-media-type-added": (_SAFE, "Clients can keep sending the old media type."),
    "request-media-type-removed": (_BREAKING, "Clients that send the media type are rejected."),
    "response-success-status-added": (_RISKY, "Clients that check for one status can miss it."),
    "response-error-status-added": (_SAFE, "Clients already need a path for failed calls."),
    "response-success-status-removed": (_BREAKING, "Clients wait for a status that never comes."),
    "response-error-status-removed": (_RISKY, "Clients that handle this error may see another."),
    "response-media-type-added": (_SAFE, "Clients can keep asking for the old media type."),
    "response-media-type-removed": (_BREAKING, "Clients that read the media type cannot get it."),
    "response-header-added": (_SAFE, "Clients ignore headers they do not know."),
    "response-header-removed-required": (_BREAKING, "Clients were promised the header."),
    "response-header-removed-optional": (_RISKY, "Clients that use the header lose it."),
    "response-header-became-optional": (_BREAKING, "Clients that rely on it can miss it."),
    "response-header-became-required": (_SAFE, "Clients always receive the header."),
    "security-tightened": (_BREAKING, "Credentials that used to be enough are now refused."),
    "security-loosened": (_SAFE, "Every credential that worked before still works."),
    "security-scheme-changed": (_BREAKING, "Clients present credentials the old way."),
    "server-removed": (_RISKY, "Clients that use the base URL depend on it staying online."),
    "server-added": (_SAFE, "Clients can keep using the old base URL."),
    "webhook-added": (_SAFE, "Receivers that did not subscribe are not affected."),
    "webhook-removed": (_BREAKING, "Receivers wait for a call that never comes."),
}


def _build_catalog() -> dict[str, Rule]:
    catalog: dict[str, Rule] = {}
    for name, verdicts in _SCHEMA_RULES.items():
        for direction, (severity, why) in zip(Direction, verdicts, strict=True):
            rule_id = f"{direction}-{name}"
            catalog[rule_id] = Rule(rule_id, severity, why)
    for rule_id, (severity, why) in _API_RULES.items():
        catalog[rule_id] = Rule(rule_id, severity, why)
    return catalog


CATALOG = _build_catalog()


def schema_rule(direction: Direction, change: str) -> Rule:
    return CATALOG[f"{direction}-{change}"]
