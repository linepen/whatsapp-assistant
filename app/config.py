"""All settings come from environment variables, so no secret lives in the code."""
import os
from dataclasses import dataclass, field


def _get(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


@dataclass(frozen=True)
class Settings:
    anthropic_model: str = field(default_factory=lambda: _get("CLAUDE_MODEL", "claude-opus-5-5"))

    whatsapp_token: str = field(default_factory=lambda: _get("WHATSAPP_TOKEN"))
    phone_number_id: str = field(default_factory=lambda: _get("WHATSAPP_PHONE_NUMBER_ID"))
    app_secret: str = field(default_factory=lambda: _get("WHATSAPP_APP_SECRET"))
    verify_token: str = field(default_factory=lambda: _get("WHATSAPP_VERIFY_TOKEN"))
    graph_version: str = field(default_factory=lambda: _get("GRAPH_API_VERSION", "v26.0"))
    template_name: str = field(default_factory=lambda: _get("WHATSAPP_TEMPLATE_NAME", "task_update"))
    template_lang: str = field(default_factory=lambda: _get("WHATSAPP_TEMPLATE_LANG", "en"))

    owner_number: str = field(
        default_factory=lambda: "".join(c for c in _get("OWNER_NUMBER") if c.isdigit())
    )
    feed_token: str = field(default_factory=lambda: _get("FEED_TOKEN"))

    timezone: str = field(default_factory=lambda: _get("TIMEZONE", "Asia/Dhaka"))
    work_days: str = field(default_factory=lambda: _get("WORK_DAYS", "sun,mon,tue,wed,thu"))
    work_start_hour: int = field(default_factory=lambda: int(_get("WORK_START_HOUR", "9")))
    work_end_hour: int = field(default_factory=lambda: int(_get("WORK_END_HOUR", "18")))

    database_path: str = field(default_factory=lambda: _get("DATABASE_PATH", "assistant.db"))

    sheet_id: str = field(default_factory=lambda: _get("SHEET_ID"))
    sheet_tab: str = field(default_factory=lambda: _get("SHEET_TAB"))
    google_sa_json: str = field(default_factory=lambda: _get("GOOGLE_SERVICE_ACCOUNT_JSON"))

    @property
    def sheet_enabled(self) -> bool:
        return bool(self.sheet_id and self.google_sa_json)


settings = Settings()
