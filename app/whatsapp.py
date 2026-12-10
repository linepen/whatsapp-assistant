"""Thin client for the WhatsApp Business Cloud API (Meta Graph API)."""
from __future__ import annotations

import hashlib
import hmac
import logging
from typing import Any

import httpx

log = logging.getLogger("whatsapp")

MAX_TEXT = 4000  # WhatsApp allows 4096 characters per text message


def verify_signature(app_secret: str, body: bytes, header: str | None) -> bool:
    """Check Meta's X-Hub-Signature-256 so only Meta can post to the webhook."""
    if not app_secret or not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.split("=", 1)[1])


def extract_messages(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Pull incoming messages out of a webhook payload (ignores delivery/read statuses)."""
    out = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            for msg in value.get("messages", []) or []:
                kind = msg.get("type")
                text, button_id = "", None
                if kind == "text":
                    text = msg.get("text", {}).get("body", "")
                elif kind == "button":
                    text = msg.get("button", {}).get("text", "")
                elif kind == "interactive":
                    inter = msg.get("interactive", {})
                    reply = inter.get("button_reply") or inter.get("list_reply") or {}
                    text, button_id = reply.get("title", ""), reply.get("id")
                out.append({"id": msg.get("id"), "from": msg.get("from", ""), "type": kind, "text": text,
                            "reply_to": (msg.get("context") or {}).get("id"), "button_id": button_id})
    return out


def split_text(text: str, limit: int = MAX_TEXT) -> list[str]:
    chunks, cur = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if len(cur) + len(line) + 1 > limit:
            chunks.append(cur)
            cur = line
        else:
            cur = f"{cur}\n{line}" if cur else line
    if cur:
        chunks.append(cur)
    return chunks or [""]


class WhatsAppClient:
    def __init__(self, token: str, phone_number_id: str, graph_version: str = "v26.0"):
        self.token = token
        self.url = f"https://graph.facebook.com/{graph_version}/{phone_number_id}/messages"

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        r = httpx.post(self.url, json=body, headers={"Authorization": f"Bearer {self.token}"}, timeout=30)
        if r.status_code >= 400:
            log.error("WhatsApp send failed %s: %s", r.status_code, r.text[:500])
            r.raise_for_status()
        return r.json()

    def send_text(self, to: str, text: str) -> str | None:
        """Send text (split if long). Returns the WhatsApp id of the last message sent."""
        last = None
        for chunk in split_text(text):
            res = self._post({
                "messaging_product": "whatsapp",
                "to": to,
                "type": "text",
                "text": {"body": chunk, "preview_url": False},
            })
            last = ((res or {}).get("messages") or [{}])[0].get("id")
        return last

    def send_buttons(self, to: str, body: str, buttons: list[tuple[str, str]]) -> str | None:
        """Text with up to 3 quick-reply buttons [(id, title<=20 chars)]."""
        res = self._post({
            "messaging_product": "whatsapp",
            "to": to,
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": body[:1024]},
                "action": {"buttons": [{"type": "reply", "reply": {"id": i, "title": t[:20]}} for i, t in buttons[:3]]},
            },
        })
        return ((res or {}).get("messages") or [{}])[0].get("id")

    def send_template(self, to: str, name: str, lang: str, params: list[str]) -> None:
        body: dict[str, Any] = {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "template",
            "template": {"name": name, "language": {"code": lang}},
        }
        if params:
            body["template"]["components"] = [{
                "type": "body",
                "parameters": [{"type": "text", "text": p} for p in params],
            }]
        self._post(body)

    def mark_read(self, message_id: str) -> None:
        try:
            self._post({"messaging_product": "whatsapp", "status": "read", "message_id": message_id})
        except Exception:  # cosmetic only
            pass
