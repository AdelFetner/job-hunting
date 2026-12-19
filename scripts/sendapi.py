"""Client of the job-hunting web app with the sender token (spec §5, §6).

The server decides caps, window, company rule and tier. This module only speaks the wire protocol, validates what
it sends before any network call, and turns the server's refusals into `Refused` with the server's own code.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import jobs as J

CONFIG = Path.home() / ".job-hunting" / "sender.json"
CODES = {"disabled", "outside_window", "not_claimable", "blocked", "company_busy", "cap_low", "cap_mid", "per_hour", "not_found"}
# Kept equal to QUEUE_REASONS in apps-script/Code.gs; a test pins both.
QUEUE_REASONS = ("platform account", "unknown ATS", "captcha", "unknown required field", "eligibility unclear",
                 "same company, other posting", "language", "outcome unknown", "rate limited", "send failed")
RESULTS = ("sent", "failed", "ignore")
REFUSED_PREFIX = "web app refused: "


class SenderError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Refused(SenderError):
    """The server answered {"ok": false, "error": <code>}."""


@dataclass(frozen=True)
class Control:
    enabled: bool
    window: str
    wave: str
    wave_n: str
    raw: dict[str, str]


@dataclass(frozen=True)
class Claim:
    row: dict[str, str]
    queue_decision: str


def _text(value: object) -> str:
    return "" if value is None else str(value)


class SenderClient:
    def __init__(self, config: Path = CONFIG, opener=None) -> None:
        self.backend = J.SheetBackend(config, opener)

    def _call(self, action: str, payload: dict | None = None, attempts: int | None = None) -> dict:
        try:
            return self.backend.call(action, payload, attempts)
        except J.JobsError as exc:
            text = str(exc)
            if text.startswith(REFUSED_PREFIX):
                raise Refused(text.removeprefix(REFUSED_PREFIX).strip()) from exc
            raise SenderError(text) from exc

    def _table(self, action: str, key: str) -> list[dict]:
        items = self._call(action).get(key)
        if not isinstance(items, list):
            raise SenderError(f"unexpected answer from the web app (no {key} list)")
        return [{str(k): _text(v) for k, v in item.items()} for item in items if isinstance(item, dict)]

    def control(self) -> Control:
        raw = self._call("control_get").get("control")
        if not isinstance(raw, dict):
            raise SenderError("unexpected answer from the web app (no control map)")
        raw = {str(k): _text(v) for k, v in raw.items()}
        # Anything other than the exact word "yes" keeps the gate closed.
        return Control(raw.get("enabled", "").strip().lower() == "yes", raw.get("window", ""), raw.get("wave", ""),
                       raw.get("wave_n", ""), raw)

    def rows(self) -> list[dict]:
        return [{c: row.get(c, "") for c in J.COLUMNS} for row in self._table("list", "jobs")]

    def claim(self, id: str) -> Claim:
        data = self._call("claim", {"id": id}, attempts=1)
        row = data.get("row")
        if not isinstance(row, dict):
            raise SenderError("unexpected answer from the web app (no row in claim)")
        return Claim({str(k): _text(v) for k, v in row.items()}, _text(data.get("queue_decision")))

    def finish(self, id: str, result: str, *, channel: str = "", reason: str = "", detail: str = "", ats: str = "",
               lang: str = "", text: str = "", options: str = "") -> None:
        if result not in RESULTS:
            raise SenderError(f"invalid result: {result!r}")
        if result == "sent" and not channel:
            raise SenderError("a sent result needs a channel")
        if result == "failed" and reason not in QUEUE_REASONS:
            raise SenderError(f"a failed result needs a reason from QUEUE_REASONS, got {reason!r}")
        if result == "ignore" and not reason:
            raise SenderError("an ignore result needs a reason")
        self._call("finish", {"id": id, "result": result, "channel": channel, "reason": reason, "detail": detail,
                              "ats": ats, "lang": lang, "text": text, "options": options}, attempts=1)

    def queue_add(self, id: str, reason: str, detail: str, options: str = "") -> bool:
        if reason not in QUEUE_REASONS:
            raise SenderError(f"reason must be one of QUEUE_REASONS, got {reason!r}")
        data = self._call("queue_add", {"id": id, "reason": reason, "detail": detail, "options": options}, attempts=1)
        return data.get("added") is True

    def queue(self) -> list[dict]:
        return self._table("queue_list", "queue")

    def answers(self) -> list[dict]:
        return self._table("answers_list", "answers")
