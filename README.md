# WhatsApp work assistant

A personal WhatsApp bot on the official WhatsApp Business Cloud API, with Claude as its brain.
You chat with it from your main WhatsApp; it keeps today's numbered task list and sends updates.

**Set it up:** follow [docs/SETUP.md](docs/SETUP.md) step by step.

## What it does

- **Instant commands** (no AI cost): `list`, `done 3`, `done 1, 4`, `undo 3`, `add: ...`, `help`.
- **Plain-language chat** via Claude: "what's most urgent?", "I sent the plan to Riasat",
  "remind me to call Imtiaz Bhai". Claude reads and changes the list through tools.
- **Scheduled updates**, Sunday to Thursday, Asia/Dhaka: the full list at 9 AM and 6 PM,
  and only the changes (new tasks, things marked done) on the hours in between. Nothing is sent
  when nothing changed.
- **24-hour rule handled**: if you haven't written in 24 hours, it sends the approved
  `task_update` template and holds the full update until you reply.
- **Feed API** so the existing hourly email/WhatsApp check can push tasks in and read back what
  you finished (`POST /api/feed`, `GET /api/tasks`, `POST /api/notify`).
- **Optional Google Sheet link**: marking a sheet-linked task done sets its Status to "Done".
- New day: unfinished tasks carry over with new numbers.
- Only your number can use it. Webhook calls are checked with Meta's signature.

## Layout

```
app/main.py      web server, webhook, feed API, scheduler
app/agent.py     Claude prompt, tools and tool loop
app/tasks.py     task list logic, quick commands, WhatsApp formatting
app/store.py     SQLite storage
app/whatsapp.py  Cloud API client and signature check
app/sheet.py     optional Google Sheet access
scripts/push_tasks.py  push a daily Markdown list to the bot
```

## Develop

```
pip install -r requirements.txt pytest
python -m pytest -q
```

Settings are environment variables; see `.env.example`. No secret belongs in the code.
