"""Google Gemini brain (free tier): same tools and persona as the Claude brain, via the REST API."""
from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from .agent import SYSTEM_PROMPT, TOOLS, Agent
from .tasks import TaskService

log = logging.getLogger("gemini")
BASE = "https://generativelanguage.googleapis.com/v1beta/models"


def _schema(s: Any) -> Any:
    """Anthropic JSON schema -> Gemini schema (drop keys Gemini doesn't accept)."""
    if isinstance(s, dict):
        return {k: _schema(v) for k, v in s.items() if k not in ("additionalProperties", "strict")}
    if isinstance(s, list):
        return [_schema(x) for x in s]
    return s


FUNCTIONS = [{"name": t["name"], "description": t["description"], "parameters": _schema(t["input_schema"])}
             for t in TOOLS]


class GeminiAgent:
    def __init__(self, svc: TaskService, api_key: str, model: str, http: Any = None,
                 fallbacks: list[str] | None = None):
        self.svc, self.api_key, self.model = svc, api_key, model
        self.models = [model] + [m for m in (fallbacks or []) if m and m != model]
        self.http = http or httpx.Client(timeout=45)
        self.cooldown: dict[str, float] = {}  # model -> time it may be tried again

    run_tool = Agent.run_tool
    build_user_turn = Agent.build_user_turn

    def _call(self, contents: list[dict[str, Any]]) -> dict[str, Any]:
        """Try each model in turn when one is overloaded or rate-limited (free tier)."""
        import time
        last: Exception | None = None
        now = time.time()
        ready = [m for m in self.models if self.cooldown.get(m, 0) <= now]
        for model in ready or self.models:
            try:
                return self._call_one(model, contents)
            except httpx.HTTPStatusError as e:
                last = e
                if e.response.status_code not in (429, 500, 503, 504):
                    raise
                self.cooldown[model] = time.time() + 600  # skip a busy model for 10 minutes
            except httpx.TimeoutException as e:
                last = e
                self.cooldown[model] = time.time() + 600
        assert last is not None
        raise last

    def _call_one(self, model: str, contents: list[dict[str, Any]]) -> dict[str, Any]:
        r = self.http.post(
            f"{BASE}/{model}:generateContent",
            headers={"x-goog-api-key": self.api_key, "Content-Type": "application/json"},
            json={
                "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
                "contents": contents,
                "tools": [{"functionDeclarations": FUNCTIONS}],
            },
        )
        if r.status_code >= 400:
            log.error("Gemini %s error %s: %s", model, r.status_code, r.text[:300])
            r.raise_for_status()
        return r.json()

    def reply(self, text: str, recent: list[dict[str, Any]] | None = None, max_rounds: int = 8) -> str:
        contents: list[dict[str, Any]] = [
            {"role": "user", "parts": [{"text": self.build_user_turn(text, recent or [])}]}]
        for _ in range(max_rounds):
            data = self._call(contents)
            cand = (data.get("candidates") or [{}])[0]
            content = cand.get("content") or {}
            parts = content.get("parts") or []
            calls = [p["functionCall"] for p in parts if "functionCall" in p]
            if not calls:
                out = "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                return out or "ugh, my brain blanked. try again 🙄"
            contents.append({"role": "model", "parts": parts})  # keep parts whole: thought signatures
            responses = []
            for fc in calls:
                try:
                    result = json.loads(self.run_tool(fc["name"], fc.get("args") or {}))
                except Exception as e:  # report tool errors back to the model
                    result = {"error": str(e)}
                fr: dict[str, Any] = {"name": fc["name"], "response": {"result": result}}
                if fc.get("id"):
                    fr["id"] = fc["id"]
                responses.append({"functionResponse": fr})
            contents.append({"role": "user", "parts": responses})
        return "ok i got lost in my own thoughts. ask again? 😮‍💨"
