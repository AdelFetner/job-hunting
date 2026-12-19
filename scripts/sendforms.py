"""Form fields, identity and the fill plan (spec §7, plan Task 4). Pure: no browser, no network, no model.

Identity comes only from profile.md and a missing datum fails at load, never invented. A field is filled only by an
identity rule or by a saved answers row. Anything else that is required goes to unknown_required.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field as dc_field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

TEXT_KINDS = ("text", "email", "tel", "url")
ANSWERABLE_KINDS = TEXT_KINDS + ("textarea",)
IDENTITY_RULES = [
    (r"^(first|given) name$", "first_name"), (r"^(last|family) name$|^surname$", "last_name"),
    (r"^(full )?name$", "full_name"), (r"^e ?mail( address)?$|^correo( electronico)?$", "email"),
    (r"^(phone|telephone|mobile)( number)?$|^telefono$", "phone"),
    (r"^(your )?linkedin( profile)?( url| link)?$", "linkedin"), (r"^(your )?github( profile)?( url| link)?$", "github"),
    (r"^(website|portfolio|personal (site|website)|your website)$", "website"),
    (r"^(country of residence|current country of residence|country you (live|reside) in|in which country do you reside)$", "country"),
]
_RULES = [(re.compile(pattern), key) for pattern, key in IDENTITY_RULES]
_RESUME = re.compile(r"\b(?:resume|cv)\b")
_COVER = re.compile(r"\bcover letter\b")
_CAPTCHA_RESPONSE = re.compile(r"^(?:g-recaptcha|h-captcha)-response")
_DECISION = re.compile(r"\s*answer\s*:\s*(.*\S)", re.I | re.S)


@dataclass(frozen=True)
class Field:
    kind: str  # text, email, tel, url, textarea, file, select, combobox, checkbox, radio, other
    label: str
    id: str
    name: str
    required: bool
    visible: bool
    options: tuple[str, ...] = ()
    accept: str = ""
    maxlength: int | None = None


@dataclass(frozen=True)
class Identity:
    first_name: str
    last_name: str
    full_name: str
    email: str
    phone: str
    linkedin: str
    github: str
    website: str
    country: str


@dataclass
class Plan:
    fills: list[tuple[Field, str]] = dc_field(default_factory=list)
    uploads: list[tuple[Field, Path]] = dc_field(default_factory=list)
    unknown_required: list[Field] = dc_field(default_factory=list)
    note_field: Field | None = None
    cover_letter_required: bool = False  # a required cover letter file exists: not uploaded, Task 8 decides


def normalize(text: str) -> str:
    """Lowercase, no diacritics, only [a-z0-9] words separated by single spaces (so `*` and punctuation vanish)."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", " ", ascii_text).strip()


def _captcha_response(name: str, ident: str) -> bool:
    return bool(_CAPTCHA_RESPONSE.match(name) or _CAPTCHA_RESPONSE.match(ident))


def _kind(raw: dict) -> str:
    tag, typ, role = (str(raw.get(k) or "").lower() for k in ("tag", "type", "role"))
    if role == "combobox":
        return "combobox"
    if tag == "select":
        return "select"
    if tag == "textarea":
        return "textarea"
    if tag != "input":
        return "other"
    if typ in ("file", "checkbox", "radio", "email", "tel", "url"):
        return typ
    return "text" if typ in ("", "text", "search", "number") else "other"


def parse_fields(raw: dict) -> list[Field]:
    """Fields from the JS dump (`raw["fields"]`). The reCAPTCHA token textarea is never a visible control."""
    fields = []
    for item in raw.get("fields") or []:
        name, ident = str(item.get("name") or ""), str(item.get("id") or "")
        captcha = _captcha_response(name, ident)
        fields.append(Field(
            kind=_kind(item), label=str(item.get("label") or ""), id=ident, name=name,
            required=bool(item.get("required")), visible=bool(item.get("visible")) and not captcha,
            options=tuple(str(o) for o in item.get("options") or ()), accept=str(item.get("accept") or ""),
            maxlength=int(item["maxlength"]) if item.get("maxlength") else None))
    return fields


def _line(text: str, label: str) -> str | None:
    m = re.search(rf"\*\*{re.escape(label)}:\*\*[ \t]*(.+)", text)
    return m.group(1) if m else None


def _link(token: str) -> str:
    return re.sub(r"^https?://(?:www\.)?", "", token.strip(), flags=re.I).rstrip("/")


def load_identity(profile: Path = ROOT / "profile.md") -> Identity:
    text = profile.read_text(encoding="utf-8")

    def need(value, label: str):
        if not value:
            raise ValueError(f"profile.md has no {label}")
        return value

    m = re.search(r"\*\*Name:\*\*[ \t]*([^,(*\n]+)", text)
    full_name = need(m and " ".join(m.group(1).split()), "name")
    parts = full_name.split(" ")
    last_name = need(" ".join(parts[1:]), "last_name")

    contact = _line(text, "Contact (CV)") or ""
    email = need(re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", contact), "email").group(0)
    phone = need(re.search(r"\+\d[\d ().-]{6,}\d", contact), "phone").group(0)

    links = [_link(t) for t in re.findall(r"(?:https?://)?(?:[\w-]+\.)+[a-z]{2,}(?:/[^\s·,;|]*)?",
                                          _line(text, "Links") or "", re.I)]
    linkedin = need(next((l for l in links if re.match(r"linkedin\.com/in/[\w%-]+", l, re.I)), None), "linkedin")
    github = need(next((l for l in links if re.match(r"github\.com/[\w.-]+", l, re.I)), None), "github")
    website = need(next((l for l in links if l not in (linkedin, github)), None), "website")

    head = re.sub(r"[^\w\s,.'’-]+", "", (_line(text, "Location") or "").split("(")[0]).strip()
    country = need(head.rsplit(",", 1)[1].strip() if "," in head else "", "country")

    return Identity(
        first_name=parts[0], last_name=last_name, full_name=full_name, email=email, phone=phone,
        linkedin="https://www.linkedin.com/in/" + linkedin.split("/in/", 1)[1], github="https://" + github,
        website="https://" + website, country=country)


def cv_path(lang: str) -> Path:
    if lang not in ("en", "es"):
        raise ValueError(f"no CV for language {lang!r}")
    return ROOT / "cv" / f"cv-{lang.lower()}.pdf"


def _saved_answer(label: str, answers: list[dict]) -> str | None:
    """An answers row applies when its normalized pattern is the whole label or a whole-word prefix of it."""
    best: tuple[int, str] | None = None
    for row in answers:
        pattern, text = normalize(str(row.get("pattern") or "")), str(row.get("answer") or "").strip()
        if not pattern or not text:
            continue
        if label == pattern:
            return text
        if label.startswith(pattern + " ") and (best is None or len(pattern) > best[0]):
            best = (len(pattern), text)
    return best[1] if best else None


def plan_form(fields: list[Field], identity: Identity, answers: list[dict], lang: str, decision: str = "") -> Plan:
    plan = Plan()
    has_resume = False
    for f in fields:
        if _captcha_response(f.name, f.id):
            continue  # the reCAPTCHA or hCaptcha token textarea is never a question
        if not (f.label or f.name or f.id):
            continue  # react-select internals and other anonymous inputs are not questions
        label = normalize(f.label)
        if f.kind == "file":
            if any(_COVER.search(normalize(x)) for x in (f.id, f.name, f.label)):
                plan.cover_letter_required = plan.cover_letter_required or f.required
                continue
            if not has_resume and (_RESUME.search(normalize(f.id)) or _RESUME.search(label)):
                plan.uploads.append((f, cv_path(lang)))
                has_resume = True
                continue
        if not f.visible and (not f.required or not label):
            continue  # an invisible optional or unlabeled field is left alone, an invisible labelled required one needs an answer
        if f.kind in TEXT_KINDS:
            key = next((k for rx, k in _RULES if rx.search(label)), None)
            if key:
                plan.fills.append((f, getattr(identity, key)))
                continue
        if f.kind in ANSWERABLE_KINDS:
            text = _saved_answer(label, answers)
            if text:
                plan.fills.append((f, text))
                continue
        if f.required:
            plan.unknown_required.append(f)
    m = _DECISION.match(decision)
    if m and len(plan.unknown_required) == 1 and plan.unknown_required[0].kind in ANSWERABLE_KINDS:
        plan.fills.append((plan.unknown_required.pop(), m.group(1)))
    return plan
