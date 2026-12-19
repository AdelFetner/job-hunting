"""Shared helpers for the job-hunting tests. Stdlib only."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
ROOT = SCRIPTS.parent
FIXTURES = SCRIPTS / "tests" / "fixtures"
FIXTURE_PROFILE = FIXTURES / "profile.md"
FIXTURE_CV = FIXTURES / "cv-en.tex"
sys.path.insert(0, str(SCRIPTS))


def run(script: str, *args: str, csv: Path | None = None, confirmed: bool = False, stdin: str | None = None,
        extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """Run scripts/<script> in a clean environment. JOBS_CSV points at a scratch table, never at jobs/jobs.csv."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("JOBS_USER_CONFIRMED", "JOBS_CSV", "JOBS_CONFIG", "JOBS_PROFILE", "JOBS_CV")}
    env["PYTHONIOENCODING"] = "utf-8"
    env["JOBS_PROFILE"] = str(FIXTURE_PROFILE)
    env["JOBS_CV"] = str(FIXTURE_CV)
    if csv is not None:
        env["JOBS_CSV"] = str(csv)
    if confirmed:
        env["JOBS_USER_CONFIRMED"] = "1"
    if extra_env:
        env.update(extra_env)
    return subprocess.run([sys.executable, str(SCRIPTS / script), *args], capture_output=True, text=True,
                          encoding="utf-8", env=env, input=stdin)


def lead(url: str = "https://example.com/jobs/1", company: str = "Acme", title: str = "Senior Full-Stack Engineer",
         **extra: str) -> dict[str, str]:
    base = {"url": url, "company": company, "title": title, "location": "Remote LATAM", "posted": "2026-11-20",
            "source": "test"}
    base.update(extra)
    return base


def write_leads(folder: Path, leads: list[dict[str, str]], name: str = "leads.jsonl") -> Path:
    path = folder / name
    path.write_text("\n".join(json.dumps(item) for item in leads) + "\n", encoding="utf-8")
    return path


def tmpdir() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(prefix="jh-test-")
