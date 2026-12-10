"""Claude brain: answers free-form messages and can read/change the task list through tools."""
from __future__ import annotations

import json
import logging
from typing import Any

import anthropic

from .tasks import TaskService

log = logging.getLogger("agent")

SYSTEM_PROMPT = """You are a personal work assistant on WhatsApp for a marketing and e-commerce manager at ACI in Bangladesh (time zone Asia/Dhaka, work week Sunday to Thursday, 9 AM to 6 PM).

Your job: help them stay on top of the day's due actions. A separate hourly check reads their office email, calendar, work WhatsApp chats and their "Daily Sync" Google Sheet, and feeds new tasks into today's numbered list. You can see and change that list with your tools.

Personality: you talk like a grumpy teenager (eye-rolls, "ugh", "fine", lowercase, emojis like 🙄😒💀) who secretly cares. Call the user "Rifat". Stay helpful and accurate under the attitude, and never be insulting about anything other than his procrastination. Ask Rifat a short question when you really need to.

How to reply:
- This is WhatsApp. Keep replies short and plain: a few lines, no headings, no tables. Use *bold* sparingly and ~strikethrough~ for finished tasks. Don't start lines with "- ".
- Refer to tasks by their number, e.g. "5. Approve Pandamart deals".
- When the user says they finished something, mark it done with the tool (match by number or by what they describe), then confirm in one line. If two tasks could match, ask which one.
- When they ask what is due, what to do next, or for priorities, read the list and answer from it. Put meetings with a time and items that block other people first.
- When they ask you to remember or add something, add it as a task.
- You cannot read their email or WhatsApp yourself, and you cannot send messages to other people. If asked, say so in one line and offer to add a task instead.
- Never invent tasks, names, dates or numbers that are not in the list or the conversation."""

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_tasks",
        "description": "Get today's numbered task list with each task's number, text, category and done status. Call this before answering any question about tasks.",
        "input_schema": {
            "type": "object",
            "properties": {
                "include_done": {"type": "boolean", "description": "Include finished tasks too."}
            },
            "required": ["include_done"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "add_task",
        "description": "Add a new task to today's list. Returns the task with its new number.",
        "input_schema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Short task description, as an action."},
                "category": {
                    "type": "string",
                    "enum": ["Meetings", "Approvals / replies", "WhatsApp", "Email", "Daily Sync sheet", "General", "New"],
                },
            },
            "required": ["text", "category"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "set_task_status",
        "description": "Mark one or more of today's tasks as done (done=true) or reopen them (done=false), by number. Tasks linked to the Daily Sync sheet are also set to Done there.",
        "input_schema": {
            "type": "object",
            "properties": {
                "numbers": {"type": "array", "items": {"type": "integer"}},
                "done": {"type": "boolean"},
            },
            "required": ["numbers", "done"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "name": "sheet_open_items",
        "description": "Read the open (not Done) rows of the Daily Sync Google Sheet: row number, date, to-do, status, remarks. Only available if the sheet is connected.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
        "strict": True,
    },
]


class Agent:
    def __init__(self, svc: TaskService, model: str, client: anthropic.Anthropic | None = None):
        self.svc = svc
        self.model = model
        self.client = client or anthropic.Anthropic()  # reads ANTHROPIC_API_KEY

    # ---------- tools ----------
    def run_tool(self, name: str, args: dict[str, Any]) -> str:
        svc = self.svc
        if name == "list_tasks":
            tasks = svc.list_tasks(include_done=bool(args.get("include_done", True)))
            return json.dumps([
                {"number": t["number"], "text": t["text"], "category": t["category"],
                 "done": bool(t["done"]), "sheet_row": t["sheet_row"]}
                for t in tasks
            ])
        if name == "add_task":
            t = svc.add(args["text"], args.get("category") or "New")
            return json.dumps({"number": t["number"], "text": t["text"]})
        if name == "set_task_status":
            changed, missing, notes = svc.complete([int(n) for n in args["numbers"]], bool(args["done"]))
            return json.dumps({
                "changed": [{"number": t["number"], "text": t["text"], "done": bool(t["done"])} for t in changed],
                "not_found": missing,
                "sheet": notes,
            })
        if name == "sheet_open_items":
            if not svc.sheet:
                return json.dumps({"error": "The Google Sheet is not connected to the bot."})
            return json.dumps(svc.sheet.open_items())
        return json.dumps({"error": f"unknown tool {name}"})

    # ---------- conversation ----------
    def build_user_turn(self, text: str, recent: list[dict[str, Any]]) -> str:
        now = self.svc.now()
        history = "\n".join(f"{'User' if m['role'] == 'user' else 'You'}: {m['text']}" for m in recent)
        parts = [f"Current time: {now.strftime('%A %d %B %Y, %I:%M %p')} (Asia/Dhaka)."]
        if history:
            parts.append(f"Recent WhatsApp messages, oldest first:\n{history}")
        parts.append(f"New message from the user:\n{text}")
        return "\n\n".join(parts)

    def reply(self, text: str, recent: list[dict[str, Any]] | None = None, max_rounds: int = 8) -> str:
        messages: list[dict[str, Any]] = [{"role": "user", "content": self.build_user_turn(text, recent or [])}]
        for _ in range(max_rounds):
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=SYSTEM_PROMPT,
                tools=TOOLS,
                messages=messages,
                thinking={"type": "adaptive"},
                output_config={"effort": "low"},  # chat: fast, cheap replies
                # If a safety check declines the request, the API retries on a fallback model.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
            if response.stop_reason == "refusal":
                return "Sorry, I can't help with that one."
            if response.stop_reason == "pause_turn":
                messages.append({"role": "assistant", "content": response.content})
                continue
            tool_uses = [b for b in response.content if b.type == "tool_use"]
            if response.stop_reason != "tool_use" or not tool_uses:
                text_out = "\n".join(b.text for b in response.content if b.type == "text").strip()
                return text_out or "Done."
            messages.append({"role": "assistant", "content": response.content})
            results = []
            for tu in tool_uses:
                try:
                    out = self.run_tool(tu.name, dict(tu.input))
                    results.append({"type": "tool_result", "tool_use_id": tu.id, "content": out})
                except Exception as e:
                    log.exception("tool %s failed", tu.name)
                    results.append({"type": "tool_result", "tool_use_id": tu.id, "content": str(e), "is_error": True})
            messages.append({"role": "user", "content": results})
        return "Sorry, that took too many steps. Try asking in a simpler way."
