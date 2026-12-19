"""events.py: the run registry that the dashboard reads."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

from support import SCRIPTS, run, tmpdir


def events(*args: str, runs: Path) -> subprocess.CompletedProcess:
    return run("events.py", *args, extra_env={"JOBS_RUNS_DIR": str(runs)})


def read_lines(runs: Path, ident: str) -> list[dict]:
    text = (runs / ident / "events.jsonl").read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()]


def read_meta(runs: Path, ident: str) -> dict:
    return json.loads((runs / ident / "meta.json").read_text(encoding="utf-8"))


class Events(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tmpdir()
        self.runs = Path(self._tmp.name) / "runs"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def start(self, kind: str = "triage", total: str = "27", *extra: str) -> str:
        res = events("start", kind, "--total", total, *extra, runs=self.runs)
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout.strip()

    def test_start_creates_meta_and_first_event(self) -> None:
        ident = self.start()
        self.assertRegex(ident, r"^\d{4}-\d\d-\d\d-triage-1$")
        meta = read_meta(self.runs, ident)
        self.assertEqual(meta["id"], ident)
        self.assertEqual(meta["type"], "triage")
        self.assertEqual(meta["status"], "running")
        self.assertEqual(meta["total"], 27)
        self.assertEqual((meta["done"], meta["ok"], meta["fail"]), (0, 0, 0))
        lines = read_lines(self.runs, ident)
        self.assertEqual([item["kind"] for item in lines], ["start"])
        self.assertEqual(lines[0]["done"], None)
        self.assertRegex(meta["started"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")

    def test_ids_count_per_type(self) -> None:
        first = self.start("triage")
        second = self.start("triage")
        scan = self.start("scan")
        self.assertTrue(first.endswith("-triage-1"))
        self.assertTrue(second.endswith("-triage-2"))
        self.assertTrue(scan.endswith("-scan-1"))

    def test_progress_appends_and_updates_meta(self) -> None:
        ident = self.start()
        res = events("progress", ident, "--done", "5", "--ok", "4", "--fail", "1", "--note", "batch one", runs=self.runs)
        self.assertEqual(res.returncode, 0, res.stderr)
        last = read_lines(self.runs, ident)[-1]
        self.assertEqual((last["kind"], last["done"], last["ok"], last["fail"]), ("progress", 5, 4, 1))
        self.assertEqual(last["note"], "batch one")
        meta = read_meta(self.runs, ident)
        self.assertEqual((meta["done"], meta["ok"], meta["fail"]), (5, 4, 1))
        self.assertEqual(meta["status"], "running")

    def test_progress_without_ok_and_fail_keeps_previous_counts(self) -> None:
        ident = self.start()
        events("progress", ident, "--done", "5", "--ok", "4", "--fail", "1", runs=self.runs)
        res = events("progress", ident, "--done", "9", runs=self.runs)
        self.assertEqual(res.returncode, 0, res.stderr)
        meta = read_meta(self.runs, ident)
        self.assertEqual((meta["done"], meta["ok"], meta["fail"]), (9, 4, 1))

    def test_done_above_total_is_allowed(self) -> None:
        ident = self.start(total="3")
        res = events("progress", ident, "--done", "7", runs=self.runs)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(read_meta(self.runs, ident)["done"], 7)

    def test_end_then_progress_is_refused(self) -> None:
        ident = self.start()
        res = events("end", ident, "--status", "ok", "--note", "all good", runs=self.runs)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(read_meta(self.runs, ident)["status"], "ok")
        self.assertEqual(read_lines(self.runs, ident)[-1]["kind"], "end")
        self.assertEqual(read_lines(self.runs, ident)[-1]["status"], "ok")
        late = events("progress", ident, "--done", "6", runs=self.runs)
        self.assertEqual(late.returncode, 1)
        self.assertIn("already ended", late.stderr)
        self.assertEqual(len(read_lines(self.runs, ident)), 2)
        again = events("end", ident, "--status", "failed", runs=self.runs)
        self.assertEqual(again.returncode, 1)
        self.assertEqual(read_meta(self.runs, ident)["status"], "ok")

    def test_unknown_id_names_the_id(self) -> None:
        for args in (("progress", "nope-id", "--done", "1"), ("end", "nope-id", "--status", "ok")):
            res = events(*args, runs=self.runs)
            self.assertEqual(res.returncode, 1)
            self.assertIn("nope-id", res.stderr)
            self.assertEqual(res.stdout, "")

    def test_bad_arguments_exit_one(self) -> None:
        bad_type = events("start", "wave", "--total", "3", runs=self.runs)
        self.assertEqual(bad_type.returncode, 1)
        for kind in ("scan", "triage", "validate", "review", "send", "other"):
            self.assertIn(kind, bad_type.stderr)
        for total in ("-1", "many", "2.5"):
            res = events("start", "scan", "--total", total, runs=self.runs)
            self.assertEqual(res.returncode, 1, total)
            self.assertIn("--total", res.stderr)
        ident = self.start()
        res = events("end", ident, "--status", "done", runs=self.runs)
        self.assertEqual(res.returncode, 1)
        self.assertIn("ok", res.stderr)
        res = events("progress", ident, "--done", "-2", runs=self.runs)
        self.assertEqual(res.returncode, 1)
        self.assertEqual(read_meta(self.runs, ident)["status"], "running")
        self.assertEqual(len(read_lines(self.runs, ident)), 1)

    def test_lines_are_json_and_notes_are_clean(self) -> None:
        note = "line one\nline two\t  " + "x" * 400
        ident = self.start("send", "10", "--note", note)
        events("progress", ident, "--done", "1", "--note", "a\r\nb", runs=self.runs)
        events("end", ident, "--status", "stopped", "--note", note, runs=self.runs)
        text = (self.runs / ident / "events.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("token", text.lower())
        lines = [json.loads(line) for line in text.splitlines()]
        self.assertEqual(len(lines), 3)
        for item in lines:
            self.assertEqual(set(item), {"ts", "kind", "done", "ok", "fail", "status", "note"})
        self.assertEqual(lines[1]["note"], "a b")
        self.assertEqual(len(lines[0]["note"]), 300)
        self.assertTrue(lines[0]["note"].startswith("line one line two x"))
        self.assertNotIn("\n", lines[0]["note"])
        self.assertEqual(read_meta(self.runs, ident)["note"], lines[2]["note"])

    def test_concurrent_progress_keeps_every_line_whole(self) -> None:
        ident = self.start(total="8")
        env = {k: v for k, v in os.environ.items()}
        env["JOBS_RUNS_DIR"] = str(self.runs)
        env["PYTHONIOENCODING"] = "utf-8"
        procs = [subprocess.Popen([sys.executable, str(SCRIPTS / "events.py"), "progress", ident, "--done", str(n),
                                   "--note", "w" * 200], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True) for n in range(1, 9)]
        results = [(p.communicate()[1], p.returncode) for p in procs]
        for err, code in results:
            self.assertEqual(code, 0, err)
        lines = read_lines(self.runs, ident)
        self.assertEqual(len(lines), 9)
        self.assertEqual(sorted(item["done"] for item in lines[1:]), list(range(1, 9)))
        self.assertEqual(read_meta(self.runs, ident)["done"], lines[-1]["done"])

    def test_events_file_uses_lf_line_endings(self) -> None:
        ident = self.start()
        events("progress", ident, "--done", "2", runs=self.runs)
        events("end", ident, "--status", "ok", runs=self.runs)
        raw = (self.runs / ident / "events.jsonl").read_bytes()
        self.assertNotIn(b"\r", raw)
        lines = raw.split(b"\n")
        self.assertEqual(lines.pop(), b"")
        self.assertEqual(len(lines), 3)

    def test_start_writes_the_id_with_lf_only(self) -> None:
        env = {k: v for k, v in os.environ.items() if k != "JOBS_RUNS_DIR"}
        env["JOBS_RUNS_DIR"] = str(self.runs)
        res = subprocess.run([sys.executable, str(SCRIPTS / "events.py"), "start", "triage", "--total", "3"],
                             capture_output=True, env=env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertNotIn(b"\r", res.stdout)
        ident = res.stdout.decode("ascii")
        self.assertRegex(ident, r"^\d{4}-\d\d-\d\d-triage-1\n$")

    def test_stale_lock_is_removed(self) -> None:
        ident = self.start()
        lock = self.runs / ident / ".lock"
        lock.write_bytes(b"")
        old = time.time() - 60
        os.utime(lock, (old, old))
        started = time.monotonic()
        res = events("progress", ident, "--done", "1", runs=self.runs)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertLess(time.monotonic() - started, 5)
        self.assertFalse(lock.exists())
        self.assertEqual(read_meta(self.runs, ident)["done"], 1)


if __name__ == "__main__":
    unittest.main()
