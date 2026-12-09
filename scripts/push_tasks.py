"""Push a daily task list (the Markdown format the hourly check keeps) into the bot.

Usage:
    BOT_URL=https://your-bot.up.railway.app FEED_TOKEN=... python scripts/push_tasks.py daily.md [--notify]

The file looks like:
    ## Meetings
    1. [x] 11 AM ACI CB x Digital Sales - done
    2. [ ] Pandamart SOP call Thu 1 PM
    ## Daily Sync sheet
    14. [ ] Check Dec media buying plan [sheet row 60]

Numbers are kept, "[x]" means done, and "[sheet row N]" links a task to the Google Sheet row.
"""
import json
import os
import re
import sys
import urllib.request

LINE = re.compile(r"^\s*(\d+)\.\s*\[( |x|X)\]\s*(.+?)\s*$")
ROW = re.compile(r"\[sheet row (\d+)\]", re.I)


def parse(md: str) -> list[dict]:
    tasks, category = [], "General"
    for raw in md.splitlines():
        if raw.startswith("## "):
            category = raw[3:].strip()
            continue
        m = LINE.match(raw)
        if not m:
            continue
        text = m.group(3)
        row = ROW.search(text)
        tasks.append({
            "number": int(m.group(1)),
            "done": m.group(2).lower() == "x",
            "text": ROW.sub("", text).strip(),
            "category": category,
            "sheet_row": int(row.group(1)) if row else None,
        })
    return tasks


def call(url: str, token: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    base, token = os.environ["BOT_URL"].rstrip("/"), os.environ["FEED_TOKEN"]
    with open(sys.argv[1], encoding="utf-8") as f:
        tasks = parse(f.read())
    print(call(f"{base}/api/feed", token, {"tasks": tasks}))
    if "--notify" in sys.argv:
        print(call(f"{base}/api/notify", token, {}))


if __name__ == "__main__":
    main()
