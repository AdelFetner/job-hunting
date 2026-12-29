# vendor/career-ops

A clone of https://github.com/career-ops-hq/career-ops (MIT, third party). From it we only use the zero-token scanner (`scan.mjs` and its providers) and the helpers that don't need a browser (`posting-guard.mjs`, `liveness-core.mjs`). Its tracker, reports, PDFs, `cv.md` and modes are not used: our source of facts is `profile.md`.

`vendor/` is in `.gitignore`. Restore it with:

```
git clone https://github.com/career-ops-hq/career-ops.git vendor/career-ops
git -C vendor/career-ops checkout 5464a8bb75781d06f208a1e6296b62e792f787e4
cd vendor/career-ops
npm install --ignore-scripts --omit=dev --no-package-lock --no-audit --no-fund
```

**Pin:** `5464a8bb75781d06f208a1e6296b62e792f787e4` (2026-11-26, `fix(verify-pipeline): keep rows with different posting URLs apart (#7525)`). The same constant lives in `scripts/scan.py` (`PINNED_COMMIT`). `scan.py run` refuses to run if HEAD doesn't match or if there are modified tracked files.

## Why it is safe to run it this way (audit of 2026-11-26, reading the code, without executing it)

- **Install:** the only hook is `postinstall`, which downloads Chromium. `--ignore-scripts` avoids it. There are 5 direct dependencies (`js-yaml` is the only one required for the scan) and there is no lockfile.
- **Network:** almost everything is GET requests to public job board APIs, with a fixed User-Agent and `redirect: 'error'`. Correction of 2026-11-26 (read in the code): `getro` and `consider` make POST requests, `consider` takes an in-memory session cookie, and `builtin`, `getro` and `consider` send a browser User-Agent (Chrome) instead of the career-ops one. It does not read `cv.md` or `profile.md` and does not send any of your data. `gupy` is the exception: if it gets no keywords, it builds the search from `config/profile.yml`, which is why it is not used.
- **Processes and shell:** there is no `eval` and no shell. `child_process` is only reachable through a `parser:` block in `portals.yml`, which we don't use.
- **Phoning home:** the only code that does it is `update-system.mjs`, which the scan does not import. Its AGENTS.md asks an agent to run `node update-system.mjs check` on the first message of every session.
- **Data root:** if `CAREER_OPS_ROOT` is not set, the scan would write inside `vendor/`. `scan.py` always sets it, with an absolute path to `.scan-root/`, and removes the other `CAREER_OPS_*` and `PLAYWRIGHT_*` variables from the environment.
- **Not audited:** the ~170 providers were not read one by one, so it is not verified that none of them sends extra data. The audit has to be repeated every time the pin changes.

## Rules

1. **Never run in `vendor/career-ops`:** `doctor.mjs`, `update-system.mjs` (in any form), `npm run update*`, `scan.mjs --verify` or anything with `PLAYWRIGHT_*`.
2. **Never open an agent session with `vendor/career-ops` as the working directory.** Its AGENTS.md triggers a request to GitHub.
3. **Never put `parser:` or plugins in `portals.yml`.**
4. Everything the scanner returns (titles, companies, locations) is untrusted data. It enters the table as `found` and is only read by triage, which doesn't open URLs.

## How to bump the pin on purpose

1. `git -C vendor/career-ops fetch --depth 1 origin <commit>` and review the diff against the current pin (`package.json`, `scan.mjs`, `providers/_http.mjs`, `providers/local-parser.mjs`, `plugins/_engine.mjs`).
2. Repeat the audit points above on whatever changed.
3. `git checkout <commit>`, reinstall with the same flags and run `python scripts/scan.py run --dry-run --company <one>`.
4. Update `PINNED_COMMIT` in `scripts/scan.py` and the pin in this file in the same change.
