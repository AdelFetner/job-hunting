"""Per host pacing, hourly send cap, host pauses and the general breaker (spec §8, plan Task 7).

State is one JSON file: {"hosts": {host: {"last": ts, "next_ok": ts, "sends": [ts...], "paused_until": ts,
"pause_reason": text}}, "breaker": {"fails": n, "tripped": bool}}. Limiter and Breaker may share the file; each write
keeps the other's keys.
Unreadable state raises LimitsError: forgetting a pause or a trip would let the sender go on, so it fails closed.
"""
from __future__ import annotations

import json
import math
import random
import time
from pathlib import Path
from typing import Callable

from jobs import atomic_write

BACKOFF = (60, 120, 240)
TECHNICAL = frozenset({"captcha", "rate limited", "send failed", "outcome unknown"})

_HOUR = 3600.0
MAX_FAILS = 3


class LimitsError(Exception):
    pass


def _load(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LimitsError(f"{path} is not valid JSON ({exc}); fix or delete it") from exc
    if not isinstance(data, dict):
        raise LimitsError(f"{path} must hold a JSON object; fix or delete it")
    return data


def _save(path: Path, data: dict) -> None:
    atomic_write(path, json.dumps(data, indent=2, sort_keys=True) + "\n")


class Limiter:
    def __init__(
        self,
        path: Path,
        clock: Callable[[], float] = time.time,
        rng=None,
        min_gap: float = 45.0,
        jitter: float = 0.3,
        per_hour: int = 6,
    ):
        self.path = Path(path)
        self.clock = clock
        self.rng = rng if rng is not None else random.Random()
        self.min_gap = min_gap
        self.jitter = jitter
        self.per_hour = per_hour

    def _host(self, data: dict, host: str) -> dict:
        hosts = data.setdefault("hosts", {})
        entry = hosts.setdefault(host, {})
        now = self.clock()
        entry["sends"] = [t for t in entry.get("sends", []) if now - t <= _HOUR]
        return entry

    def _read(self, host: str) -> dict:
        return self._host(_load(self.path), host)

    def visit_wait(self, host: str) -> float:
        entry = self._read(host)
        now = self.clock()
        if entry.get("paused_until", 0) > now:
            return math.inf
        return max(0.0, entry.get("next_ok", 0) - now)

    def record_visit(self, host: str) -> None:
        data = _load(self.path)
        entry = self._host(data, host)
        now = self.clock()
        gap = self.min_gap * (1 + self.rng.uniform(-self.jitter, self.jitter))
        entry["last"] = now
        entry["next_ok"] = now + gap
        _save(self.path, data)

    def send_allowed(self, host: str) -> bool:
        return len(self._read(host)["sends"]) < self.per_hour

    def record_send(self, host: str) -> None:
        data = _load(self.path)
        entry = self._host(data, host)
        entry["sends"].append(self.clock())
        _save(self.path, data)

    def pause(self, host: str, hours: float = 24, reason: str = "") -> None:
        """Keep away from the host for `hours`. A pause never shortens one already running: the later end wins, with
        its reason."""
        data = _load(self.path)
        entry = self._host(data, host)
        until = self.clock() + hours * _HOUR
        if until >= entry.get("paused_until", 0):
            entry["paused_until"] = until
            entry["pause_reason"] = reason
        _save(self.path, data)

    def paused(self, host: str) -> bool:
        return self._read(host).get("paused_until", 0) > self.clock()

    def pauses(self) -> dict[str, tuple[float, str]]:
        """host -> (paused until, why) for every pause still running."""
        now = self.clock()
        return {host: (entry["paused_until"], str(entry.get("pause_reason", "")))
                for host, entry in _load(self.path).get("hosts", {}).items()
                if isinstance(entry, dict) and entry.get("paused_until", 0) > now}

    def unpause(self, host: str) -> bool:
        """Lift the pause of one host. True when a pause was running."""
        data = _load(self.path)
        entry = data.get("hosts", {}).get(host)
        if not isinstance(entry, dict) or entry.get("paused_until", 0) <= self.clock():
            return False
        entry.pop("paused_until", None)
        entry.pop("pause_reason", None)
        _save(self.path, data)
        return True


class Breaker:
    """Three technical failures in a row stop everything until reset() (send.py resume)."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def _state(self, data: dict) -> dict:
        return data.setdefault("breaker", {"fails": 0, "tripped": False})

    @property
    def tripped(self) -> bool:
        return bool(self._state(_load(self.path)).get("tripped", False))

    @property
    def fails(self) -> int:
        """Technical failures in a row so far (MAX_FAILS once tripped)."""
        return int(self._state(_load(self.path)).get("fails", 0))

    def record(self, ok: bool) -> None:
        data = _load(self.path)
        state = self._state(data)
        if state.get("tripped"):
            return
        if ok:
            state["fails"] = 0
        else:
            state["fails"] = state.get("fails", 0) + 1
            if state["fails"] >= MAX_FAILS:
                state["tripped"] = True
        _save(self.path, data)

    def reset(self) -> None:
        data = _load(self.path)
        data["breaker"] = {"fails": 0, "tripped": False}
        _save(self.path, data)
