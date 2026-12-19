"""The approved application note: language detection, template rendering, note choice, factcheck gate.

No model is involved. The text comes only from agents/templates/apply-*.md, filled with the company, the role and
a theme/stack picked by fixed rules from the posting.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(path: Path) -> dict:
    text = Path(path).read_text(encoding="utf-8")
    parts = re.split(r"^## (.+?)\s*$", text, flags=re.M)
    secs = {parts[i]: parts[i + 1].strip() for i in range(1, len(parts), 2)}
    out: dict = {"standard": secs["standard"], "short": secs["short"], "themes": {}}
    for name, body in secs.items():
        if name in ("generic", "achievement") or name.startswith("theme: "):
            pairs = dict(re.findall(r"^(long|short): (.+)$", body, flags=re.M))
            if name.startswith("theme: "):
                out["themes"][name[7:]] = pairs
            else:
                out[name] = pairs
    return out


def load_rules(path: Path) -> tuple[list[tuple[str, ...]], list[tuple[str, ...]]]:
    text = Path(path).read_text(encoding="utf-8")
    fences = re.findall(r"```\n(.*?)```", text, flags=re.S)

    def pairs(block: str, sep: str) -> list[tuple[str, ...]]:
        return [tuple(s.strip() for s in line.split(sep, 1)) for line in block.splitlines() if sep in line]

    return pairs(fences[0], " :: "), pairs(fences[1], " :: ")


TPL = {"en": load(ROOT / "agents/templates/apply-en.md"), "es": load(ROOT / "agents/templates/apply-es.md")}
_THEMES, _STACK = load_rules(ROOT / "agents/templates/apply-themes.md")
THEMES = [(i, re.compile(rx)) for i, rx in _THEMES]
STACK = [(n, re.compile(rx)) for n, rx in _STACK]
DEFAULT_LONG = {"en": "TypeScript, React, Next.js, Node.js and NestJS, on AWS and GCP",
                "es": "TypeScript, React, Next.js, Node.js y NestJS, en AWS y GCP"}
DEFAULT_SHORT = "TypeScript, React, Next.js, Node.js, NestJS"


def pick_themes(title: str, body: str) -> list[tuple[str, int]]:
    t, b = title.lower(), body.lower()
    scored = []
    for order, (tid, rx) in enumerate(THEMES):
        s = (3 if rx.search(t) else 0) + min(len(rx.findall(b)), 3)
        if s >= 2:
            scored.append((-s, order, tid, s))
    scored.sort()
    return [(tid, s) for _, _, tid, s in scored[:2]]


def pick_stack(title: str, body: str) -> list[str]:
    text = (title + "\n" + body).lower()
    return [n for n, rx in STACK if rx.search(text)][:5]


def join_and(items: list[str], lang: str) -> str:
    w = "and" if lang == "en" else "y"
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + f" {w} " + items[-1]


def clean_role(title: str) -> str:
    t = re.split(r"\s[|\u2013\u2014-]\s|\(|,|;|\s/\s", title)[0].strip(" -|")
    return t or title


def clean_company(name: str) -> str:
    return re.split(r"\s[|\u2013\u2014-]\s|\(", name)[0].strip() or name


def render(lang: str, kind: str, company: str, title: str, body: str = "") -> str:
    T = TPL[lang]
    themes, stack = (pick_themes(title, body), pick_stack(title, body)) if body else ([], [])
    ids = [t for t, _ in themes]
    if kind == "standard":
        stk = join_and(stack, lang) if len(stack) >= 2 else DEFAULT_LONG[lang]
        if not ids:
            th = T["generic"]["long"]
        elif len(ids) == 1:
            th = T["themes"][ids[0]]["long"] + " " + T["achievement"]["long"]
        else:
            th = " ".join(T["themes"][i]["long"] for i in ids)
    else:
        stk = ", ".join(stack) if len(stack) >= 2 else DEFAULT_SHORT
        th = T["themes"][ids[0]]["short"] if ids else T["generic"]["short"]
    return (T[kind].replace("{company}", clean_company(company)).replace("{role}", clean_role(title))
            .replace("{stack}", stk).replace("{themes}", th).replace("{theme}", th))


_ES = {"el", "la", "los", "las", "de", "para", "con", "y", "en", "que", "un", "una", "por", "del", "experiencia", "trabajo", "equipo"}
_EN = {"the", "and", "to", "of", "for", "with", "in", "a", "you", "we", "experience", "team", "work", "our", "will"}


def language_of(title: str, body: str) -> str | None:
    words = re.findall(r"[a-záéíóúñü]+", (title + " " + body[:3000]).lower())
    es, en = sum(w in _ES for w in words), sum(w in _EN for w in words)
    if max(es, en) < 4 or es == en:
        return None
    return "es" if es > en else "en"


def choose_note(lang: str, company: str, title: str, body: str, limit: int | None) -> tuple[str, str] | None:
    for kind in ("standard", "short"):
        text = render(lang, kind, company, title, body)
        if limit is None or len(text) <= limit:
            return kind, text
    return None


def factcheck_blocks(text: str) -> list[str]:
    with tempfile.TemporaryDirectory(prefix="note-") as tmp:
        (Path(tmp) / "cover.md").write_text("STATUS: DRAFT, NOT APPROVED\n\n" + text + "\n", encoding="utf-8")
        proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "factcheck.py"), tmp, "--json"],
                              capture_output=True, text=True, encoding="utf-8")
    data = json.loads(proc.stdout)
    return [f["evidence"] for file in data["files"] for f in file["findings"] if f["level"] == "BLOCK"]
