#!/usr/bin/env python3
"""Run registry for waves of agents. Stdlib only. The dashboard reads what this writes and never writes it back.

    events.py start TYPE --total N [--note T]                  prints the new run id
    events.py progress ID --done K [--ok A] [--fail B] [--note T]
    events.py end ID --status ok|failed|stopped [--note T]

Files, under JOBS_RUNS_DIR (default: <job-hunting>/data/runs):
    <id>/meta.json     current state of the run, replaced atomically on every event
    <id>/events.jsonl  append-only, one JSON line per event

Id: <YYYY-MM-DD>-<type>-<n>, with n counting per local day and type from 1. Exit 0 on success, 1 with a message on stderr.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import jobs as J  # noqa: E402  (atomic_write lives there once)

TYPES = ["scan", "triage", "validate", "review", "send", "other"]
END_STATUSES = ["ok", "failed", "stopped"]
NOTE_MAX = 300
ID_RE = re.compile(r"^[A-Za-z0-9-]+$")
START_TRIES = 5
IO_TRIES = 40
LOCK_WAIT = 10.0
STALE_LOCK = 30.0


class EventsError(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message: str):
        raise EventsError(message)


def runs_dir() -> Path:
    return Path(os.environ.get("JOBS_RUNS_DIR") or ROOT / "data" / "runs")


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def clean_note(note: str | None) -> str | None:
    return " ".join(note.split())[:NOTE_MAX] if note is not None else None


def count(text: str) -> int:
    if not re.fullmatch(r"\d{1,9}", text):
        raise argparse.ArgumentTypeError(f"'{text}' must be a whole number, 0 or more")
    return int(text)


def retry(action):
    """Windows refuses to open or replace a file another process is replacing at that instant; wait and try again."""
    for attempt in range(IO_TRIES):
        try:
            return action()
        except PermissionError:
            if attempt == IO_TRIES - 1:
                raise
            time.sleep(0.02)


def remove_if_stale(lock: Path) -> bool:
    """A writer killed inside the lock leaves it behind; one older than STALE_LOCK seconds is abandoned."""
    try:
        if time.time() - lock.stat().st_mtime <= STALE_LOCK:
            return False
        lock.unlink()
    except FileNotFoundError:
        return True
    except PermissionError:
        return False
    return True


@contextlib.contextmanager
def run_lock(folder: Path):
    """Windows appends are not atomic across processes (seek, then write), so writers of one run take turns."""
    lock = folder / ".lock"
    deadline = time.monotonic() + LOCK_WAIT
    while True:
        try:
            os.close(os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL))
            break
        except (FileExistsError, PermissionError):
            if remove_if_stale(lock):
                continue
            if time.monotonic() > deadline:
                raise EventsError(f"run {folder.name} is locked by another writer ({lock})")
            time.sleep(0.01)
    try:
        yield
    finally:
        retry(lambda: lock.unlink(missing_ok=True))


def append_event(folder: Path, kind: str, **fields) -> None:
    event = {"ts": now(), "kind": kind, "done": None, "ok": None, "fail": None, "status": None, "note": None}
    event.update(fields)
    line = (json.dumps(event, ensure_ascii=True) + "\n").encode("utf-8")
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0)  # binary: Windows must not turn \n into \r\n
    fd = os.open(folder / "events.jsonl", flags, 0o644)
    try:
        os.write(fd, line)
    finally:
        os.close(fd)


def write_meta(folder: Path, meta: dict) -> None:
    text = json.dumps(meta, ensure_ascii=True, indent=2) + "\n"
    retry(lambda: J.atomic_write(folder / "meta.json", text))


@contextlib.contextmanager
def open_run(ident: str):
    """Yields (folder, meta) of a running run while holding its lock, so read, append and replace are one step."""
    folder = runs_dir() / ident
    if not ID_RE.match(ident) or not folder.is_dir():
        raise EventsError(f"no run with id {ident}")
    with run_lock(folder):
        try:
            meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise EventsError(f"no run with id {ident}")
        except ValueError as exc:
            raise EventsError(f"meta.json of run {ident} is not valid JSON: {exc}")
        if meta.get("status") != "running":
            raise EventsError(f"run {ident} already ended with status {meta.get('status')}")
        yield folder, meta


def cmd_start(args: argparse.Namespace) -> int:
    base = runs_dir()
    base.mkdir(parents=True, exist_ok=True)
    day = date.today().isoformat()
    n = len(list(base.glob(f"{day}-{args.type}-*"))) + 1
    for _ in range(START_TRIES):
        ident = f"{day}-{args.type}-{n}"
        try:
            (base / ident).mkdir(exist_ok=False)
            break
        except FileExistsError:
            n += 1
    else:
        raise EventsError(f"could not reserve a run id for {day}-{args.type} after {START_TRIES} tries")
    stamp = now()
    note = clean_note(args.note)
    meta = {"id": ident, "type": args.type, "started": stamp, "total": args.total, "status": "running", "done": 0,
            "ok": 0, "fail": 0, "updated": stamp, "note": note}
    write_meta(base / ident, meta)
    append_event(base / ident, "start", note=note)
    sys.stdout.buffer.write(f"{ident}\n".encode("ascii"))
    sys.stdout.buffer.flush()
    return 0


def cmd_progress(args: argparse.Namespace) -> int:
    note = clean_note(args.note)
    with open_run(args.id) as (folder, meta):
        meta.update(done=args.done, updated=now())
        if args.ok is not None:
            meta["ok"] = args.ok
        if args.fail is not None:
            meta["fail"] = args.fail
        if note is not None:
            meta["note"] = note
        append_event(folder, "progress", done=args.done, ok=args.ok, fail=args.fail, note=note)
        write_meta(folder, meta)
    return 0


def cmd_end(args: argparse.Namespace) -> int:
    note = clean_note(args.note)
    with open_run(args.id) as (folder, meta):
        meta.update(status=args.status, updated=now())
        if note is not None:
            meta["note"] = note
        append_event(folder, "end", status=args.status, note=note)
        write_meta(folder, meta)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True, parser_class=Parser)
    p = sub.add_parser("start")
    p.add_argument("type", choices=TYPES)
    p.add_argument("--total", type=count, required=True)
    p.add_argument("--note")
    p.set_defaults(fn=cmd_start)
    p = sub.add_parser("progress")
    p.add_argument("id")
    p.add_argument("--done", type=count, required=True)
    p.add_argument("--ok", type=count)
    p.add_argument("--fail", type=count)
    p.add_argument("--note")
    p.set_defaults(fn=cmd_progress)
    p = sub.add_parser("end")
    p.add_argument("id")
    p.add_argument("--status", choices=END_STATUSES, required=True)
    p.add_argument("--note")
    p.set_defaults(fn=cmd_end)
    try:
        args = ap.parse_args(argv)
        return args.fn(args)
    except (EventsError, J.JobsError, OSError) as exc:
        print(f"events.py: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
