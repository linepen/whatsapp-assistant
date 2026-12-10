"""Web server: WhatsApp webhook, feed API for the hourly check, and the update scheduler."""
from __future__ import annotations

import hmac
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from .config import Settings, settings as default_settings
from .store import Store
from .tasks import HELP_TEXT, TaskService, quick_command

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("bot")

WINDOW = timedelta(hours=23, minutes=30)  # WhatsApp allows free-form messages 24h after the user's last message


class Bot:
    """Everything the routes and the scheduler share. Built once per process."""

    def __init__(self, cfg: Settings, store: Store, wa: Any, agent: Any, svc: TaskService):
        self.cfg, self.store, self.wa, self.agent, self.svc = cfg, store, wa, agent, svc

    # ---------- sending ----------
    def window_open(self) -> bool:
        last = self.store.get("last_inbound_at")
        return bool(last) and self.svc.now() - datetime.fromisoformat(last) < WINDOW

    def deliver(self, text: str, teaser: str) -> str:
        """Send text if the 24h window is open; otherwise send the approved template and hold the text."""
        to = self.cfg.owner_number
        if self.window_open():
            self.wa.send_text(to, text)
            self.store.log_chat("assistant", text, self.svc.now())
            return "text"
        self.store.set("held_message", text)
        self.wa.send_template(to, self.cfg.template_name, self.cfg.template_lang, [teaser])
        return "template"

    # ---------- scheduled updates ----------
    def scheduled_update(self, force_full: bool = False) -> str:
        now = self.svc.now()
        full = force_full or now.hour in (self.cfg.work_start_hour, self.cfg.work_end_hour)
        tasks = self.svc.list_tasks()
        open_n = sum(1 for t in tasks if not t["done"])
        if full:
            title = "*Good morning. Today's tasks*" if now.hour < 12 else "*End of day. Today's tasks*"
            text = self.svc.full_list_text(title)
            ids = [t["id"] for t in tasks]
            teaser = f"{open_n} open tasks"
        else:
            text, ids = self.svc.pending_changes()
            if not text:
                return "no change"
            new_n = sum(1 for t in tasks if t["id"] in ids and not t["done"])
            teaser = f"{new_n} new, {open_n} open tasks"
        how = self.deliver(text, teaser)
        self.store.mark_announced(ids)
        return f"sent ({how})"

    # ---------- incoming ----------
    def handle_incoming(self, msg: dict[str, Any]) -> None:
        now = self.svc.now()
        if not msg.get("id") or not self.store.first_time_seen(msg["id"], now):
            return
        if msg["from"] != self.cfg.owner_number:
            log.info("Ignoring message from a number that is not the owner")
            return
        self.store.set("last_inbound_at", now.isoformat())
        self.wa.mark_read(msg["id"])

        held = self.store.get("held_message")
        if held:
            self.store.set("held_message", None)
            self.wa.send_text(msg["from"], held)
            self.store.log_chat("assistant", held, now)

        text = (msg.get("text") or "").strip()
        if not text:
            self.wa.send_text(msg["from"], "I can only read text messages for now.")
            return
        if held and text.lower() in {"ok", "show", "list", "yes", "see", "view", "👍"}:
            return  # they were just opening the held update

        recent = self.store.recent_chat()
        self.store.log_chat("user", text, now)
        try:
            answer = quick_command(self.svc, text) or self.agent.reply(text, recent)
        except Exception:
            log.exception("Failed to answer")
            answer = "Sorry, something went wrong on my side. Please try again in a minute."
        self.wa.send_text(msg["from"], answer)
        self.store.log_chat("assistant", answer, self.svc.now())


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
    else:
        log.warning("ANTHROPIC_API_KEY not set: plain-language chat is off, commands still work")
        agent = CommandsOnly()
    return Bot(cfg, store, wa, agent, svc)


class CommandsOnly:
    """Stand-in brain when no Claude API key is set: points the user to the fixed commands."""

    def reply(self, text: str, recent: list[dict[str, Any]] | None = None) -> str:
        return "I can't answer free-form questions yet (no AI key set up).\n\n" + HELP_TEXT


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

    sched.add_job(
        job,
        CronTrigger(day_of_week=cfg.work_days, hour=f"{cfg.work_start_hour}-{cfg.work_end_hour}",
                    minute=0, timezone=cfg.timezone),
        id="hourly-update", max_instances=1, coalesce=True, misfire_grace_time=900,
    )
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
    def notify(full: bool = False, authorization: str | None = Header(default=None)):
        require_feed_token(authorization)
        return {"result": B().scheduled_update(force_full=full)}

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
