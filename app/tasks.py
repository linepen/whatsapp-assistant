"""Task-list logic shared by quick commands, the Claude tools, the feed API and the scheduler."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Callable
from zoneinfo import ZoneInfo

from .store import Store

CATEGORY_ORDER = ["Meetings", "Approvals / replies", "WhatsApp", "Email", "Daily Sync sheet", "General", "New"]


class TaskService:
    def __init__(self, store: Store, tz: str, sheet: Any = None, clock: Callable[[], datetime] | None = None):
        self.store = store
        self.tz = ZoneInfo(tz)
        self.sheet = sheet  # SheetClient or None
        self._clock = clock

    # ---------- time ----------
    def now(self) -> datetime:
        return self._clock() if self._clock else datetime.now(self.tz)

    def today(self) -> str:
        return self.now().strftime("%Y-%m-%d")

    def ensure_today(self) -> None:
        """On the first touch of a new day, carry over yesterday's open tasks."""
        today = self.today()
        if self.store.get("current_day") != today:
            prev = self.store.get("current_day") or (self.now() - timedelta(days=1)).strftime("%Y-%m-%d")
            self.store.carry_over_open(prev, today, self.now())
            self.store.set("current_day", today)

    # ---------- reading ----------
    def list_tasks(self, include_done: bool = True) -> list[dict[str, Any]]:
        self.ensure_today()
        tasks = self.store.tasks_for(self.today())
        return tasks if include_done else [t for t in tasks if not t["done"]]

    # ---------- changes ----------
    def add(self, text: str, category: str = "New", source: str = "bot", sheet_row: int | None = None,
            announced: bool = True) -> dict[str, Any]:
        self.ensure_today()
        return self.store.add_task(self.today(), text, self.now(), category, source, sheet_row, announced=announced)

    def complete(self, numbers: list[int], done: bool = True) -> tuple[list[dict], list[int], list[str]]:
        """Mark tasks done (or not done). Returns (changed tasks, unknown numbers, sheet notes)."""
        self.ensure_today()
        changed, missing, notes = [], [], []
        for n in numbers:
            t = self.store.set_done(self.today(), n, done, self.now(), announced=True)
            if not t:
                missing.append(n)
                continue
            changed.append(t)
            if done and t.get("sheet_row") and self.sheet:
                try:
                    self.sheet.mark_done(int(t["sheet_row"]))
                    notes.append(f"Sheet row {t['sheet_row']} set to Done")
                except Exception as e:  # sheet trouble must never block the chat
                    notes.append(f"Couldn't update sheet row {t['sheet_row']}: {e}")
        return changed, missing, notes

    def sync_from_feed(self, tasks: list[dict[str, Any]], day: str | None = None) -> dict[str, int]:
        """Merge a list pushed by the hourly email/WhatsApp check.

        Matching is by number when given, else by identical text. Text from the feed
        updates the task; "done" only moves forward (a task the owner closed in the bot
        stays closed). New tasks are queued for the next update message.
        """
        self.ensure_today()
        day = day or self.today()
        added = updated = closed = 0
        existing = self.store.tasks_for(day)
        by_text = {t["text"].strip().lower(): t for t in existing}
        for item in tasks:
            text = str(item.get("text", "")).strip()
            if not text:
                continue
            number = item.get("number")
            current = self.store.get_task(day, int(number)) if number else by_text.get(text.lower())
            if current is None:
                self.store.add_task(
                    day, text, self.now(), item.get("category") or "New", "feed",
                    item.get("sheet_row"), number=int(number) if number else None,
                    done=bool(item.get("done")), announced=bool(item.get("done")),
                )
                added += 1
                continue
            self.store.update_task(day, current["number"], text=text, category=item.get("category"),
                                   sheet_row=item.get("sheet_row"))
            updated += 1
            if item.get("done") and not current["done"]:
                self.store.set_done(day, current["number"], True, self.now(), announced=False)
                closed += 1
        return {"added": added, "updated": updated, "closed": closed}

    # ---------- formatting for WhatsApp ----------
    @staticmethod
    def line(t: dict[str, Any]) -> str:
        body = f"{t['number']}. {t['text']}"
        return f"~{body}~ ✓" if t["done"] else body

    def full_list_text(self, title: str | None = None) -> str:
        tasks = self.list_tasks()
        now = self.now()
        head = title or f"*Tasks for {now.strftime('%a %d %b')}*"
        if not tasks:
            return f"{head}\nNo tasks yet. Send *add: something* to add one."
        groups: dict[str, list[dict]] = {}
        for t in tasks:
            groups.setdefault(t["category"] or "General", []).append(t)
        order = [c for c in CATEGORY_ORDER if c in groups] + [c for c in groups if c not in CATEGORY_ORDER]
        parts = [head]
        for cat in order:
            parts.append(f"\n*{cat}*")
            parts.extend(self.line(t) for t in groups[cat])
        open_n = sum(1 for t in tasks if not t["done"])
        parts.append(f"\n{open_n} open, {len(tasks) - open_n} done. Reply *done 3* or *add: ...*")
        return "\n".join(parts)

    def pending_changes(self) -> tuple[str | None, list[int]]:
        """Changes the owner hasn't been told about yet (new tasks, completions from the feed)."""
        tasks = self.list_tasks()
        new = [t for t in tasks if not t["announced"] and not t["done"]]
        closed = [t for t in tasks if t["done"] and not t["done_announced"]]
        if not new and not closed:
            return None, []
        lines = [f"*Update {self.now().strftime('%I:%M %p').lstrip('0')}*"]
        if new:
            lines.append("New:")
            lines.extend(self.line(t) for t in new)
        if closed:
            lines.append("Done:")
            lines.extend(self.line(t) for t in closed)
        open_n = sum(1 for t in tasks if not t["done"])
        lines.append(f"{open_n} open. Send *list* for everything.")
        return "\n".join(lines), [t["id"] for t in new + closed]


# ---------- quick commands (answered instantly, no Claude call) ----------
_DONE = re.compile(r"^\s*(done|undo|reopen)\s+([\d,\s&and]+)\s*$", re.I)
_ADD = re.compile(r"^\s*add\s*[:\-]\s*(.+)$", re.I | re.S)
_LIST = re.compile(r"^\s*(list|tasks|todo|to-do|status)\s*[?.!]*\s*$", re.I)
_HELP = re.compile(r"^\s*(help|commands|\?)\s*$", re.I)

HELP_TEXT = (
    "ugh fine, Rifat. here's what i get 🙄\n\n"
    "*list*  (everything today)\n"
    "*done 3*  or  *done 1, 4, 7*  (or swipe-reply *done* on a task)\n"
    "*undo 3*  (reopen it, smh)\n"
    "*add: call Shihab about deals*\n"
    "*remind me at 5pm to call Haresy*\n"
    "*remind me in 30 min to check mail*\n"
    "*remind me tomorrow 10am to pay Daraz*\n"
    "*reminders*  /  *cancel reminder 2*"
)


def parse_numbers(s: str) -> list[int]:
    return [int(x) for x in re.findall(r"\d+", s)]


def quick_command(svc: TaskService, text: str) -> str | None:
    """Handle the fixed commands. Returns the reply, or None if Claude should answer."""
    if _HELP.match(text):
        return HELP_TEXT
    if _LIST.match(text):
        return svc.full_list_text()
    m = _ADD.match(text)
    if m:
        t = svc.add(m.group(1).strip())
        return f"fine. added as *{t['number']}*: {t['text']} 🙄"
    m = _DONE.match(text)
    if m:
        verb, nums = m.group(1).lower(), parse_numbers(m.group(2))
        if not nums:
            return None
        changed, missing, notes = svc.complete(nums, done=(verb == "done"))
        out = []
        if changed:
            label = "Done" if verb == "done" else "Reopened"
            out.append(f"{label}: " + ", ".join(str(t["number"]) for t in changed)
                       + (" ✅ omg Rifat did something 😳" if verb == "done" else " 🙄 seriously?"))
            out.extend(svc.line(t) for t in changed)
        if missing:
            out.append("there's no task " + ", ".join(map(str, missing)) + " today. can you read 💀")
        out.extend(notes)
        open_n = sum(1 for t in svc.list_tasks() if not t["done"])
        out.append(f"{open_n} still open. not that i'm counting. (i am)")
        return "\n".join(out)
    return None
