"""Web server: WhatsApp webhook, feed API for the hourly check, and the update scheduler."""
from __future__ import annotations

import hmac
import logging
import re
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from . import persona
from .config import Settings, settings as default_settings
from .reminders import Reminders, parse_reminder
from .store import Store
from .tasks import HELP_TEXT, TaskService, quick_command

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("bot")

WINDOW = timedelta(hours=23, minutes=30)  # WhatsApp allows free-form messages 24h after the user's last message


class Bot:
    """Everything the routes and the scheduler share. Built once per process."""

    def __init__(self, cfg: Settings, store: Store, wa: Any, agent: Any, svc: TaskService):
        self.cfg, self.store, self.wa, self.agent, self.svc = cfg, store, wa, agent, svc
        self.reminders = Reminders(store)
        self.voice = persona.Voice(store, svc.today)
        if hasattr(agent, "voice"):
            agent.voice = self.voice

    # ---------- sending ----------
    def window_open(self) -> bool:
        last = self.store.get("last_inbound_at")
        return bool(last) and self.svc.now() - datetime.fromisoformat(last) < WINDOW

    def send(self, text: str, task_number: int | None = None) -> None:
        """Send one message now. Task messages get Done / Snooze buttons and are remembered
        (so a swipe-reply "done" also works)."""
        if task_number is not None:
            day = self.svc.today()
            wamid = self.wa.send_buttons(self.cfg.owner_number, text, [
                (f"done:{day}:{task_number}", "✅ Done"),
                (f"snooze:{day}:{task_number}", "⏰ Snooze 1h"),
            ])
        else:
            wamid = self.wa.send_text(self.cfg.owner_number, text)
        self.store.log_chat("assistant", text, self.svc.now())
        if wamid and task_number is not None:
            links = self.store.get("msg_task", {}) or {}
            links[wamid] = {"day": self.svc.today(), "number": task_number}
            if len(links) > 400:  # keep the newest only
                links = dict(list(links.items())[-300:])
            self.store.set("msg_task", links)

    def deliver_many(self, items: list[dict[str, Any]], teaser: str) -> str:
        """items: [{"text": ..., "task": number|None}]. Sends them if the 24h window is open;
        otherwise sends the approved template and holds them until Rifat replies."""
        if self.window_open():
            for it in items:
                self.send(it["text"], it.get("task"))
            return "text"
        self.store.set("held_messages", items)
        self.wa.send_template(self.cfg.owner_number, self.cfg.template_name, self.cfg.template_lang, [teaser])
        return "template"

    def deliver(self, text: str, teaser: str) -> str:
        return self.deliver_many([{"text": text}], teaser)

    def release_held(self) -> bool:
        held = self.store.get("held_messages") or []
        legacy = self.store.get("held_message")
        if legacy:
            held = [{"text": legacy}] + held
            self.store.set("held_message", None)
        if not held:
            return False
        self.store.set("held_messages", [])
        for it in held:
            self.send(it["text"], it.get("task"))
        return True

    # ---------- scheduled updates ----------
    def scheduled_update(self, force_full: bool = False, final: bool = False) -> str:
        """Hourly: one header, then one message per pending task. `final` = 5:45 PM wrap-up."""
        now = self.svc.now()
        tasks = self.svc.list_tasks()
        pending = [t for t in tasks if not t["done"]]

        # Did Rifat answer since the last update? If not, the owl gets louder.
        last_update, last_in = self.store.get("last_update_at"), self.store.get("last_inbound_at")
        ignored = int(self.store.get("ignored_updates", 0) or 0)
        if last_update:
            ignored = ignored + 1 if (not last_in or last_in < last_update) else 0
        self.store.set("ignored_updates", ignored)

        if not pending:
            if self.store.get("all_clear_day") == self.svc.today() and not (force_full or final):
                return "nothing pending"
            self.store.set("all_clear_day", self.svc.today())
            items = [{"text": self.voice.say("all_clear")}]
            teaser = "nothing pending"
        else:
            head = persona.header(self.voice, len(pending), ignored)
            if final:
                head = "🏁 *last check before you leave, Rifat*\n" + head
            items = [{"text": head}]
            items += [{"text": persona.task_card(self.voice, t), "task": t["number"]} for t in pending]
            teaser = f"{len(pending)} pending tasks"
        how = self.deliver_many(items, teaser)
        self.store.mark_announced([t["id"] for t in tasks])
        self.store.set("last_update_at", now.isoformat())
        return f"sent ({how}, {len(pending)} tasks)"

    def send_due_reminders(self) -> int:
        due = self.reminders.pop_due(self.svc.now())
        for r in due:
            self.deliver(self.voice.say("remind_fire", text=r["text"]), "a reminder you asked for")
        return len(due)

    # ---------- incoming ----------
    def reminder_command(self, text: str) -> str | None:
        low = text.strip().lower()
        if low in ("reminders", "my reminders", "list reminders"):
            items = self.reminders.all()
            if not items:
                return "no reminders. you're on your own, Rifat 🙄"
            lines = ["your reminders (you're welcome) ⏰"]
            for r in items:
                lines.append(f"{r['id']}. {datetime.fromisoformat(r['when']).strftime('%a %d %b, %I:%M %p')} · {r['text']}")
            lines.append("_cancel reminder 2_ to drop one")
            return "\n".join(lines)
        m = re.match(r"^\s*(cancel|delete|remove)\s+reminder\s+(\d+)\s*$", text, re.I)
        if m:
            ok = self.reminders.cancel(int(m.group(2)))
            return "gone. like your motivation 💀" if ok else "no reminder with that number 🙄 send *reminders*"
        parsed = parse_reminder(text, self.svc.now())
        if parsed is None:
            return None
        if parsed["when"] is None:
            return ("remind you WHEN, Rifat 🙄 try: *remind me at 5pm to " + parsed["what"] + "*")
        r = self.reminders.add(parsed["when"], parsed["what"])
        return self.voice.say("remind_set", when=parsed["when"].strftime("%a %d %b, %I:%M %p"), text=r["text"])

    def handle_incoming(self, msg: dict[str, Any]) -> None:
        now = self.svc.now()
        if not msg.get("id") or not self.store.first_time_seen(msg["id"], now):
            return
        if msg["from"] != self.cfg.owner_number:
            log.info("Ignoring message from a number that is not the owner")
            return
        self.store.set("last_inbound_at", now.isoformat())
        self.store.set("ignored_updates", 0)
        self.wa.mark_read(msg["id"])

        released = self.release_held()

        text = (msg.get("text") or "").strip()
        if not text:
            self.send("i only read text, Rifat. i'm not your photo album 🙄")
            return
        if released and text.lower() in {"ok", "okay", "show", "list", "yes", "see", "view", "👍"}:
            return  # they were just opening the held update

        # Tapped a button under a task message
        bid = msg.get("button_id") or ""
        if bid.startswith(("done:", "snooze:")):
            action, day, num = bid.split(":", 2)
            if day != self.svc.today():
                self.send("that button's from another day, Rifat 🙄 send *list*")
                return
            if action == "done":
                text = f"done {num}"
            else:
                t = self.store.get_task(day, int(num))
                when = now + timedelta(hours=1)
                self.reminders.add(when, f"task {num}: {t['text'] if t else ''}")
                self.send(self.voice.say("snoozed", n=num, when=when.strftime("%I:%M %p").lstrip("0")))
                return

        # Swipe-reply "done" on a task message
        link = (self.store.get("msg_task", {}) or {}).get(msg.get("reply_to") or "")
        if link and link["day"] == self.svc.today() and re.match(r"^\s*(done|undo|reopen)\W*\s*$|^\s*(✅|✔️|👍)\s*$", text, re.I):
            verb = "undo" if text.lower().startswith(("undo", "reopen")) else "done"
            text = f"{verb} {link['number']}"

        recent = self.store.recent_chat()
        self.store.log_chat("user", text, now)
        try:
            answer = (quick_command(self.svc, text, self.voice) or self.reminder_command(text)
                      or self.agent.reply(text, recent))
        except Exception:
            log.exception("Failed to answer")
            answer = self.voice.say("error")
        self.send(answer)


def build_bot(cfg: Settings) -> Bot:
    from .agent import Agent
    from .whatsapp import WhatsAppClient

    store = Store(cfg.database_path)
    sheet = None
    if cfg.sheet_enabled:
        try:
            from .sheet import SheetClient

            sheet = SheetClient(cfg.sheet_id, cfg.google_sa_json, cfg.sheet_tab)
        except Exception:
            log.exception("Google Sheet not available; continuing without it")
    svc = TaskService(store, cfg.timezone, sheet)
    wa = WhatsAppClient(cfg.whatsapp_token, cfg.phone_number_id, cfg.graph_version)
    if os.environ.get("ANTHROPIC_API_KEY"):
        agent: Any = Agent(svc, cfg.anthropic_model)
    elif os.environ.get("GEMINI_API_KEY"):
        from .gemini import GeminiAgent

        fallbacks = os.environ.get("GEMINI_FALLBACKS", "gemini-flash-latest,gemini-flash-lite-latest").split(",")
        agent = GeminiAgent(svc, os.environ["GEMINI_API_KEY"], os.environ.get("GEMINI_MODEL", "gemini-3.8-flash"),
                            fallbacks=[m.strip() for m in fallbacks])
        log.info("Using Gemini (%s) for plain-language chat", agent.model)
    else:
        log.warning("No AI key set (ANTHROPIC_API_KEY or GEMINI_API_KEY): plain-language chat is off")
        agent = CommandsOnly()
    return Bot(cfg, store, wa, agent, svc)


class CommandsOnly:
    """Stand-in brain when no Claude API key is set: points the user to the fixed commands."""

    voice: Any = None

    def reply(self, text: str, recent: list[dict[str, Any]] | None = None) -> str:
        voice = self.voice or persona.Voice()
        return voice.say("unknown") + "\n\n" + HELP_TEXT


def start_scheduler(bot: Bot):
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger

    cfg = bot.cfg
    sched = BackgroundScheduler(timezone=cfg.timezone)

    def job():
        try:
            log.info("Scheduled update: %s", bot.scheduled_update())
        except Exception:
            log.exception("Scheduled update failed")

    def final_job():
        try:
            log.info("Final update: %s", bot.scheduled_update(final=True))
        except Exception:
            log.exception("Final update failed")

    # Hourly 9:00..17:00, then the last check of the day at 17:45 (no 18:00 send).
    sched.add_job(
        job,
        CronTrigger(day_of_week=cfg.work_days, hour=f"{cfg.work_start_hour}-{cfg.work_end_hour - 1}",
                    minute=0, timezone=cfg.timezone),
        id="hourly-update", max_instances=1, coalesce=True, misfire_grace_time=900,
    )
    sched.add_job(
        final_job,
        CronTrigger(day_of_week=cfg.work_days, hour=cfg.work_end_hour - 1, minute=45, timezone=cfg.timezone),
        id="final-update", max_instances=1, coalesce=True, misfire_grace_time=900,
    )
    def reminder_job():
        try:
            n = bot.send_due_reminders()
            if n:
                log.info("Sent %d reminder(s)", n)
        except Exception:
            log.exception("Reminder check failed")

    sched.add_job(reminder_job, "interval", minutes=1, id="reminders", max_instances=1, coalesce=True)
    sched.start()
    return sched


def create_app(bot: Bot | None = None, with_scheduler: bool = True) -> FastAPI:
    state: dict[str, Any] = {"bot": bot}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if state["bot"] is None:
            state["bot"] = build_bot(default_settings)
        sched = start_scheduler(state["bot"]) if with_scheduler else None
        yield
        if sched:
            sched.shutdown(wait=False)

    app = FastAPI(title="WhatsApp work assistant", lifespan=lifespan)

    def B() -> Bot:
        return state["bot"]

    def require_feed_token(authorization: str | None) -> None:
        token = B().cfg.feed_token
        given = (authorization or "").removeprefix("Bearer ").strip()
        if not token or not hmac.compare_digest(given, token):
            raise HTTPException(status_code=401, detail="bad token")

    @app.get("/health")
    def health():
        return {"ok": True}

    # Meta calls this once when you save the webhook URL.
    @app.get("/webhook")
    def verify(
        mode: str = Query("", alias="hub.mode"),
        token: str = Query("", alias="hub.verify_token"),
        challenge: str = Query("", alias="hub.challenge"),
    ):
        expected = B().cfg.verify_token
        if mode == "subscribe" and expected and hmac.compare_digest(token, expected):
            return PlainTextResponse(challenge)
        raise HTTPException(status_code=403, detail="verification failed")

    # Meta posts every incoming message here.
    @app.post("/webhook")
    async def webhook(request: Request, background: BackgroundTasks,
                      x_hub_signature_256: str | None = Header(default=None)):
        from .whatsapp import extract_messages, verify_signature

        body = await request.body()
        if not verify_signature(B().cfg.app_secret, body, x_hub_signature_256):
            raise HTTPException(status_code=401, detail="bad signature")
        for msg in extract_messages(await request.json()):
            background.add_task(B().handle_incoming, msg)
        return {"ok": True}  # answer Meta fast; the reply is sent in the background

    # ---------- feed API for the hourly email/WhatsApp check ----------
    @app.post("/api/feed")
    async def feed(request: Request, authorization: str | None = Header(default=None)):
        require_feed_token(authorization)
        data = await request.json()
        result = B().svc.sync_from_feed(data.get("tasks", []), data.get("date"))
        return {"ok": True, **result}

    @app.get("/api/tasks")
    def get_tasks(authorization: str | None = Header(default=None)):
        require_feed_token(authorization)
        return {"date": B().svc.today(), "tasks": B().svc.list_tasks()}

    @app.post("/api/notify")
    def notify(full: bool = False, final: bool = False, authorization: str | None = Header(default=None)):
        require_feed_token(authorization)
        return {"result": B().scheduled_update(force_full=full, final=final)}

    @app.post("/api/ask")
    def ask(q: str, authorization: str | None = Header(default=None)):
        """Test the AI brain without sending anything on WhatsApp. Note: tools can change tasks."""
        require_feed_token(authorization)
        try:
            return {"answer": B().agent.reply(q, [])}
        except Exception as exc:
            detail = getattr(getattr(exc, "response", None), "text", str(exc))
            return {"error": detail[:800]}

    @app.post("/api/hello")
    def hello(authorization: str | None = Header(default=None)):
        """Send Meta's pre-approved hello_world template to the owner.

        Opens the chat on the owner's phone (useful for a new test number).
        """
        require_feed_token(authorization)
        bot = B()
        try:
            bot.wa.send_template(bot.cfg.owner_number, "hello_world", "en_US", [])
        except Exception as exc:  # report Meta's error to the caller
            detail = getattr(getattr(exc, "response", None), "text", str(exc))
            return {"ok": False, "error": detail[:500]}
        return {"ok": True}

    @app.post("/api/subscribe")
    def subscribe(waba_id: str, authorization: str | None = Header(default=None)):
        """Subscribe this app to a WhatsApp Business Account's webhooks."""
        require_feed_token(authorization)
        import httpx
        cfg = B().cfg
        base = f"https://graph.facebook.com/{cfg.graph_version}/{waba_id}/subscribed_apps"
        headers = {"Authorization": f"Bearer {cfg.whatsapp_token}"}
        post = httpx.post(base, headers=headers, timeout=30)
        get = httpx.get(base, headers=headers, timeout=30)
        return {"post": post.text[:500], "get": get.text[:1000]}

    return app


app = create_app()
