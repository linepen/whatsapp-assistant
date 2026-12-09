"""Optional: read and update the "Daily Sync" Google Sheet (Date | To-do | Status | Remarks).

Works through a Google service account. Share the sheet with the service account's
email (as Editor) and set SHEET_ID + GOOGLE_SERVICE_ACCOUNT_JSON. Only column C
(Status) of a single row is ever written.
"""
from __future__ import annotations

import json
from typing import Any


class SheetClient:
    STATUS_COL = 3  # column C

    def __init__(self, sheet_id: str, sa_json: str, tab: str = ""):
        import gspread  # imported lazily so the bot runs without Google libraries configured

        creds = json.loads(sa_json)
        gc = gspread.service_account_from_dict(creds)
        book = gc.open_by_key(sheet_id)
        self.ws = book.worksheet(tab) if tab else book.sheet1

    def open_items(self, limit: int = 60) -> list[dict[str, Any]]:
        rows = self.ws.get_all_values()
        out = []
        for i, row in enumerate(rows, start=1):
            if i == 1:
                continue  # header
            row = (row + ["", "", "", ""])[:4]
            date, todo, status, remarks = row
            if todo.strip() and status.strip().lower() != "done":
                out.append({"row": i, "date": date, "todo": todo, "status": status, "remarks": remarks})
        return out[-limit:]

    def mark_done(self, row: int) -> None:
        if row < 2:
            raise ValueError("refusing to touch the header row")
        self.ws.update_cell(row, self.STATUS_COL, "Done")
