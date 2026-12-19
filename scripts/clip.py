#!/usr/bin/env python3
"""Copy a draft (or one section of it) to the Windows clipboard, keeping UTF-8 accents. Stdlib only.

    clip.py <file> [--section HEADING] [--print-only]

What is copied is the paste-ready text, nothing else:
  * the leading `STATUS: DRAFT, NOT APPROVED` line is dropped;
  * everything from a `NEEDS REVIEW` / `GAPS FOR REVIEW` (or `NEEDS CANDIDATE` / `GAPS FOR CANDIDATE`) heading to the end of the file is dropped (notes for the candidate);
  * with --section, only the body under the Markdown heading whose title matches HEADING (case-insensitive,
    the first match), up to the next heading of the same or higher level, and the heading itself is dropped.

The text goes through a temp file read by PowerShell with `Get-Content -Raw -Encoding UTF8 | Set-Clipboard`,
because piping non-ASCII text straight to `clip.exe` loses the accents. Prints what was copied and its size.
Exit 0 copied, 1 nothing to copy or the clipboard call failed, 2 usage or missing file/section.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

STATUS_RE = re.compile(r"^\s*(%\s*)?STATUS:\s*DRAFT", re.I)
NOTES_RE = re.compile(r"^\s*#{1,6}\s*(?:NEEDS|GAPS FOR)\s+(?:REVIEW|CANDIDATE|USER)\b", re.I)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


def paste_ready(text: str) -> str:
    lines = text.splitlines()
    if lines and STATUS_RE.match(lines[0]):
        lines = lines[1:]
    out: list[str] = []
    for line in lines:
        if NOTES_RE.match(line):
            break
        out.append(line)
    return "\n".join(out).strip("\n")


def section(text: str, title: str) -> str | None:
    wanted = title.strip().lower()
    lines = text.splitlines()
    start = level = None
    for i, line in enumerate(lines):
        m = HEADING_RE.match(line)
        if m and m.group(2).strip().lower() == wanted:
            start, level = i + 1, len(m.group(1))
            break
    if start is None:
        return None
    body: list[str] = []
    for line in lines[start:]:
        m = HEADING_RE.match(line)
        if m and len(m.group(1)) <= level:
            break
        body.append(line)
    return "\n".join(body).strip("\n")


def to_clipboard(text: str) -> None:
    fd, name = tempfile.mkstemp(suffix=".txt", prefix="clip-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        ps = f"Get-Content -Raw -Encoding UTF8 -LiteralPath '{name}' | Set-Clipboard"
        res = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps], capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError((res.stderr or "powershell failed").strip())
    finally:
        try:
            os.remove(name)
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("file")
    ap.add_argument("--section", help="copy only the body under this Markdown heading")
    ap.add_argument("--print-only", action="store_true", help="print what would be copied, do not touch the clipboard")
    args = ap.parse_args(argv)

    path = Path(args.file)
    if not path.is_file():
        print(f"clip.py: no such file: {path}", file=sys.stderr)
        return 2
    raw = path.read_text(encoding="utf-8")
    text = paste_ready(raw)
    if args.section:
        picked = section(text, args.section)
        if picked is None:
            print(f"clip.py: no heading '{args.section}' in {path}", file=sys.stderr)
            return 2
        text = picked
    if not text.strip():
        print("clip.py: nothing to copy", file=sys.stderr)
        return 1

    if not args.print_only:
        try:
            to_clipboard(text)
        except (RuntimeError, OSError) as exc:
            print(f"clip.py: clipboard failed: {exc}", file=sys.stderr)
            return 1
    words = len(text.split())
    print(f"{'would copy' if args.print_only else 'copied'} {len(text)} chars, {words} words from {path}"
          f"{' [' + args.section + ']' if args.section else ''}")
    print("-" * 40)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
