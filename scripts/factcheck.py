#!/usr/bin/env python3
"""Deterministic gate for draft text (cover.md, linkedin.md, cv.tex, answers*.md). Stdlib only.

    factcheck.py <file-or-dir>... [--profile profile.md] [--cv cv/cv-en.tex] [--allow X,Y] [--json]

A directory (drafts/<id>) checks cover.md, linkedin.md, cv.tex and answers*.md when they exist; cv-notes.md and
report.md are never gated. Exit 0 = no BLOCK (WARNs allowed), 1 = at least one BLOCK, 2 = usage or missing input.

What is checked is the text you would send: the first STATUS line is ignored and everything from a
`NEEDS REVIEW` / `GAPS FOR REVIEW` (or `NEEDS CANDIDATE` / `GAPS FOR CANDIDATE`) heading to the end of the file is
notes for the candidate and is not checked.
Source of truth for facts: profile.md plus cv/cv-en.tex (optional approved CV wording).

BLOCK  a number, percent, Nx multiplier, year or 100k-style figure that appears in neither source; "N years"
       claims in cover/linkedin/answers; em or en dashes (LaTeX --- everywhere, -- unless it sits in a range
       or date); a phone number in cover/linkedin; banned filler phrases; a LinkedIn connection note over 200 chars
       (300 when criteria.md says linkedin_premium: yes); any custom forbidden CV patterns configured below.
WARN   a technology or capitalized name that appears in neither source (tagged "in the JD" when
       data/jd/<id>.txt has it: confirm it is the company's name and not a claim about the candidate); a previous
       employer named in a message (if configured in PREVIOUS_EMPLOYERS); cover.md outside 250-350 words; a
       connection note over 3 sentences; a rhetorical question or a "not just X, but Y" turn; a missing STATUS
       line; a cv.tex bullet that is not verbatim in cv-en.tex (new wording needs explicit approval).
--allow lists numbers or names the user (not the drafter) has confirmed, e.g. a figure quoted from the posting.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PROFILE = Path(os.environ.get("JOBS_PROFILE") or (ROOT / "profile.md"))
DEFAULT_CV = Path(os.environ.get("JOBS_CV") or (ROOT / "cv" / "cv-en.tex"))
CRITERIA = ROOT / "criteria.md"
JD_DIR = ROOT / "data" / "jd"
STATUS_LINE = "STATUS: DRAFT, NOT APPROVED"

GAPS_RE = re.compile(r"^\s*(?:#+\s*)?(?:\*\*)?(?:NEEDS|GAPS FOR)\s+(?:REVIEW|CANDIDATE|USER)\b", re.I | re.M)
URL_RE = re.compile(r"https?://\S+|www\.\S+|\b[\w.+-]+@[\w-]+\.[\w.-]+\b|\b[\w-]+\.(?:com|dev|io|ai|app|co|net|org|ar)(?:/\S*)?\b", re.I)
PHONE_RE = re.compile(r"(?<![\w.])(?:\+\s?\d{1,3}[\s.-]?)?(?:\(?\d{2,4}\)?[\s.-]?){2,4}\d{3,4}(?![\w])")
ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")

MULT_RE = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?)\s?[x\u00d7](?![A-Za-z0-9])", re.I)
PERCENT_RE = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?)\s?%")
SUFFIX_RE = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?)\s?([kKmMbB])(?![A-Za-z0-9])")
ORDINAL_RE = re.compile(r"(?<![\w.])(\d+)(?:st|nd|rd|th|er|do|ro|to|vo|mo)(?![A-Za-z])", re.I)
NUMBER_RE = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?)(?![\w])")
YEARS_CLAIM_RE = re.compile(r"(?<![\w.])\d+\s?\+?\s?(?:years?|yrs?|a\u00f1os?|anos)\b", re.I)
QUALITATIVE_RE = re.compile(r"\b(hundreds|dozens|thousands|millions|cientos|decenas|miles|millones)\b", re.I)
YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")

DASH_CHARS = "\u2014\u2013\u2012\u2015"
FILLER = [
    "just checking in", "following up", "follow up on", "touching base", "circling back", "hope this finds you well",
    "i am writing to express", "i'm writing to express", "to whom it may concern", "passionate about",
    "team player", "results-driven", "hit the ground running", "espero que te encuentres bien",
    "te escribo para expresar",
]
NOT_JUST_RE = re.compile(r"\bnot (?:just|only|merely|simply)\b[^.\n]{0,80}\bbut\b|\bno (?:es )?(?:solo|solamente)\b[^.\n]{0,80}\bsino\b", re.I)
# Optional list of employer/client names you prefer NOT to mention in outreach messages.
PREVIOUS_EMPLOYERS: list[str] = []
# Optional list of (regex, reason) rules that must never appear in cv.tex.
FORBIDDEN_CV_RULES: list[tuple[str, str]] = []
TECH = [
    "react", "next.js", "nextjs", "node.js", "nodejs", "typescript", "javascript", "python", "java", "golang", "rust",
    "kubernetes", "k8s", "docker", "terraform", "aws", "gcp", "azure", "postgres", "postgresql", "mysql", "mongodb",
    "redis", "graphql", "grpc", "kafka", "rabbitmq", "django", "flask", "fastapi", "rails", "ruby", "php", "laravel",
    "kotlin", "flutter", "vue", "angular", "svelte", "tailwind", "redux", "nestjs", "elasticsearch", "snowflake",
    "spark", "airflow", "langchain", "langgraph", "llm", "openai", "anthropic", "claude", "rag", "mcp", "stripe",
    "firebase", "supabase", "vercel", "netlify", "cloudflare", "datadog", "sentry", "jest", "cypress", "playwright",
    "webpack", "vite", "jenkins", "linux", "sql", "dynamodb", "lambda", "ec2", "s3", "ecs", "ecr", "rds", "cognito",
    "pinecone", "chromadb", "pydantic", ".net", "turborepo", "apollo", "n8n", "zapier", "prisma", "trpc",
]
COMMON_CAPS = {
    "i", "i'm", "i've", "i'd", "i'll", "my", "the", "a", "an", "in", "at", "on", "for", "with", "and", "but", "if", "hi",
    "hello", "hola", "dear", "thanks", "thank", "best", "regards", "saludos", "gracias", "buenas", "estimado", "estimada",
    "soy", "me", "mi", "spanish", "english", "argentina", "argentine", "latam", "remote", "hybrid", "monday", "tuesday",
    "wednesday", "thursday", "friday", "saturday", "sunday", "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december", "enero", "febrero", "marzo", "abril", "mayo",
    "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre", "present", "presente",
    "sincerely", "cheers", "este", "esta", "hay", "no", "un", "una", "el", "la", "los", "las", "en",
    "that", "this", "it", "we", "you", "your", "our", "as", "so", "to", "of", "or", "by", "from", "is", "are", "was",
}


@dataclass
class Finding:
    level: str  # BLOCK | WARN
    rule: str
    where: str
    evidence: str


# ---------------------------------------------------------------------------------------------
# Text preparation
# ---------------------------------------------------------------------------------------------

def fold(text: str) -> str:
    """Lowercase and strip accents, for comparing names across Spanish and English text."""
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn")


def split_gaps(text: str) -> tuple[str, str]:
    m = GAPS_RE.search(text)
    return (text[:m.start()], text[m.start():]) if m else (text, "")


def tex_visible(raw: str) -> str:
    """Text of the .tex body as it would print, with accents decoded and macros removed. Comments are stripped first."""
    body = re.sub(r"(?<!\\)%.*", "", raw)
    if "\\begin{document}" in body:
        body = body.split("\\begin{document}", 1)[1]
    body = body.replace("\\end{document}", "")
    body = re.sub(r"\\(?:vspace|hspace)\*?\{[^}]*\}", " ", body)
    body = re.sub(r"\\\\\[[^\]]*\]", "\n", body)
    body = re.sub(r"\\['`^\"~=.]\{?([A-Za-z])\}?", r"\1", body)
    body = body.replace("\\textbullet\\ ", " \u2022 ").replace("\\textbullet", " \u2022 ")
    body = body.replace("\\&", "&").replace("\\%", "%").replace("\\$", "$").replace("\\#", "#")
    body = re.sub(r"\\[A-Za-z]+\*?", " ", body)
    body = re.sub(r"[{}]", " ", body)
    return re.sub(r"[ \t]+", " ", body)


def md_visible(text: str) -> str:
    text = re.sub(r"```[a-z]*", "", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return re.sub(r"[*_`]{1,3}", "", text)


def strip_noise(text: str) -> str:
    """Remove URLs, emails, ISO dates and phone numbers so their digits are not read as claims."""
    text = URL_RE.sub(" ", text)
    text = ISO_DATE_RE.sub(" ", text)
    return text


def line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


# ---------------------------------------------------------------------------------------------
# Number claims
# ---------------------------------------------------------------------------------------------

def norm_num(token: str) -> str:
    token = token.replace(",", ".")
    if "." in token:
        token = token.rstrip("0").rstrip(".")
    return token.lstrip("0") or "0"


def extract_claims(text: str) -> list[tuple[str, str, int]]:
    """(kind, value, index) for every numeric claim: mult, pct, suffix, year, num, qual."""
    claims: list[tuple[str, str, int]] = []
    taken: list[tuple[int, int]] = []

    def free(span: tuple[int, int]) -> bool:
        return all(span[1] <= a or span[0] >= b for a, b in taken)

    for kind, rx in (("mult", MULT_RE), ("pct", PERCENT_RE), ("suffix", SUFFIX_RE), ("ord", ORDINAL_RE)):
        for m in rx.finditer(text):
            if free(m.span()):
                taken.append(m.span())
                value = norm_num(m.group(1)) + (m.group(2).lower() if kind == "suffix" else "")
                claims.append(("num" if kind == "ord" else kind, value, m.start()))
    for m in NUMBER_RE.finditer(text):
        if not free(m.span()):
            continue
        value = norm_num(m.group(1))
        claims.append(("year" if YEAR_RE.match(value) else "num", value, m.start()))
    for m in QUALITATIVE_RE.finditer(text):
        claims.append(("qual", fold(m.group(1)), m.start()))
    return sorted(claims, key=lambda c: c[2])


class Corpus:
    """What is known about the candidate: numbers, multipliers, years and the folded text, from profile.md and cv-en.tex."""

    def __init__(self, texts: list[str]):
        joined = "\n".join(texts)
        self.folded = fold(joined)
        clean = strip_noise(joined)
        clean = PHONE_RE.sub(" ", clean)
        self.sets: dict[str, set[str]] = {"mult": set(), "pct": set(), "suffix": set(), "year": set(), "num": set(), "qual": set()}
        for kind, value, _ in extract_claims(clean):
            self.sets[kind].add(value)
        # "20 veces" / "20 times" are multipliers too
        for m in re.finditer(r"(?<![\w.])(\d+)\s+(?:veces|times)\b", clean, re.I):
            self.sets["mult"].add(norm_num(m.group(1)))
        # qualitative words: Spanish and English forms are interchangeable
        pairs = {"cientos": "hundreds", "decenas": "dozens", "miles": "thousands", "millones": "millions"}
        for es, en in pairs.items():
            if es in self.sets["qual"] or en in self.sets["qual"]:
                self.sets["qual"] |= {es, en}

    def has_name(self, name: str) -> bool:
        return re.search(r"(?<![a-z0-9])" + re.escape(fold(name)) + r"(?![a-z0-9])", self.folded) is not None


# ---------------------------------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------------------------------

def kind_of(path: Path) -> str:
    name = path.name.lower()
    if name.endswith(".tex"):
        return "cv"
    if name.startswith("cover"):
        return "cover"
    if name.startswith("linkedin"):
        return "linkedin"
    if name.startswith("answers"):
        return "answers"
    return "text"


def premium() -> bool:
    try:
        text = CRITERIA.read_text(encoding="utf-8")
    except OSError:
        return False
    m = re.search(r"^\s*-?\s*`?linkedin_premium`?\s*[:=]\s*`?(\w+)", text, re.I | re.M)
    return bool(m and m.group(1).lower() == "yes")


def sentences(text: str) -> int:
    return len([s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if re.search(r"\w", s)])


def section_text(text: str, heading_rx: str) -> str | None:
    """Body of the first markdown section whose heading matches, up to the next heading."""
    m = re.search(rf"^#+\s*[^\n]*(?:{heading_rx})[^\n]*\n(.*?)(?=^#+\s|\Z)", text, re.I | re.M | re.S)
    return m.group(1).strip() if m else None


def check_text(path: Path, raw: str, corpus: Corpus, cv_text: str, allow: set[str], jd_text: str) -> list[Finding]:
    kind = kind_of(path)
    out: list[Finding] = []
    lines = raw.splitlines()
    first = lines[0].strip() if lines else ""
    want = ("% " if kind == "cv" else "") + STATUS_LINE
    if first != want:
        out.append(Finding("WARN", "status-line", "line 1", f"first line should be `{want}`"))
    body_raw = "\n".join(lines[1:]) if first.lstrip("% ").strip() == STATUS_LINE else raw
    sendable, _notes = split_gaps(body_raw)
    visible = tex_visible(sendable) if kind == "cv" else md_visible(sendable)
    comment_free = re.sub(r"(?<!\\)%.*", "", sendable) if kind == "cv" else sendable

    # ---- dashes
    for m in re.finditer(f"[{DASH_CHARS}]", comment_free):
        out.append(Finding("BLOCK", "dash", f"line {line_of(comment_free, m.start())}",
                           f"U+{ord(m.group()):04X} {comment_free[max(0, m.start() - 25):m.end() + 25]!r}: use a comma, a period or 'to'"))
        break
    if kind == "cv":
        if re.search(r"---", comment_free):
            out.append(Finding("BLOCK", "dash", "tex", "LaTeX --- is an em dash"))
        for m in re.finditer(r"(?<!-)--(?!-)", comment_free):
            before = comment_free[:m.start()].rstrip()
            if not before[-1:].isdigit():
                out.append(Finding("BLOCK", "dash", f"line {line_of(comment_free, m.start())}",
                                   f"-- outside a number or date range: {comment_free[max(0, m.start() - 25):m.end() + 25]!r}"))
                break
    else:
        m = re.search(r"\s--\s|---", comment_free)
        if m:
            out.append(Finding("BLOCK", "dash", f"line {line_of(comment_free, m.start())}", "typed dash (--): use a comma, a period or 'to'"))

    # ---- custom forbidden CV rules
    if kind == "cv":
        for rx, why in FORBIDDEN_CV_RULES:
            if re.search(rx, visible, re.I):
                out.append(Finding("BLOCK", "cv-forbidden", "tex", why))

    # ---- phone
    if kind in ("cover", "linkedin"):
        scrubbed = ISO_DATE_RE.sub(" ", URL_RE.sub(" ", visible))
        for m in PHONE_RE.finditer(scrubbed):
            digits = re.sub(r"\D", "", m.group())
            if len(digits) >= 9 and not YEAR_RE.match(digits):
                out.append(Finding("BLOCK", "phone", f"line {line_of(scrubbed, m.start())}", f"phone-like number {m.group().strip()!r}"))
                break
    elif kind == "answers":
        for m in PHONE_RE.finditer(ISO_DATE_RE.sub(" ", URL_RE.sub(" ", visible))):
            if len(re.sub(r"\D", "", m.group())) >= 9:
                out.append(Finding("WARN", "phone", "answers", f"phone-like number {m.group().strip()!r}: only if the form asks for it"))
                break

    # ---- filler and voice
    low = visible.lower()
    for phrase in FILLER:
        if phrase in low:
            out.append(Finding("BLOCK", "filler", f"line {line_of(low, low.index(phrase))}", f"banned phrase '{phrase}'"))
    if kind in ("cover", "linkedin", "answers"):
        m = NOT_JUST_RE.search(visible)
        if m:
            out.append(Finding("WARN", "voice", f"line {line_of(visible, m.start())}", f"balanced-antithesis turn: {m.group()[:70]!r}"))
        if "?" in visible:
            out.append(Finding("WARN", "voice", f"line {line_of(visible, visible.index('?'))}", "question mark: no rhetorical-question transitions"))
        found = sorted({e for e in PREVIOUS_EMPLOYERS if re.search(rf"\b{re.escape(e)}\b", visible)})
        if found and kind != "answers":
            out.append(Finding("WARN", "employer-named", "text", f"names {', '.join(found)}: prefer 'at a previous company' unless needed"))

    # ---- sizes
    if kind == "cover":
        body = "\n".join(l for l in visible.splitlines() if not l.lstrip().startswith("#"))
        words = len(re.findall(r"\b[\w'\u2019+#.-]+\b", body))
        if not 250 <= words <= 350:
            out.append(Finding("WARN", "cover-length", "text", f"{words} words (target 250-350)"))
    if kind == "linkedin":
        note = section_text(sendable, r"connection")
        if note:
            limit = 300 if premium() else 200
            clean_note = re.sub(r"\s+", " ", md_visible(note)).strip()
            if len(clean_note) > limit:
                out.append(Finding("BLOCK", "connection-note-length", "Connection note", f"{len(clean_note)} chars, limit {limit}"))
            if sentences(clean_note) > 3:
                out.append(Finding("WARN", "connection-note-sentences", "Connection note", f"{sentences(clean_note)} sentences, max 3"))

    # ---- numbers
    scan = strip_noise(visible)
    scan = PHONE_RE.sub(lambda m: " " if len(re.sub(r"\D", "", m.group())) >= 9 else m.group(), scan)
    if kind != "cv":
        for m in YEARS_CLAIM_RE.finditer(scan):
            if m.group().strip() not in allow:
                out.append(Finding("BLOCK", "years-of-experience", f"line {line_of(scan, m.start())}",
                                   f"'{m.group().strip()}': profile has no years-of-experience number, never claim one"))
    seen_claims: set[tuple[str, str]] = set()
    for ckind, value, idx in extract_claims(scan):
        key = (ckind, value)
        if key in seen_claims:
            continue
        seen_claims.add(key)
        if value in allow or value.rstrip("xk%") in allow:
            continue
        if value in corpus.sets[ckind]:
            continue
        label = {"mult": f"{value}x", "pct": f"{value}%", "suffix": value, "year": value, "num": value, "qual": value}[ckind]
        out.append(Finding("BLOCK", "number", f"line {line_of(scan, idx)}",
                           f"{ckind} '{label}' is in neither profile.md nor cv-en.tex: confirm with the user, never invent"))

    # ---- names
    out.extend(check_names(visible, kind, corpus, allow, jd_text))

    # ---- cv bullets
    if kind == "cv":
        approved = {re.sub(r"\W+", " ", fold(tex_visible(l))).strip() for l in cv_text.splitlines() if "\\item" in l}
        for line in sendable.splitlines():
            if "\\item" in line:
                norm = re.sub(r"\W+", " ", fold(tex_visible(line))).strip()
                if norm and norm not in approved:
                    out.append(Finding("WARN", "new-bullet", f"line {line_of(sendable, sendable.index(line))}",
                                       f"not verbatim in cv-en.tex (new wording needs explicit approval): {norm[:70]}"))
    return out


def check_names(visible: str, kind: str, corpus: Corpus, allow: set[str], jd_text: str) -> list[Finding]:
    unknown: dict[str, int] = {}
    low_visible = fold(visible)
    for tech in TECH:
        if re.search(r"(?<![a-z0-9.])" + re.escape(tech) + r"(?![a-z0-9])", low_visible) and not corpus.has_name(tech):
            unknown.setdefault(tech, 0)
    text = visible
    for m in re.finditer(r"(?<![\w])([A-Z][A-Za-z0-9]*(?:[.+#-][A-Za-z0-9]+)*)", text):
        word = m.group(1)
        before = text[:m.start()].rstrip()
        sentence_start = not before or before[-1] in ".!?:\n\u2022#*-" or text[max(0, m.start() - 2):m.start()].strip() == ""
        if sentence_start or fold(word) in COMMON_CAPS or len(word) < 2 or word.isupper() and len(word) <= 3 and corpus.has_name(word):
            continue
        if corpus.has_name(word) or word in allow:
            continue
        unknown.setdefault(word, 0)
    jd_folded = fold(jd_text)
    findings = []
    names = [n for n in unknown if n not in allow]
    if names:
        shown = []
        for n in names[:10]:
            tag = " (in the JD)" if jd_folded and re.search(r"(?<![a-z0-9])" + re.escape(fold(n)) + r"(?![a-z0-9])", jd_folded) else ""
            shown.append(n + tag)
        more = f" and {len(names) - 10} more" if len(names) > 10 else ""
        findings.append(Finding("WARN", "name-not-in-profile", "text",
                                ", ".join(shown) + more + ": not in profile.md or cv-en.tex, confirm each is the company's or a real claim"))
    return findings


# ---------------------------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------------------------

def expand(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            found = [p / "cover.md", p / "linkedin.md", p / "cv.tex"] + sorted(p.glob("answers*.md"))
            files.extend(f for f in found if f.is_file())
        else:
            files.append(p)
    return files


def run(args) -> int:
    files = expand(args.paths)
    if not files:
        print("factcheck: nothing to check (no cover.md, linkedin.md, cv.tex or answers*.md found)", file=sys.stderr)
        return 2
    try:
        profile = Path(args.profile).read_text(encoding="utf-8")
        cv_path = Path(args.cv)
        if cv_path.is_file():
            cv_text = cv_path.read_text(encoding="utf-8")
        elif args.cv == str(DEFAULT_CV):
            cv_text = ""
        else:
            cv_text = cv_path.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"factcheck: cannot read the source of truth: {exc}", file=sys.stderr)
        return 2
    corpus = Corpus([profile, tex_visible(cv_text)])
    allow = {a.strip() for a in (args.allow or "").split(",") if a.strip()}
    report = []
    blocked = False
    for path in files:
        try:
            raw = path.read_text(encoding="utf-8-sig")
        except OSError as exc:
            print(f"factcheck: cannot read {path}: {exc}", file=sys.stderr)
            return 2
        jd_path = JD_DIR / f"{path.resolve().parent.name}.txt"
        jd_text = jd_path.read_text(encoding="utf-8", errors="replace") if jd_path.is_file() else ""
        findings = check_text(path, raw, corpus, cv_text, allow, jd_text)
        blocks = sum(1 for f in findings if f.level == "BLOCK")
        blocked = blocked or blocks > 0
        report.append({"file": str(path), "kind": kind_of(path), "block": blocks,
                       "warn": sum(1 for f in findings if f.level == "WARN"), "findings": [f.__dict__ for f in findings]})
    if args.json:
        print(json.dumps({"ok": not blocked, "files": report}, ensure_ascii=False, indent=2))
    else:
        for item in report:
            print(f"== {item['file']} ({item['kind']}): {item['block']} BLOCK, {item['warn']} WARN")
            if not item["findings"]:
                print("   OK  nothing to report")
            for f in item["findings"]:
                print(f"   {f['level']:<5} {f['rule']:<24} {f['where']:<16} {f['evidence']}")
        print("RESULT: " + ("BLOCKED, do not mark drafted" if blocked else "pass (WARNs still need a human look)"))
    return 1 if blocked else 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--profile", default=str(DEFAULT_PROFILE))
    ap.add_argument("--cv", default=str(DEFAULT_CV))
    ap.add_argument("--allow", help="comma list of numbers or names the user confirmed")
    ap.add_argument("--json", action="store_true")
    return run(ap.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
