"""Local, offline form-fixture extraction. No browser I/O or submission.

Only explicitly reviewed static strings survive. Never commit raw snapshots.
Aliases in output are within one snapshot, not usable as live selectors.
Inspect the exported fixture in a text editor before sharing.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from html import escape
from html.parser import HTMLParser
import re
from typing import Mapping, Iterable

_MAX_INPUT = 4_000_000
_MAX_NODES = 30_000
_ALIAS = "cm-redacted-"
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_.:\-\[\]]{0,95}\Z")
_TAGS = frozenset("form fieldset legend label div section article main header footer nav ul ol li table thead tbody tr th td input textarea select option optgroup button span p h1 h2 h3 h4".split())
_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_SKIP = frozenset("script style template noscript svg math iframe object embed canvas video audio textarea".split()) - {"textarea"}
_CONTROL = frozenset({"input", "select", "textarea"})
_TYPES = frozenset("text password email tel number date time datetime-local month week search url checkbox radio file color range button submit reset image hidden".split())
_BOOLEANS = frozenset({"required", "disabled", "readonly", "multiple", "hidden"})
_IDS = frozenset({"id", "name", "for", "aria-labelledby", "aria-describedby"})
_LABELS = frozenset({"aria-label", "placeholder", "title", "label"})
_LIMITS = frozenset({"minlength", "maxlength", "size", "rows", "cols"})
_ROLES = frozenset("form group radiogroup tab tablist tabpanel list listitem button checkbox radio combobox option textbox".split())

class SnapshotError(ValueError):
    """Fixed diagnostic only; never includes untrusted HTML or values."""


def _approved(value: str, approved: frozenset[str]) -> bool:
    return value in approved and not value.startswith(_ALIAS)


class _Extractor(HTMLParser):
    def __init__(self, approved: Mapping[str, Iterable[str]]):
        super().__init__(convert_charrefs=True)
        allowed = _IDS | _LABELS | {"option_value", "option_text", "static_text", "pattern", "min", "max", "step"} | _LIMITS
        self.approved = {}
        for key, values in approved.items():
            if key not in allowed or isinstance(values, (str, bytes)):
                raise SnapshotError("Invalid reviewed-static manifest")
            values = frozenset(values)
            if any(not isinstance(v, str) or not v or len(v) > 160 or v.startswith(_ALIAS) for v in values):
                raise SnapshotError("Invalid reviewed-static manifest")
            if key in _IDS and any(not _IDENTIFIER.fullmatch(v) for v in values):
                raise SnapshotError("Invalid reviewed identifier")
            self.approved[key] = values
        # References will use the same reviewed identifiers as id attributes.
        self.approved["for"] = self.approved.get("id", frozenset()) & self.approved.get("for", self.approved.get("id", frozenset()))
        for key in ("aria-labelledby", "aria-describedby"):
            self.approved[key] = self.approved.get("id", frozenset()) & self.approved.get(key, self.approved.get("id", frozenset()))
        self.aliases = {}
        self.out = []
        self.stack = []
        self.nodes = 0

    def _value(self, key, value):
        return _approved(value, self.approved.get(key, frozenset()))

    def _alias(self, value):
        if value not in self.aliases:
            self.aliases[value] = _ALIAS + str(len(self.aliases) + 1)
        return self.aliases[value]

    def _identifier(self, key, value):
        if key in ("aria-labelledby", "aria-describedby"):
            return " ".join(self._identifier(key + "-single", item) for item in value.split())
        key = key.removesuffix("-single")
        return value if self._value(key, value) else self._alias(value)

    def _emit(self, tag, attrs, *, self_closed=False):
        attrs = dict(attrs)
        self.nodes += 1
        if self.nodes > _MAX_NODES:
            raise SnapshotError("Snapshot node limit exceeded")
        if self_closed and tag not in _VOID:
            # Browser-rendered HTML serializes ordinary HTML nodes with end tags.
            raise SnapshotError("Unexpected self-closed non-void node")
        inherited_skip = bool(self.stack and self.stack[-1][2])
        inherited_hidden = bool(self.stack and self.stack[-1][3])
        skip = inherited_skip or tag in _SKIP or (tag == "input" and (attrs.get("type") or "").lower() == "hidden")
        emit = tag in _TAGS and not skip
        # Unsupported wrappers are stripped, but their hidden state must not
        # make descendants appear writable in the structural fixture.
        dropped_hidden = inherited_hidden or (not emit and (
            "hidden" in attrs or attrs.get("aria-hidden") == "true"))
        if emit:
            safe = {"hidden": ""} if inherited_hidden else {}
            kind = (attrs.get("type") or "text").lower()
            if tag == "input":
                safe["type"] = kind if kind in _TYPES else "text"
            if tag == "button":
                safe["type"] = "button"
            for key, v in attrs.items():
                if key in _BOOLEANS:
                    safe[key] = ""
                elif key == "form" and tag in _CONTROL:
                    # Explicit ownership overrides nesting, including an empty reference.
                    safe[key] = self._identifier("id", v or "")
                elif not isinstance(v, str) or not v:
                    continue
                elif key in _IDS:
                    safe[key] = self._identifier(key, v)
                elif key in _LABELS and self._value(key, v):
                    safe[key] = v
                elif key in ("pattern", "min", "max", "step") and self._value(key, v):
                    safe[key] = v
                elif key in _LIMITS and re.fullmatch(r"[0-9]{1,5}", v) and self._value(key, v):
                    safe[key] = v
                elif key == "role" and v in _ROLES:
                    safe[key] = v
                elif key == "aria-hidden" and v in ("true", "false"):
                    safe[key] = v
                elif key == "value" and tag in ("input", "option") and (tag == "option" or kind in ("checkbox", "radio")) and self._value("option_value", v):
                    safe[key] = v
            if tag == "option" and attrs.get("value") == "":
                safe["value"] = ""
            if tag == "option" and "value" in safe and "selected" in attrs:
                safe["selected"] = ""
            if tag == "input" and kind in ("checkbox", "radio") and "value" in safe and "checked" in attrs:
                safe["checked"] = ""
            attr_string = "".join(' '+key+'="'+escape(v, quote=True)+'"' for key, v in sorted(safe.items()))
            self.out.append("<"+tag+attr_string+">")
        elif not inherited_skip and (identifier := attrs.get("id")) and self._value("id", identifier):
            # Keep reviewed IDs of removed elements as inert markers so global
            # ID ambiguity cannot disappear when an unsupported tag is stripped.
            self.out.append('<span id="' + escape(identifier, quote=True) + '"></span>')
        if tag not in _VOID:
            self.stack.append((tag, emit, skip, dropped_hidden))

    def handle_starttag(self, tag, attrs):
        self._emit(tag, attrs)

    def handle_startendtag(self, tag, attrs):
        if tag in _VOID:
            self._emit(tag, attrs, self_closed=True)
        elif not (self.stack and self.stack[-1][2]) and tag not in _SKIP:
            self._emit(tag, attrs, self_closed=True)

    def handle_endtag(self, tag):
        if tag in _VOID:
            return
        if not self.stack or self.stack[-1][0] != tag:
            raise SnapshotError("Unbalanced rendered HTML; export complete DOM instead")
        _, emitted, _, _ = self.stack.pop()
        if emitted:
            self.out.append("</"+tag+">")

    def handle_data(self, data):
        if not self.stack or self.stack[-1][2] or any(t == "textarea" for t, _, _, _ in self.stack):
            return
        tag, emit, _, _ = self.stack[-1]
        if emit and tag not in {"input", "select"}:
            value = data.strip()
            key = "option_text" if tag == "option" else "static_text"
            if self._value(key, value):
                self.out.append(escape(value, quote=True))


def sanitize_snapshot(html: str, reviewed_static: Mapping[str, Iterable[str]] | None = None) -> str:
    """Return inert structural HTML, never raw values.

    reviewed_static must be manually curated from verified, non-personal form
    vocabulary. Never derive it automatically from an account snapshot.
    """
    if not isinstance(html, str) or len(html) > _MAX_INPUT:
        raise SnapshotError("Snapshot input limit/type invalid")
    p = _Extractor(reviewed_static or {})
    try:
        p.feed(html)
        p.close()
    except SnapshotError:
        raise
    except Exception:
        raise SnapshotError("Cannot parse rendered HTML") from None
    if p.stack:
        raise SnapshotError("Incomplete rendered HTML")
    return "".join(p.out)


@dataclass(frozen=True)
class FieldRule:
    """A fixture-verified static identifier, not arbitrary CSS or JavaScript."""
    data_key: str
    attr: str
    identifier: str
    tag: str
    input_type: str | None = None
    required: bool = True
    option_values: tuple[str, ...] = ()
    multiple: bool = False


class _FormInspector(HTMLParser):
    def __init__(self, form_id):
        super().__init__(convert_charrefs=True)
        self.form_id = form_id
        self.stack = []
        self.active = False
        self.forms = 0
        self.ids = {}
        self.controls = []
        self.options = {}
        self.select_index = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            self.ids[a["id"]] = self.ids.get(a["id"], 0) + 1
        if tag == "form":
            if any(t == "form" for t, _ in self.stack):
                raise SnapshotError("Nested forms")
            self.active = a.get("id") == self.form_id
            self.forms += int(self.active)
        inactive = ("hidden" in a or a.get("aria-hidden") == "true" or
                    (tag in {"fieldset", "optgroup"} and "disabled" in a) or
                    bool(self.stack and self.stack[-1][1]))
        belongs = a["form"] == self.form_id if "form" in a else self.active
        if belongs and tag in _CONTROL and a.get("type") not in {"hidden", "submit", "reset", "button", "image", "password"}:
            i = len(self.controls)
            self.controls.append((tag, a, inactive))
            if tag == "select":
                if self.select_index is not None:
                    raise SnapshotError("Nested select")
                self.select_index = i
                self.options[i] = []
        elif tag == "option" and self.select_index is not None:
            available = not inactive and "disabled" not in a
            self.options[self.select_index].append(a.get("value") if available else None)
        if tag not in _VOID:
            self.stack.append((tag, inactive))

    def handle_endtag(self, tag):
        if tag in _VOID:
            return
        if not self.stack or self.stack[-1][0] != tag:
            raise SnapshotError("Unbalanced fixture")
        self.stack.pop()
        if tag == "form":
            self.active = False
        elif tag == "select":
            self.select_index = None


def validate_registry(sanitized_html: str, form_id: str, rules: Iterable[FieldRule]) -> str:
    """Fail closed on unknown required fields, ambiguous selectors and drift.

    Returns the structural SHA256 of this verified fixture (not live approval).
    Caller must manually confirm the real form's version and workflow.
    """
    if not isinstance(form_id, str) or not _IDENTIFIER.fullmatch(form_id) or form_id.startswith(_ALIAS):
        raise SnapshotError("Unreviewed form identifier")
    if len(sanitized_html) > _MAX_INPUT:
        raise SnapshotError("Snapshot input limit exceeded")
    inspector = _FormInspector(form_id)
    inspector.feed(sanitized_html)
    inspector.close()
    if inspector.stack or inspector.forms != 1 or inspector.ids.get(form_id) != 1:
        raise SnapshotError("Form missing or ambiguous")
    matched = set()
    seen_keys = set()
    for rule in rules:
        if (rule.attr not in ("id", "name") or rule.tag not in _CONTROL or
                not _IDENTIFIER.fullmatch(rule.identifier) or rule.identifier.startswith(_ALIAS) or
                not rule.data_key or rule.data_key in seen_keys):
            raise SnapshotError("Invalid or duplicate field rule")
        seen_keys.add(rule.data_key)
        if rule.attr == "id" and inspector.ids.get(rule.identifier) != 1:
            raise SnapshotError("Registry field missing or ambiguous")
        candidates = [(i, t, a, inactive) for i, (t, a, inactive) in enumerate(inspector.controls) if a.get(rule.attr) == rule.identifier]
        if len(candidates) != 1:
            raise SnapshotError("Registry field missing or ambiguous")
        i, tag, a, inactive = candidates[0]
        if (i in matched or tag != rule.tag or
                (tag == "input" and a.get("type", "text") != rule.input_type) or
                (tag != "input" and rule.input_type is not None) or
                ("multiple" in a) != rule.multiple or
                ("required" in a) != rule.required or "disabled" in a or "readonly" in a or inactive):
            raise SnapshotError("Registry field changed or not writable")
        choices = None
        if tag == "select":
            choices = inspector.options[i]
        elif tag == "input" and rule.input_type in {"checkbox", "radio"}:
            choices = [a.get("value")]
        if choices is not None:
            if (not choices or None in choices or not rule.option_values or
                    len(choices) != len(set(choices)) or tuple(choices) != rule.option_values):
                raise SnapshotError("Registry options changed or unreviewed")
        elif rule.option_values:
            raise SnapshotError("Unexpected registry options")
        matched.add(i)
    for i, (tag, a, inactive) in enumerate(inspector.controls):
        if "required" in a and "disabled" not in a and not inactive and i not in matched:
            raise SnapshotError("Unknown required field")
    return sha256(sanitized_html.encode("utf-8")).hexdigest()
