"""Self-check for a drafted message file before the agent hands it back.

Usage (from the repo root):
    python agents/templates/selfcheck.py <file> --kind cover|linkedin|followup
        [--lang en|es] [--premium] [--second] [--profile profile.md]

Checks the exact text that would be pasted (everything above the `NEEDS REVIEW` heading,
minus the STATUS line): dashes, phone, employer names, banned phrases, unbacked numbers
and tools, placeholders, length budgets. Prints `OK|WARN|FAIL <check>: <detail>` lines and
a last line `SELFCHECK: PASS` or `SELFCHECK: FAIL (<n>)`. Exit 0 on pass, 1 on fail, 2 on usage.
This is the author's own check; scripts/factcheck.py is the gate and still has to pass.
Stdlib only.
"""
import argparse
import re
import sys
from pathlib import Path

STATUS = "STATUS: DRAFT, NOT APPROVED"
ROOT = Path(__file__).resolve().parents[2]
NOTES_RE = re.compile(r"^\s*(#+\s*)?(?:NEEDS|GAPS FOR)\s+(?:REVIEW|CANDIDATE|USER)\b.*$", re.I | re.M)

# Optional regex of employer/client names you prefer never to mention in messages.
EMPLOYERS = r"(?!x)x"
BANNED = (r"would love to|i'?d love to|would be thrilled|excited|thrilled|passionate|i am writing to|"
          r"i'm writing to|hope this (?:message|email|note) finds you|perfect fit|dream (?:job|role|company)|"
          r"leverag|spearhead|synerg|cutting-edge|results-driven|hit the ground running|team player|"
          r"just checking in|following up|follow up|touching base|circling back|bumping this|any updates|"
          r"per my last|i look forward to|looking forward to hearing|thank you for your (?:time|consideration)|"
          r"i admire|big fan|me encantar[i\u00ed]a|estoy emocionad|apasionad|quer[i\u00ed]a hacer seguimiento|"
          r"espero que (?:estés|estes) bien|saludos cordiales")
# Optional regex of phrasing/facts you want to forbid across drafts.
BAD_FACTS = r"(?!x)x"
TECH = ("tailwind", "framer motion", "gsap", "cursor", "copilot", "v0", "mysql", "redis", "docker", "kubernetes",
        "terraform", "vercel", "react native", "vue", "angular", "svelte", "django", "flask", "ruby",
        "php", "laravel", "golang", "rust", "c++", "kotlin", "flutter", "firebase", "supabase",
        "prisma", "lambda", "elasticsearch", "kafka", "rabbitmq", "jenkins", "datadog", "sentry", "figma",
        "storybook", "webpack", "vite", "jest", "cypress", "playwright", "wordpress", "contentful",
        "strapi", "headless cms", "sass", "bootstrap", "material ui", "chakra", "three.js", "d3")
# Optional list of skills you want flagged as unconfirmed until you add scope to profile.md.
UNCONFIRMED: tuple[str, ...] = ()
ANTITHESIS = (r"not (?:just|only|merely) [^.]{1,60}\bbut\b|isn't (?:about|just) [^.]{1,60}(?:it's|but)|"
              r"no se trata de [^.]{1,60}sino")
VOSEO = r"\b(tienes|puedes|quieres|sabes|eres|haces|piensas|contigo|tu equipo|t\u00fa)\b"
EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")


def split_sections(body):
    """Return {lowercase heading: text} for `## ` headings in the body."""
    parts, name, buf = {}, None, []
    for line in body.splitlines():
        m = re.match(r"^##\s+(.*?)\s*$", line)
        if m:
            if name is not None:
                parts[name] = "\n".join(buf).strip()
            name, buf = m.group(1).lower(), []
        elif name is not None:
            buf.append(line)
    if name is not None:
        parts[name] = "\n".join(buf).strip()
    return parts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--kind", required=True, choices=("cover", "linkedin", "followup"))
    ap.add_argument("--lang", default="en", choices=("en", "es"))
    ap.add_argument("--premium", action="store_true")
    ap.add_argument("--second", action="store_true")
    ap.add_argument("--profile", default=str(ROOT / "profile.md"))
    args = ap.parse_args()

    path = Path(args.file)
    if not path.exists():
        print(f"missing file: {path}")
        sys.exit(2)
    raw = path.read_text(encoding="utf-8")
    profile = Path(args.profile).read_text(encoding="utf-8") if Path(args.profile).exists() else ""
    cv_en = (ROOT / "cv" / "cv-en.tex")
    known = (profile + "\n" + (cv_en.read_text(encoding="utf-8") if cv_en.exists() else "")).lower()

    fails = 0

    def report(level, check, detail=""):
        nonlocal fails
        if level == "FAIL":
            fails += 1
        print(f"{level} {check}" + (f": {detail}" if detail else ""))

    lines = raw.splitlines()
    if not lines or lines[0].strip() != STATUS:
        report("FAIL", "status", f"first line must be exactly `{STATUS}`")
    m = NOTES_RE.search(raw)
    if not m:
        report("FAIL", "notes", "missing `## NEEDS REVIEW` section (it must exist, even when it only says none)")
        body = raw
    else:
        body = raw[:m.start()]
    body = "\n".join(body.splitlines()[1:]) if lines and lines[0].startswith("STATUS") else body
    sections = split_sections(body)

    # What would be pasted, and the budgets per kind
    if args.kind == "cover":
        sent = body.strip()
        words = len(sent.split())
        print(f"INFO words={words}")
        if not 250 <= words <= 350:
            report("FAIL", "length", f"{words} words, need 250-350")
        elif words > 330:
            report("WARN", "length", f"{words} words, keep it short: cut")
        else:
            report("OK", "length", f"{words} words")
    elif args.kind == "linkedin":
        for need in ("connection note", "dm", "inmail subject"):
            if not sections.get(need):
                report("FAIL", "sections", f"missing or empty `## {need}`")
        note, dm, subj = (sections.get(k, "") for k in ("connection note", "dm", "inmail subject"))
        sent = "\n".join((note, dm, subj))
        budget = 300 if args.premium else 200
        n_sent = len([s for s in re.split(r"(?<=[.!?])\s+", note.strip()) if s])
        print(f"INFO note_chars={len(note)} budget={budget} note_sentences={n_sent} "
              f"dm_words={len(dm.split())} subject_chars={len(subj)}")
        report("OK" if len(note) <= budget else "FAIL", "note-chars", f"{len(note)}/{budget}")
        report("OK" if n_sent <= 3 else "FAIL", "note-sentences", f"{n_sent} (max 3)")
        report("OK" if 60 <= len(dm.split()) <= 90 else "FAIL", "dm-words", f"{len(dm.split())} (need 60-90)")
        report("OK" if 0 < len(subj) <= 60 and "\n" not in subj else "FAIL", "subject", f"{len(subj)} chars, one line, max 60")
        if re.search(r"https?://|www\.|@\w+\.\w+|\b\w+\.(com|dev|io)\b", note):
            report("FAIL", "note-links", "no link or email in the connection note")
        if EMOJI.search(note):
            report("FAIL", "note-emoji", "no emoji in the connection note (counted as 2 by some counters)")
    else:
        sent = "\n".join((sections.get("subject", ""), sections.get("message", "")))
        if not sections.get("message"):
            report("FAIL", "sections", "missing or empty `## Message`")
        words = len(sections.get("message", "").split())
        limit = 90 if args.second else 150
        print(f"INFO words={words} limit={limit}")
        report("OK" if 0 < words <= limit else "FAIL", "length", f"{words} words (limit {limit})")

    # Checks that apply to all text that would be sent
    if re.search("\u2014|\u2013|---|\\s--\\s", sent):
        report("FAIL", "dashes", "em dash, en dash, `--` or `---` in sendable text")
    else:
        report("OK", "dashes")
    if re.search(r"\+\d[\d\s().-]{7,}\d|\b\d{3}[\s.-]\d{3,4}[\s.-]\d{4}\b|\b\d{10,}\b", sent):
        report("FAIL", "phone", "phone number pattern in sendable text")
    else:
        report("OK", "phone")
    hit = sorted({x.group(0) for x in re.finditer(EMPLOYERS, sent, re.I)})
    report("FAIL" if hit else "OK", "employers", ("employer/client names: " + ", ".join(hit)) if hit else "")
    hit = sorted({x.group(0).lower() for x in re.finditer(BANNED, sent, re.I)})
    report("FAIL" if hit else "OK", "banned-phrases", ", ".join(hit))
    hit = sorted({x.group(0).lower() for x in re.finditer(BAD_FACTS, sent, re.I)})
    report("FAIL" if hit else "OK", "forbidden-facts", ", ".join(hit))
    if re.search(r"\b\d+\+?\s*(?:years?|yrs?|a\u00f1os)\b|years of experience|a\u00f1os de experiencia", sent, re.I):
        report("FAIL", "years", "no years-of-experience numbers")
    else:
        report("OK", "years")
    if re.search(r"<[A-Za-z][^>]*>|\[[A-Z][A-Za-z ]{3,}[^\]]*\]|TODO|XXX|\.\.\.\s*$", sent, re.M):
        report("FAIL", "placeholders", "unfilled placeholder or TODO in sendable text")
    else:
        report("OK", "placeholders")
    low = sent.lower()
    tools = sorted(t for t in TECH if re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])", low)
                   and not re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])", known))
    report("FAIL" if tools else "OK", "tools-not-in-profile", ", ".join(tools))
    unconf = sorted(t for t in UNCONFIRMED if re.search(r"(?<![a-z0-9])" + t + r"(?![a-z0-9])", low))
    if unconf:
        report("WARN", "unconfirmed-skill", ", ".join(unconf) + " (PROFILE marks scope unconfirmed: confirm with candidate)")
    nums = sorted(set(re.findall(r"(?<![\w.])\d+(?:[.,]\d+)?[x+]?(?![\w])", sent)))
    bad_nums = [n for n in nums if not re.search(r"(?<![\w.])" + re.escape(n) + r"(?![\w])", known)]
    print(f"INFO numbers={', '.join(nums) or 'none'}")
    report("FAIL" if bad_nums else "OK", "numbers", ("not in PROFILE or CV: " + ", ".join(bad_nums)) if bad_nums else
           "all appear in PROFILE or CV (still trace each to approved wording)")
    traits = sorted({x.group(0).lower() for x in re.finditer(
        r"\b(?:regularly|comfortable|familiar|used to|seasoned|deeply|extensive(?:ly)?|expert|"
        r"mostly|daily|day to day|proven|natural(?:ly)?|second nature)\b", sent, re.I)})
    if traits:
        report("WARN", "trait-or-degree", ", ".join(traits) + " (state a proof only as far as its source bullet goes)")
    if sent.count("!") > 1:
        report("WARN", "exclamations", f"{sent.count('!')} exclamation marks, max 1")
    if args.kind != "linkedin" and EMOJI.search(sent):
        report("WARN", "emoji", "emoji found, voice rule is almost never")
    if re.search(ANTITHESIS, sent, re.I):
        report("WARN", "antithesis", "balanced antithesis pattern, rewrite")
    if args.lang == "es" and re.search(VOSEO, sent, re.I):
        report("WARN", "voseo", "tuteo form found, use voseo")
    for url in re.findall(r"(?:https?://|www\.)\S+", sent):
        clean_url = re.sub(r"^https?://(?:www\.)?", "", url, flags=re.I).rstrip(".,);")
        if clean_url.lower() not in known:
            report("WARN", "url", f"{url} is not listed in profile.md")

    print("SELFCHECK: PASS" if fails == 0 else f"SELFCHECK: FAIL ({fails})")
    sys.exit(0 if fails == 0 else 1)


if __name__ == "__main__":
    main()
