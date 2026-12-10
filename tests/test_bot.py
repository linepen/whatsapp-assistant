import hashlib
import hmac
import json
from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app.agent import Agent
from app.config import Settings
from app.main import Bot, create_app
from app.store import Store
from app.tasks import TaskService, quick_command
from app.whatsapp import extract_messages, split_text, verify_signature

TZ = ZoneInfo("Asia/Dhaka")
OWNER = "8801711111111"


class Clock:
    def __init__(self, dt):
        self.dt = dt

    def __call__(self):
        return self.dt


class FakeWA:
    def __init__(self):
        self.sent, self.templates, self.buttons = [], [], []

    def send_text(self, to, text):
        self.sent.append((to, text))
        return f"wamid.{len(self.sent)}"

    def send_buttons(self, to, body, buttons):
        self.sent.append((to, body))
        self.buttons.append(buttons)
        return f"wamid.{len(self.sent)}"

    def send_template(self, to, name, lang, params):
        self.templates.append((to, name, params))

    def mark_read(self, _id):
        pass


class FakeSheet:
    def __init__(self):
        self.done_rows = []

    def mark_done(self, row):
        self.done_rows.append(row)

    def open_items(self):
        return [{"row": 98, "todo": "ecom ops timeline", "status": ""}]


def make(env=None, when=datetime(2026, 12, 9, 10, 0, tzinfo=TZ)):
    clock = Clock(when)
    store = Store(":memory:")
    sheet = FakeSheet()
    svc = TaskService(store, "Asia/Dhaka", sheet, clock=clock)
    cfg = Settings(owner_number=OWNER, feed_token="feedtok", app_secret="secret", verify_token="vt", **(env or {}))
    agent = SimpleNamespace(reply=lambda text, recent: f"claude:{text}")
    wa = FakeWA()
    return Bot(cfg, store, wa, agent, svc), clock, sheet


def test_quick_commands_add_done_undo_list():
    bot, _, _ = make()
    svc = bot.svc
    assert "*1*" in quick_command(svc, "add: Approve Pandamart deals")
    quick_command(svc, "Add - Call Shihab")
    out = quick_command(svc, "done 1, 3")
    assert "1" in out and "3" in out and "~1. Approve" in out
    assert "~1. Approve Pandamart deals~" in quick_command(svc, "list")
    assert "1" in quick_command(svc, "undo 1")
    assert quick_command(svc, "what should I do first?") is None


def test_done_updates_sheet_row():
    bot, _, sheet = make()
    bot.svc.sync_from_feed([{"text": "ecom ops timeline", "category": "Daily Sync sheet", "sheet_row": 98}])
    quick_command(bot.svc, "done 1")
    assert sheet.done_rows == [98]


def test_feed_merge_keeps_numbers_and_done_moves_forward():
    bot, _, _ = make()
    svc = bot.svc
    r = svc.sync_from_feed([{"number": 4, "text": "Approve deals"}, {"text": "Reply Grey"}])
    assert r["added"] == 2
    assert [t["number"] for t in svc.list_tasks()] == [4, 5]
    quick_command(svc, "done 4")
    svc.sync_from_feed([{"number": 4, "text": "Approve deals (Shihab)", "done": False}])
    t = bot.store.get_task(svc.today(), 4)
    assert t["done"] == 1 and "Shihab" in t["text"]
    svc.sync_from_feed([{"number": 5, "text": "Reply Grey", "done": True}])
    msg, ids = svc.pending_changes()
    assert "Done:" in msg and "~5. Reply Grey~" in msg


def test_incoming_only_from_owner_and_dedup():
    bot, _, _ = make()
    bot.handle_incoming({"id": "w1", "from": "8800000", "text": "list"})
    assert bot.wa.sent == []
    bot.handle_incoming({"id": "w2", "from": OWNER, "text": "hello"})
    bot.handle_incoming({"id": "w2", "from": OWNER, "text": "hello"})
    assert bot.wa.sent == [(OWNER, "claude:hello")]


def test_scheduled_update_uses_template_when_window_closed_then_releases():
    bot, clock, _ = make(when=datetime(2026, 12, 9, 9, 0, tzinfo=TZ))
    bot.svc.sync_from_feed([{"text": "Approve deals"}, {"text": "Pay Daraz DMS"}])
    assert bot.scheduled_update() == "sent (template, 2 tasks)"
    assert bot.wa.templates[0][2] == ["2 pending tasks"]
    bot.handle_incoming({"id": "w3", "from": OWNER, "text": "ok"})
    texts = [t for _, t in bot.wa.sent]
    assert len(texts) == 3  # header + one card per task; "ok" just opened them
    assert "Approve deals" in texts[1] and bot.wa.buttons[0][0][0].startswith("done:")
    assert "Pay Daraz DMS" in texts[2]
    # Window open: next hour sends cards again, as text; done tasks are not resent
    quick_command(bot.svc, "done 1")
    clock.dt = datetime(2026, 12, 9, 11, 0, tzinfo=TZ)
    bot.wa.sent.clear()
    assert bot.scheduled_update() == "sent (text, 1 tasks)"
    assert len(bot.wa.sent) == 2 and "Pay Daraz DMS" in bot.wa.sent[1][1]


def test_nagging_grows_when_ignored_and_swipe_reply_done():
    bot, clock, _ = make(when=datetime(2026, 12, 9, 8, 55, tzinfo=TZ))
    bot.handle_incoming({"id": "w1", "from": OWNER, "text": "add: Approve deals"})
    clock.dt = datetime(2026, 12, 9, 9, 0, tzinfo=TZ)
    bot.scheduled_update()
    clock.dt = datetime(2026, 12, 9, 10, 0, tzinfo=TZ)
    bot.scheduled_update()
    clock.dt = datetime(2026, 12, 9, 11, 0, tzinfo=TZ)
    bot.scheduled_update()
    assert bot.store.get("ignored_updates") == 2
    assert "🦉" in bot.wa.sent[-2][1]  # header before the single task card
    # Swipe-reply "done" on the last task card
    card_id = f"wamid.{len(bot.wa.sent)}"
    bot.handle_incoming({"id": "w2", "from": OWNER, "text": "Done", "reply_to": card_id})
    assert bot.store.get_task(bot.svc.today(), 1)["done"] == 1
    assert bot.store.get("ignored_updates") == 0


def test_reminders_parse_store_and_fire():
    from app.reminders import parse_reminder
    now = datetime(2026, 12, 10, 16, 30, tzinfo=TZ)  # Thursday
    r = parse_reminder("remind me at 5pm to call Haresy", now)
    assert r["when"].hour == 17 and r["when"].day == 10 and r["what"] == "call Haresy"
    r = parse_reminder("remind me in 30 min to check mail", now)
    assert r["when"] == datetime(2026, 12, 10, 17, 0, tzinfo=TZ) and r["what"] == "check mail"
    r = parse_reminder("remind me to pay Daraz on saturday at 11am", now)
    assert r["when"] == datetime(2026, 12, 12, 11, 0, tzinfo=TZ) and r["what"] == "pay Daraz"
    r = parse_reminder("remind me tomorrow to buy milk", now)
    assert r["when"] == datetime(2026, 12, 11, 10, 0, tzinfo=TZ)
    assert parse_reminder("remind me to buy milk", now)["when"] is None
    assert parse_reminder("hello", now) is None

    bot, clock, _ = make(when=datetime(2026, 12, 11, 9, 0, tzinfo=TZ))  # Friday
    bot.handle_incoming({"id": "r1", "from": OWNER, "text": "remind me in 10 min to call mom"})
    assert "call mom" in bot.wa.sent[-1][1]
    clock.dt = datetime(2026, 12, 11, 9, 11, tzinfo=TZ)
    assert bot.send_due_reminders() == 1
    assert "⏰" in bot.wa.sent[-1][1] and "call mom" in bot.wa.sent[-1][1]
    assert bot.send_due_reminders() == 0


def test_new_day_carries_over_open_tasks():
    bot, clock, _ = make()
    quick_command(bot.svc, "add: A")
    quick_command(bot.svc, "add: B")
    quick_command(bot.svc, "done 1")
    clock.dt = datetime(2026, 12, 10, 9, 0, tzinfo=TZ)
    assert [t["text"] for t in bot.svc.list_tasks()] == ["B"]


def test_whatsapp_helpers():
    body = b'{"x":1}'
    sig = "sha256=" + hmac.new(b"s", body, hashlib.sha256).hexdigest()
    assert verify_signature("s", body, sig) and not verify_signature("s", body, "sha256=00")
    payload = {"entry": [{"changes": [{"value": {"messages": [
        {"id": "a", "from": "1", "type": "text", "text": {"body": "hi"}}]}}]}]}
    assert extract_messages(payload) == [{"id": "a", "from": "1", "type": "text", "text": "hi", "reply_to": None, "button_id": None}]
    assert all(len(c) <= 50 for c in split_text("x" * 120 + "\nshort", 50))


def test_http_routes():
    bot, _, _ = make()
    client = TestClient(create_app(bot, with_scheduler=False))
    with client:
        assert client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "vt",
                                              "hub.challenge": "42"}).text == "42"
        assert client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "no",
                                              "hub.challenge": "42"}).status_code == 403
        assert client.post("/api/feed", json={"tasks": []}).status_code == 401
        r = client.post("/api/feed", json={"tasks": [{"text": "Approve deals"}]},
                        headers={"Authorization": "Bearer feedtok"})
        assert r.json()["added"] == 1
        assert client.get("/api/tasks", headers={"Authorization": "Bearer feedtok"}).json()["tasks"][0]["number"] == 1
        payload = {"entry": [{"changes": [{"value": {"messages": [
            {"id": "z", "from": OWNER, "type": "text", "text": {"body": "done 1"}}]}}]}]}
        raw = json.dumps(payload).encode()
        sig = "sha256=" + hmac.new(b"secret", raw, hashlib.sha256).hexdigest()
        assert client.post("/webhook", content=raw, headers={"X-Hub-Signature-256": "sha256=bad"}).status_code == 401
        assert client.post("/webhook", content=raw, headers={"X-Hub-Signature-256": sig,
                                                             "Content-Type": "application/json"}).status_code == 200
    assert "~1. Approve deals~" in bot.wa.sent[-1][1]


def test_agent_tool_loop_with_fake_claude():
    bot, _, _ = make()
    quick_command(bot.svc, "add: Approve Pandamart deals")

    def block(**kw):
        return SimpleNamespace(**kw)

    responses = [
        SimpleNamespace(stop_reason="tool_use", content=[
            block(type="tool_use", id="t1", name="set_task_status", input={"numbers": [1], "done": True})]),
        SimpleNamespace(stop_reason="end_turn", content=[block(type="text", text="Marked 1 done.")]),
    ]
    calls = []

    def create(**kw):
        calls.append(kw)
        return responses[len(calls) - 1]

    fake = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    agent = Agent(bot.svc, "claude-opus-5-5", client=fake)
    assert agent.reply("I approved the Pandamart deals") == "Marked 1 done."
    assert bot.store.get_task(bot.svc.today(), 1)["done"] == 1
    assert calls[0]["fallbacks"] == "default" and calls[0]["model"] == "claude-opus-5-5"
    assert calls[1]["messages"][-1]["content"][0]["type"] == "tool_result"


def test_push_script_parses_daily_file():
    import importlib.util, pathlib
    spec = importlib.util.spec_from_file_location("push", pathlib.Path(__file__).parent.parent / "scripts/push_tasks.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    md = "## Meetings\n1. [x] Standup - done\n## Daily Sync sheet\n14. [ ] Check media plan [sheet row 60]\n"
    assert mod.parse(md) == [
        {"number": 1, "done": True, "text": "Standup - done", "category": "Meetings", "sheet_row": None},
        {"number": 14, "done": False, "text": "Check media plan", "category": "Daily Sync sheet", "sheet_row": 60},
    ]


def test_commands_only_brain():
    from app.main import CommandsOnly
    assert "list" in CommandsOnly().reply("what's urgent?")


def test_buttons_done_snooze_and_no_repeats():
    bot, clock, _ = make(when=datetime(2026, 12, 9, 9, 0, tzinfo=TZ))
    bot.handle_incoming({"id": "a", "from": OWNER, "text": "add: A"})
    bot.handle_incoming({"id": "b", "from": OWNER, "text": "add: B"})
    bot.handle_incoming({"id": "c", "from": OWNER, "text": "✅ Done", "button_id": "done:2026-12-09:1"})
    assert bot.store.get_task("2026-12-09", 1)["done"] == 1
    bot.handle_incoming({"id": "d", "from": OWNER, "text": "Snooze", "button_id": "snooze:2026-12-09:2"})
    assert bot.reminders.all()[0]["text"].startswith("task 2")
    seen = {bot.voice.say("done", n=1) for _ in range(40)}
    assert len(seen) == 40  # no repeats in a day


def test_final_update_label():
    bot, clock, _ = make(when=datetime(2026, 12, 9, 17, 45, tzinfo=TZ))
    bot.handle_incoming({"id": "a", "from": OWNER, "text": "add: A"})
    bot.scheduled_update(final=True)
    assert any("last check" in t for _, t in bot.wa.sent)


def test_gemini_tool_loop():
    from app.gemini import GeminiAgent
    bot, _, _ = make()
    quick_command(bot.svc, "add: Approve deals")
    calls = []

    class R:
        def __init__(self, d): self.d, self.status_code, self.text = d, 200, ""
        def json(self): return self.d

    def post(url, headers, json):
        calls.append(json)
        if len(calls) == 1:
            return R({"candidates": [{"content": {"role": "model", "parts": [
                {"functionCall": {"name": "set_task_status", "args": {"numbers": [1], "done": True}, "id": "x"},
                 "thoughtSignature": "sig"}]}}]})
        return R({"candidates": [{"content": {"parts": [{"text": "done, Rifat 🙄"}]}}]})

    g = GeminiAgent(bot.svc, "k", "m", http=SimpleNamespace(post=post))
    assert g.reply("i approved the deals") == "done, Rifat 🙄"
    assert bot.store.get_task(bot.svc.today(), 1)["done"] == 1
    assert calls[1]["contents"][1]["parts"][0]["thoughtSignature"] == "sig"
    assert calls[1]["contents"][2]["parts"][0]["functionResponse"]["id"] == "x"
