"""Check a job-specific CV variant, compile it, and stage it in the draft dir.

Usage (from the repo root):
    python agents/templates/cvcheck.py --slug <slug> --id <id> [--lang en|es]

Reads   cv/<cv-en|cv-es>.tex (base) and cv/variants/<slug>.tex (variant).
Checks  reorder-only edit, structure, dashes, tilde, compile, exactly 1 page, bottom slack.
On PASS copies the variant to drafts/<id>/cv.tex and the PDF to drafts/<id>/cv.pdf.
Prints `OK|FAIL <check>: <detail>` per check and a last line `CVCHECK: PASS` or
`CVCHECK: FAIL (<n>)`. Exit 0 on pass, 1 on any failure, 2 on usage error.
Never edits the base CV files. Stdlib only; page geometry needs pymupdf (falls back to
pypdf for the page count and then cannot check bottom slack).
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

STATUS_LINE = "% STATUS: DRAFT, NOT APPROVED"
SLACK_LIMIT = 806.0  # text limit is ~813.5 pt on A4/Letter single-page layout
TECTONIC_URL = "https://github.com/tectonic-typesetting/tectonic/releases"
ROOT = Path(__file__).resolve().parents[2]
KEEP_SECTIONS = ("summary", "resumen", "experience", "experiencia", "education", "educaci\u00f3n")
STRUCTURAL = r"\\(item|cvcompany|cvrole|cvone|cvsection)\b"


def find_tectonic():
    found = shutil.which("tectonic")
    if found:
        return found
    cand = Path(os.environ.get("TEMP", tempfile.gettempdir())) / "tectonic" / "tectonic.exe"
    return str(cand) if cand.exists() else None


def code_lines(text):
    """Non-blank lines, stripped, without comment-only lines."""
    return [l.strip() for l in text.splitlines() if l.strip() and not l.strip().startswith("%")]


def tokens(line):
    return sorted(re.findall(r"\\[A-Za-z&]+|[A-Za-z0-9.#+/\-]+", line))


def contexts(lines):
    """Map each \\item line to the heading line it sits under (last cvrole/cvone/cvsection)."""
    ctx, here = {}, ""
    for line in lines:
        if re.match(r"\\(cvrole|cvone|cvsection)\b", line):
            here = line
        elif line.startswith("\\item"):
            ctx.setdefault(line, set()).add(here)
    return ctx


def summary_block(lines):
    out, inside = [], False
    for l in lines:
        if l.startswith("\\cvsection"):
            inside = l.lower().startswith(("\\cvsection{summary}", "\\cvsection{resumen}"))
        if inside:
            out.append(l)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug", required=True)
    ap.add_argument("--id", required=True)
    ap.add_argument("--lang", default="en", choices=("en", "es"))
    args = ap.parse_args()

    base_path = ROOT / "cv" / f"cv-{args.lang}.tex"
    var_path = ROOT / "cv" / "variants" / f"{args.slug}.tex"
    draft_dir = ROOT / "drafts" / args.id
    for p in (base_path, var_path):
        if not p.exists():
            print(f"missing file: {p}")
            sys.exit(2)

    failures = []

    def ok(check, detail=""):
        print(f"OK {check}" + (f": {detail}" if detail else ""))

    def fail(check, detail):
        failures.append(check)
        print(f"FAIL {check}: {detail}")

    base_text = base_path.read_text(encoding="utf-8")
    var_text = var_path.read_text(encoding="utf-8")

    first = var_text.splitlines()[0].strip() if var_text.strip() else ""
    ok("status") if first == STATUS_LINE else fail("status", f"first line must be `{STATUS_LINE}`")

    if re.search(r"\\input\{\.\./preamble\}", var_text) and not re.search(r"\\input\{preamble\}", var_text):
        ok("preamble")
    else:
        fail("preamble", "need \\input{../preamble} and no \\input{preamble}")

    bad = [n for n, l in enumerate(var_text.splitlines(), 1) if "\u2014" in l or "\u2013" in l or "---" in l]
    ok("dashes") if not bad else fail("dashes", f"em/en dash or --- on line(s) {bad}")

    tildes = [n for n, l in enumerate(var_text.splitlines(), 1)
              if re.search(r"(?<!\\)~", re.sub(r"(?<!\\)%.*", "", l))]
    ok("tilde") if not tildes else fail("tilde", f"use \\textasciitilde, line(s) {tildes}")

    # Reorder-only: every variant line comes from the base (same text) or is a pure
    # reorder of the tokens of a base line (skills lists, header subtitle).
    base = [l.replace("\\input{preamble}", "\\input{../preamble}") for l in code_lines(base_text)]
    var = code_lines(var_text)
    extra = Counter(var) - Counter(base)
    missing = Counter(base) - Counter(var)
    unpaired = []
    for line in list(extra.elements()):
        reorderable = not re.match(STRUCTURAL, line)
        match = next((m for m in missing if reorderable and m != line and tokens(m) == tokens(line)), None)
        if match:
            missing[match] -= 1
            if missing[match] <= 0:
                del missing[match]
        else:
            unpaired.append(line)
    if unpaired:
        fail("reorder-only", "line(s) not in the base CV (no rewording or additions): "
             + " || ".join(u[:90] for u in unpaired))
    else:
        ok("reorder-only")

    # Dropped lines must be optional ones (bullets, wrappers, spacing, recognition, volunteering)
    dropped = list(missing.elements())
    hard = [m for m in dropped if re.match(r"\\(cvcompany|cvrole)\b", m)]
    hard += [l for l in summary_block(base) if l in dropped]
    hard += [l for l in base if l in dropped
             and re.match(r"\\cvsection\{(" + "|".join(KEEP_SECTIONS) + r")\}", l.lower())]
    ok("required-lines") if not hard else fail("required-lines", "must keep: " + " || ".join(h[:80] for h in hard))

    # Role order and item-to-role membership unchanged
    def roles(lines):
        return [l for l in lines if re.match(r"\\(cvcompany|cvrole)\b", l)]
    if roles(var) == roles(base):
        ok("role-order")
    else:
        fail("role-order", "experience entries must stay complete and in the base (reverse chronological) order")
    bctx, vctx = contexts(base), contexts(var)
    moved = [i[:70] for i, c in vctx.items() if i in bctx and not (c & bctx[i])]
    ok("item-membership") if not moved else fail("item-membership", "bullet moved to another role: " + " || ".join(moved))

    sections = [l for l in var if l.startswith("\\cvsection")]
    if sections and re.match(r"\\cvsection\{(education|educaci\u00f3n)\}", sections[-1].lower()):
        ok("education-last")
    else:
        fail("education-last", "Education must be the last \\cvsection")

    # Compile + page geometry
    pdf_bytes = None
    tectonic = find_tectonic()
    if not tectonic:
        fail("compile", f"tectonic not found (PATH or %TEMP%\\tectonic\\tectonic.exe); download from {TECTONIC_URL}")
    else:
        with tempfile.TemporaryDirectory() as tmp:
            run = subprocess.run([tectonic, "--outdir", tmp, var_path.name], cwd=var_path.parent,
                                 capture_output=True, text=True, encoding="utf-8", errors="replace")
            pdf = Path(tmp) / (var_path.stem + ".pdf")
            if run.returncode != 0 or not pdf.exists():
                tail = "\n".join((run.stderr or run.stdout).strip().splitlines()[-15:])
                fail("compile", "tectonic failed:\n" + tail)
            else:
                ok("compile")
                pages, end_y = None, None
                try:
                    import pymupdf
                    doc = pymupdf.open(str(pdf))
                    pages = len(doc)
                    end_y = max(b[3] for b in doc[-1].get_text("blocks")) if pages else None
                    doc.close()
                except ImportError:
                    try:
                        from pypdf import PdfReader
                        pages = len(PdfReader(str(pdf)).pages)
                    except ImportError:
                        pass
                if pages is None:
                    fail("pages", "install pymupdf or pypdf to count pages")
                elif pages != 1:
                    fail("pages", f"{pages} pages, need exactly 1 (use the trim ladder in cv.md)")
                else:
                    ok("pages", "1")
                    if end_y is None:
                        print("WARN slack: pymupdf missing, bottom slack not checked")
                        pdf_bytes = pdf.read_bytes()
                    elif end_y > SLACK_LIMIT:
                        fail("slack", f"text ends at y={end_y:.0f} pt, limit {SLACK_LIMIT:.0f}; trim one more bullet")
                    else:
                        ok("slack", f"end_y={end_y:.0f} (limit {SLACK_LIMIT:.0f})")
                        pdf_bytes = pdf.read_bytes()

    if failures:
        print(f"CVCHECK: FAIL ({len(failures)})")
        sys.exit(1)
    draft_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(var_path, draft_dir / "cv.tex")
    (draft_dir / "cv.pdf").write_bytes(pdf_bytes)
    print(f"staged: {draft_dir / 'cv.tex'} and {draft_dir / 'cv.pdf'}")
    print("CVCHECK: PASS")


if __name__ == "__main__":
    main()
