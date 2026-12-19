"""Eligibility and closed-posting checks, no model (spec §6 and §10, plan Task 5).

Order: closed, restriction in the row's location field, then the seven eligibility causes. `ignore` is only for those
first two: a page that says the posting is closed, and a location field that states the restriction ("US only").
Whatever the page TEXT says about the United States, citizenship, work authorization, visas or sponsorship, security
clearance or residency is a question for a person, never a verdict: it queues as "work authorization unclear" and
the user answers `send as is` or `ignore`. A regular expression cannot tell "visa sponsorship is not required" from "we
do not provide visa assistance", so there is no negation logic: a needless queue costs one answer, a wrong `ignore`
loses the posting for good. When several causes match, the first one in CAUSES wins and the rest are appended to the
detail as "also: ...".

The page text is read through `_normalize` first (NFKC, no zero-width characters, one space for any run of blanks, a
line wrapped inside a sentence joined), because `inner_text` keeps whatever spacing and wrapping the page has.
"""
from __future__ import annotations

import html
import re
import unicodedata
from bisect import bisect_left
from dataclasses import dataclass

from rank import _ARGENTINA, _RESTRICTED

CAUSES = (
    "possible unsupported country",
    "possible unsupported region",
    "timezone overlap required",
    "work authorization unclear",
    "payroll or entity country",
    "onsite or hybrid outside Argentina",
    "location not stated",
)

# A closed posting is a closed POSTING: the phrase has to attach to the job, the position, the role... "Visa
# sponsorship is no longer available" and "we are no longer accepting applications outside of the US" are not closings,
# and `ignore` is final.
_POSTING_NOUN = r"(?:job|position|role|posting|vacancy|opening|opportunity|listing|requisition)"
_CLOSED = re.compile(
    rf"\b{_POSTING_NOUN}\b[^.\n;]{{0,40}}\bno longer (?:open|available)\b(?!\s+(?:to|outside|from|in|within)\s)"
    r"|no longer accepting (?:new |any |further |more )?(?:applications|candidates)\b"
    r"(?!\s+(?:from|via|through|outside|who|that|which|without|unless|requiring|in|within|with|using|based|residing)\b)"
    r"|position (?:has been|is) filled|(?:job|posting|position) (?:is )?(?:closed|not found|expired)"
    r"|\b(?:posici[oó]n|vacante|oferta|puesto|empleo|anuncio|b[uú]squeda|publicaci[oó]n|oportunidad)\b[^.\n;]{0,40}"
    r"\bya no (?:est[aá]n?|esta) (?:disponible|abierta)", re.I)
_REGION = re.compile(r"\b(emea|apac|north america|americas|us|usa|united states)\b|remote \((us|usa|united states)\)", re.I)
_TZ = re.compile(r"(overlap|core hours|working hours).{0,60}\b(est|edt|pst|pdt|cst|cet|utc ?[+-]\d+|gmt ?[+-]\d+)\b", re.I)
_PAYROLL = re.compile(r"(must|need to) be (on|hired through) (our|a local) payroll|employer of record only|(only|can only) hire (through|via) (our|a) local entity|do(es)? not hire contractors", re.I)
_OPEN = re.compile(r"argentin|latam|latin america|south america|worldwide|anywhere|global|work from anywhere", re.I)
_REMOTE = re.compile(r"remote|remoto|teletrabajo|work from home", re.I)
_NOT_GEO = re.compile(r"remote|remoto|teletrabajo|work from home|[\W_]+", re.I)
# "contact us only through the form", "give us only your best work": the pronoun, not the country. Applies to the
# `us only` match whatever its case ("CONTACT US ONLY THROUGH THE FORM").
_PRONOUN_ONLY = re.compile(r"us[\s-]only\b", re.I)
_PRONOUN_VERB = re.compile(
    r"\b(?:contact|e-?mail|reach|call|message|ping|tell|ask|write|text|send|notify|inform|give|show|let|help|bring"
    r"|offer|join|hire|trust|thank)\s+$", re.I)

# What the page text can say about eligibility. Case matters in one place: a bare "US" is the country only in capitals,
# because "us" is the pronoun ("contact us"). Every gap stays inside one sentence.
_US = r"(?:(?-i:US)|U\.S(?:\.A?)?\.?|USA|United[\s-]+States(?:\s+of\s+America)?)"
_PLACE = (rf"(?:{_US}|(?-i:UK|EU)|United\s+Kingdom|European\s+Union|Canada|North\s+America"
          r"|EE\.?\s?UU\.?|Estados\s+Unidos|Reino\s+Unido|Canad[aá])")
_NATIONAL = rf"(?:{_PLACE}|American|Canadian|British|European)"
_PLACE_RE = re.compile(rf"(?<![\w.]){_PLACE}(?!\w)", re.I)


def _gap(n: int) -> str:
    """Up to n characters inside one sentence. The dots of "U.S." and "U.S.A." do not end it."""
    return rf"(?:U\.S\.(?:A\.)?|[^.!?\n;]){{0,{n}}}"


# A US-based COMPANY is a fact about the company ("LumiMeds is a U.S.-based telehealth startup", "we are based in the
# US and hire across Latin America"), not about the candidate. These nouns make it about the candidate.
_BASED_NOUN = (r"(?:candidates?|applicants?|employees?|talent|workers?|residents?|contractors?|individuals?|only|remote"
               r"|roles?|jobs?|positions?|opportunit(?:y|ies)|team\s+members?|engineers?|developers?|designers?"
               r"|professionals?|hires?)")

# (pattern, names_destination). A pattern with names_destination says a requirement without saying WHERE ("must
# reside in", "authorized to work in"), so the place it applies to can clear it (see _opens_to_candidate). The rest name a
# specific country, a visa, a clearance or a citizenship: no other word in the sentence can clear them.
_TRIGGERS: tuple[tuple[re.Pattern[str], bool], ...] = tuple(
    (re.compile(p, re.I), dest) for p, dest in (
        # citizenship, nationality, "US only" (a lowercase "us citizens" is the country too: the pronoun cannot be
        # followed by these nouns)
        (rf"\b{_NATIONAL}[\s-]?(?:citizens?|citizenship|nationals?|persons?|residents?)\b", False),
        (rf"\b(?:citizens?(?:ship)?|nationals?)\s+(?:of|in)\s+(?:the\s+)?{_PLACE}\b", False),
        (rf"\b(?:must|need(?:s)? to|required to|have to|has to|should)\s+(?:be|hold|have|possess|obtain)\s+{_gap(30)}\bcitizen(?:s|ship)?\b", False),
        (rf"\bcitizen(?:s|ship)?\b{_gap(40)}\b(?:required|needed|necessary|mandatory|only)\b", False),
        (rf"\brequire[sd]?\s+{_gap(25)}citizenship\b", False),
        (rf"\b(?:{_NATIONAL}|Europe)[\s-]only\b", False),
        (r"\bus[\s-](?:citizens?|nationals?|residents?|persons?|only)\b", False),
        (r"\b(?:must|need(?:s)? to|has to|have to|required to)\s+be\s+(?:an?\s+)?(?:American|Canadian|British|European)\b", False),
        (r"\b(?:American|Canadian|British)\s+(?:applicants?|candidates?|workers?|professionals?|engineers?|talent|only)\b", False),
        (r"\bnationals\b", False),  # plural only: "national origin" is equal opportunity boilerplate
        # "able to work in the US", "remote anywhere in the US", "US applicants only", "non-US candidates", "US
        # residency required", "USC". Each names its place, so no other word in the sentence clears it. A bare
        # "across the US" is not enough ("we serve customers across the United States"): it takes "remote" or
        # "anywhere" before it.
        (rf"\b(?:able|ability|capable|allowed|permitted|eligible)\s+(?:to\s+|of\s+)?(?:legally\s+|lawfully\s+)?(?:work|working|be\s+employed)\s+(?:in|within)\s+(?:the\s+)?{_PLACE}", False),
        (rf"\banywhere\s+(?:in|within)\s+(?:the\s+)?(?:(?:contiguous|continental|entire|whole)\s+)?{_PLACE}", False),
        (rf"\bremote(?:ly)?\s*[(\[:/,-]?\s*(?:within|across|throughout)\s+(?:the\s+)?(?:(?:contiguous|continental|entire|whole)\s+)?{_PLACE}", False),
        (rf"\b(?:contiguous|continental|lower\s+48)\s+(?:{_PLACE}|states)", False),
        (rf"\b{_PLACE}[\s-]?(?:candidates?|applicants?|employees?|workers?|talent)\s+only\b", False),
        (rf"\bnon[\s-]?{_PLACE}\s+(?:candidates?|applicants?|residents?|citizens?|persons?|workers?)", False),
        (rf"\b{_PLACE}\s+residen(?:cy|ce)\s+(?:is\s+)?(?:required|needed|mandatory)\b", False),
        (r"(?-i:\bUSC\b)", False),
        # visa, sponsorship, immigration. No trailing \b on "sponsorship": a page text can glue the next word on
        # ("Visa SponsorshipNot Available").
        (r"\bsponsorship", False),
        (r"\bsponsor(?:s|ed|ing)?\b(?!\s+(?:open|the|our|a|events?|conferences?|meetups?|hackathons?|charit\w+))", False),
        (r"(?-i:\bvisas?\b)|(?-i:\bVisa\b)\s*:", False),
        (r"\bvisas?\s+(?:sponsorship|support|assistance|holders?|status|requirements?|transfers?|restrictions?|applications?|required|needed|provided|available)", False),
        (r"\b(?:work|working|employment|business|student|tourist|h-?1b|l-?1|tn|e-?3|o-?1|j-?1|f-?1|b-?1)\s+visas?\b", False),
        (r"\bh-?1b\b|\bgreen[\s-]card\b|\bpermanent[\s-]residen(?:t|ts|cy)\b|(?-i:\bEAD\b|\bOPT\b)", False),
        (r"\bimmigration\s+(?:sponsorship|support|assistance|services|requirements?)\b|\bpassport\b", False),
        # security clearance, export control
        (r"\bclearance\b|\bts/sci\b|\bitar\b|\bexport[\s-]controls?\b|\bpublic[\s-]trust\b|\bpolygraph\b|\bssn\b|\bsocial\s+security\s+(?:number|card)\b|\bcitizenship\b|\bcitizens\s+(?:only|welcome|preferred|are|can|will|must|who)\b", False),
        # residency, hiring regions
        (rf"(?<!\bwe are )(?<!\bwe're )(?<!\bwe\u2019re )\b(?:based|located|residing|living|resident|residents)\s+(?:in|within|inside)\s+(?:the\s+)?{_PLACE}", False),
        (rf"\bresidents?\s+of\s+(?:the\s+)?{_PLACE}\b", False),
        (rf"\b{_PLACE}[\s-]?based\s+{_BASED_NOUN}\b", False),
        (rf"\b(?:must|need(?:s)? to|has to|have to|required to|should)\s+be\s+{_PLACE}[\s-]?based\b", False),
        (rf"\b(?:must|need(?:s)? to|has to|have to|required to|should)\s+(?:be|work|live|reside|remain|stay)\s+(?:physically\s+|primarily\s+)?(?:present\s+|located\s+)?(?:in|from|within)\s+(?:the\s+)?{_PLACE}", False),
        (rf"\b(?:have|hold|maintain)\s+(?:an?\s+)?(?:valid\s+|current\s+|permanent\s+|physical\s+)?{_PLACE}\s+(?:address|residency|residence|bank\s+account|phone\s+number)", False),
        (rf"\b(?:only\s+)?(?:hir\w+|consider\w*|accept\w*|open)\s+(?:\w+\s+){{0,3}}(?:in|from|to)\s*:?\s*(?:the\s+)?{_PLACE}", False),
        (rf"\b(?:restricted|limited|available)\s+(?:only\s+)?to\s+(?:\w+\s+){{0,3}}(?:(?:in|from)\s+)?(?:the\s+)?{_PLACE}", False),
        (rf"\bhires?\s+remotely\s+in\s*(?:the\s*)?{_PLACE}", False),
        (rf"\bremote\s*(?:[(\[:/,-]\s*|\s+(?:within|in|-)\s+)(?:the\s+)?{_PLACE}", False),
        (rf"\bresidency\s+in\s+(?:the\s+)?{_PLACE}|\boutside\s+(?:of\s+)?(?:the\s+)?{_PLACE}|\brelocat\w+\s+(?:\w+\s+){{0,2}}to\s+(?:the\s+)?{_PLACE}", False),
        (rf"\blocations?\s*:\s*(?:the\s+)?{_PLACE}|\b{_PLACE}\s+background\s+checks?", False),
        # requirements that name no destination of their own
        (r"\bauthori[sz](?:ed|ation)\s+to\s+work\b", True),
        (r"\b(?:eligible|eligibility|right|permission|legally\s+(?:able|allowed|permitted|entitled)|permitted)\s+to\s+work\b|\beligible\s+for\s+(?:federal\s+|government\s+)?employment\b", True),
        (r"\b(?:work(?:ing)?|employment)\s+(?:authori[sz]ation|permits?|permission|rights?|eligibility)\b|\bwork\s+legally\b", True),
        (r"\b(?:must|need(?:s)? to|has to|have to|required to|will need to|should)\s+(?:currently\s+|permanently\s+|legally\s+|primarily\s+|physically\s+)?(?:live(?!\s+and\s+breathe)|reside|be\s+(?:based(?!\s+on\b)|located|resident|residing|living))\b", True),
        (r"\bresidency\s+(?:requirements?|restrictions?)\b|\b(?:legal|tax)\s+residen(?:t|ts|cy)\b", True),
        # Spanish
        (r"\bciudadan(?:[ií]a|[oa]s?)\b|\bpatrocin\w+|\bpermiso\s+de\s+(?:trabajo|residencia)\b|\bresidencia\s+(?:legal|permanente|fiscal)\b|\bestatus\s+migratorio\b", False),
        (r"\bautorizaci[oó]n\s+(?:legal\s+)?(?:para|de)\s+trabaj\w+|\bderecho\s+a\s+trabajar\b", True),
        (r"\b(?:debes?|deb[eé]s|deber[aá]s?|requisito|excluyente|solo|s[oó]lo|[uú]nicamente|exclusivamente|necesit\w+|buscamos|se\s+requiere\w*|requerimos)\b[^.!?\n;]{0,40}\b(?:residir|vivir|residentes?|ubicad[oa]s?|radicad[oa]s?|domiciliad[oa]s?)\b", True),
        (r"\b(?:solo|s[oó]lo|[uú]nicamente|exclusivamente)\s+(?:para\s+)?(?:candidat\w+|postulantes|personas|profesionales)\s+(?:de|en)\b|\bresidencia\s+en\b", True),
    ))
# A Spanish mention of the country is a requirement unless the sentence is about the company ("empresa con sede en
# Estados Unidos", "clientes en EE.UU.").
_ES_PLACE = re.compile(r"\bestadounidens\w+|\bEE\.?\s?UU\.?|\bEstados\s+Unidos\b", re.I)
_COMPANY_SIDE = re.compile(
    r"\b(?:sede|base|oficinas?|matriz|fundad[oa]s?|empresa|compa[nñ][ií]a|startup|firma|plataforma|clientes?|mercado"
    r"|sucursal)\b[^.!?\n;]{0,30}$", re.I)
# A place the posting itself opens to the candidate ("must reside in Argentina", "authorized to work in your country of
# residence"). Worldwide, global and anywhere are not here: "must be authorized to work in the US to serve our global
# customers" is a restriction.
_OPEN_DEST = re.compile(
    r"argentin|buenos aires|\bcaba\b|latam|latin america|south america"
    r"|\b(?:your|their)\s+(?:own\s+|home\s+)?country\b|\bcountry\s+of\s+residence\b"
    r"|\bcountry\s+(?:in\s+which|where)\s+(?:you|they)\s+(?:live|reside|are\b)|\bwhere\s+(?:you|they)\s+(?:live|reside)\b",
    re.I)
# Where the object of a requirement ends: "must reside in Argentina to work with our US clients" is about Argentina.
_OBJECT_END = re.compile(
    r"[;()]|,\s*(?:but|and\s+(?:you|we|must|will|have|speak|work|overlap|be)|we|so|even|not|you|please|no|with|to|for|as)\b"
    r"|\b(?:but|so|even|because|while|although|though|unless|to|for|with|as|since|not|cannot|can't|except|excluding"
    r"|outside|without|never|only)\b", re.I)
_ABBREVIATION = re.compile(r"\b(?:[A-Za-z]{1,2}\.){2,}")  # U.S., U.S.A., EE.UU., e.g., i.e., a.m.
# The equal opportunity sentence lists "citizenship status" next to "national origin" and "veteran status": a statement
# that the employer does not discriminate, not a requirement. Only the bare word is cleared by it.
_EEO = re.compile(r"\b(?:national origin|sexual orientation|gender identity|gender expression|marital status|veteran"
                  r"|ancestry|disabilit\w+|religio\w+|race|color|age)\b", re.I)
_BOUNDARY = re.compile(r"[.!?\n;]")


@dataclass(frozen=True)
class Verdict:
    action: str  # "ok" | "ignore" | "queue"
    reason: str
    detail: str


def _location_cause(location: str, modality: str) -> str | None:
    """The one location based cause, or None when the location is open or empty."""
    if not location:
        return None
    if _NOT_GEO.sub("", location).lower() == "americas":  # also in _ARGENTINA, but Argentina is not named
        return "possible unsupported region"
    if _OPEN.search(location) or _ARGENTINA.search(location):
        return None
    if not _NOT_GEO.sub("", location):  # "Remote" alone: no region named, open
        return None
    if _REGION.search(location):
        return "possible unsupported region"
    if modality in ("hybrid", "onsite"):
        return "onsite or hybrid outside Argentina"
    return "possible unsupported country"


def _normalize(text: str) -> str:
    """The text as one regular expression can read it: entities decoded, NFKC (fullwidth letters, no-break spaces,
    ligatures), no zero-width characters or soft hyphens, any run of blanks one space, a word hyphenated at a line end
    rejoined and a line wrapped in the middle of a sentence (the next line starts in lowercase) joined."""
    text = unicodedata.normalize("NFKC", html.unescape(text))
    text = re.sub(r"[\u00ad\u200b-\u200d\u2060\ufeff]", "", text)
    text = re.sub(r"[^\S\n]+", " ", text)
    text = re.sub(r"(?<=[A-Za-z])-\n(?=[a-z])", "", text)
    return re.sub(r"(?<=[A-Za-z,.]) ?\n(?=[a-z])", " ", text)


def _masked(text: str) -> str:
    """The same text with the dots of abbreviations hidden, so "U.S." and "e.g." do not end a sentence.

    The last dot of "U.S." stays a sentence end only when a capitalised word follows ("... in the U.S. Applicants
    ..."); "e.g." and "i.e." never end one. Cutting a sentence short is the safe error here (fewer words to clear a
    match), so a doubtful dot is left as a boundary.
    """
    def hide(m: re.Match[str]) -> str:
        word = m.group(0)
        ends = word.lower() not in ("e.g.", "i.e.") and re.match(r"\s+[A-Z]", text[m.end():m.end() + 2]) is not None
        return word[:-1].replace(".", "_") + ("." if ends else "_")
    return _ABBREVIATION.sub(hide, text)


def _whole_line_question(masked: str, start: int, end: int) -> bool:
    """True when the match sits in a line that is one question and nothing else: a form label ("Are you authorized to
    work in the United States?*"). A question followed by a statement on the same line is not a label."""
    ls = masked.rfind("\n", 0, start) + 1
    le = masked.find("\n", end)
    line = masked[ls:len(masked) if le < 0 else le].rstrip(" *\t")
    return line.endswith("?") and not re.search(r"[.!?;]", line[:-1])


def _opens_to_candidate(text: str, start: int, end: int) -> bool:
    """True when the place a requirement applies to is one the posting opens to the candidate: the object of "must reside",
    "authorized to work" (the words after it up to the first break of the clause) names Argentina, LATAM, Latin America,
    South America or the candidate's own country, and no US, UK, EU or Canada. A place named after the break
    ("... in Argentina to work with our US clients") is about something else; one named before it ("Open to LATAM, but
    you must reside in the US") never reaches here."""
    phrase = text[start:end].lstrip(" :-")
    cut = _OBJECT_END.search(phrase)
    if cut:
        phrase = phrase[:cut.start()]
    return bool(_OPEN_DEST.search(phrase)) and not _PLACE_RE.search(phrase)


def _mentions_eligibility(text: str) -> bool:
    """True when the page text states a nationality, authorization, visa, clearance or residency requirement.

    Four things clear a match, nothing else. A line that is one question is a form label, and the form planner
    already holds those back (a required question with no saved answer queues as `unknown required field`, an
    optional one is left blank); a question followed by a statement on its line is not a label. The pronoun "us"
    after a contact verb ("contact us only through the form") is not the country. A requirement that names no
    destination of its own is cleared when its object is a place the posting opens to the candidate (see _opens_to_candidate).
    The bare word "citizenship" inside the equal opportunity list ("race, national origin, citizenship status")
    is not a requirement. Negation clears nothing.
    """
    text = _normalize(text)
    masked = _masked(text)
    bounds = [m.start() for m in _BOUNDARY.finditer(masked)]

    def sentence_end(m: re.Match[str]) -> int:
        j = bisect_left(bounds, m.end() - 1)
        return bounds[j] if j < len(bounds) else len(text)

    def is_label(m: re.Match[str]) -> bool:
        end = sentence_end(m)
        return end < len(text) and masked[end] == "?" and _whole_line_question(masked, m.start(), end)

    def in_equal_opportunity_list(m: re.Match[str]) -> bool:
        i = bisect_left(bounds, m.start())
        sentence = masked[bounds[i - 1] + 1 if i else 0:sentence_end(m)]
        return len({w.group(0).lower() for w in _EEO.finditer(sentence)}) >= 3

    for pattern, names_destination in _TRIGGERS:
        for m in pattern.finditer(text):
            if _PRONOUN_ONLY.match(m.group(0)) and _PRONOUN_VERB.search(text[max(0, m.start() - 20):m.start()]):
                continue
            if m.group(0).lower() == "citizenship" and in_equal_opportunity_list(m):
                continue
            if is_label(m) or (names_destination and _opens_to_candidate(text, m.end(), sentence_end(m))):
                continue
            return True
    for m in _ES_PLACE.finditer(text):
        if not _COMPANY_SIDE.search(text[max(0, m.start() - 45):m.start()]) and not is_label(m):
            return True
    return False


def check_posting(row: dict[str, str], page_text: str) -> Verdict:
    location = (row.get("location") or "").strip()
    modality = (row.get("modality") or "").strip().lower()
    if _CLOSED.search(page_text):
        return Verdict("ignore", "closed", "")
    if _RESTRICTED.search(location):
        return Verdict("ignore", "explicit restriction", "")

    found: set[str] = set()
    cause = _location_cause(location, modality)
    if cause:
        found.add(cause)
    if _TZ.search(page_text):
        found.add("timezone overlap required")
    if _mentions_eligibility(page_text):
        found.add("work authorization unclear")
    if _PAYROLL.search(page_text):
        found.add("payroll or entity country")
    if not location and not _REMOTE.search(page_text):
        found.add("location not stated")

    if not found:
        return Verdict("ok", "", "")
    ordered = [c for c in CAUSES if c in found]
    detail = ordered[0]
    if len(ordered) > 1:
        detail += "; also: " + ", ".join(ordered[1:])
    return Verdict("queue", "eligibility unclear", detail)
