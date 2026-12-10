"""'remind me ...' parsing and storage (works without an AI key)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

_START = re.compile(r"^\s*remind\s+me\s+(.*)$", re.I | re.S)
_REL = re.compile(r"\bin\s+(\d+)\s*(m|mins?|minutes?|h|hrs?|hours?)\b", re.I)
_DAY = re.compile(
    r"\b(?:on\s+)?(today|tonight|tomorrow|tmrw|sun(?:day)?|mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|"
    r"thu(?:r(?:s(?:day)?)?)?|fri(?:day)?|sat(?:urday)?)\b", re.I)
_TIME = re.compile(r"\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b|\bat\s+(\d{1,2})(?::(\d{2}))?\b", re.I)
_WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def parse_reminder(text: str, now: datetime) -> dict[str, Any] | None:
    """Returns None if the text isn't a reminder request,
    {"when": datetime, "what": str} when understood, or {"when": None, "what": str} when the time is missing."""
    m = _START.match(text)
    if not m:
        return None
    rest = m.group(1)
    when: datetime | None = None

    rel = _REL.search(rest)
    if rel:
        n, unit = int(rel.group(1)), rel.group(2).lower()
        when = now + (timedelta(hours=n) if unit.startswith("h") else timedelta(minutes=n))
        rest = rest[:rel.start()] + rest[rel.end():]
    else:
        day_m, time_m = _DAY.search(rest), _TIME.search(rest)
        if day_m or time_m:
            hour, minute = 10, 0
            if time_m:
                h = time_m.group(1) or time_m.group(4)
                mins = time_m.group(2) or time_m.group(5)
                ampm = (time_m.group(3) or "").lower()
                hour, minute = int(h) % 24, int(mins or 0)
                if ampm == "pm" and hour < 12:
                    hour += 12
                elif ampm == "am" and hour == 12:
                    hour = 0
                elif not ampm and 1 <= hour <= 7:
                    hour += 12  # "at 5" during a workday means 5 PM
            elif day_m and day_m.group(1).lower() == "tonight":
                hour = 20
            base = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if day_m:
                word = day_m.group(1).lower()
                if word in ("tomorrow", "tmrw"):
                    base += timedelta(days=1)
                elif word not in ("today", "tonight"):
                    target = _WEEKDAYS.index(word[:3])
                    ahead = (target - now.weekday()) % 7
                    base += timedelta(days=ahead)
                    if base <= now:
                        base += timedelta(days=7)
            elif base <= now:
                base += timedelta(days=1)
            when = base
            for mm in sorted([x for x in (time_m, day_m) if x], key=lambda x: x.start(), reverse=True):
                rest = rest[:mm.start()] + rest[mm.end():]

    what = re.sub(r"\s+", " ", rest).strip(" ,.:-")
    what = re.sub(r"^(to|about|that|of)\s+", "", what, flags=re.I).strip()
    return {"when": when, "what": what or "something (you didn't say what 🙄)"}


class Reminders:
    def __init__(self, store: Any):
        self.store = store

    def all(self) -> list[dict[str, Any]]:
        return self.store.get("reminders", []) or []

    def add(self, when: datetime, what: str) -> dict[str, Any]:
        items = self.all()
        rid = (max((r["id"] for r in items), default=0) + 1)
        item = {"id": rid, "when": when.isoformat(), "text": what}
        self.store.set("reminders", items + [item])
        return item

    def cancel(self, rid: int) -> bool:
        items = self.all()
        keep = [r for r in items if r["id"] != rid]
        self.store.set("reminders", keep)
        return len(keep) != len(items)

    def pop_due(self, now: datetime) -> list[dict[str, Any]]:
        items = self.all()
        due = [r for r in items if datetime.fromisoformat(r["when"]) <= now]
        if due:
            self.store.set("reminders", [r for r in items if r not in due])
        return due
