# Setup guide (no coding needed)

This takes about an hour, most of it waiting for Meta. Do the steps in order.
You will collect seven values along the way. Keep them in a private note, and paste
them only into Railway's **Variables** screen (step 6). Never send them in chat or email.

| Value | Where it comes from |
|---|---|
| `ANTHROPIC_API_KEY` | Step 1 |
| `WHATSAPP_PHONE_NUMBER_ID` | Step 3 |
| `WHATSAPP_TOKEN` | Step 5 |
| `WHATSAPP_APP_SECRET` | Step 5 |
| `WHATSAPP_VERIFY_TOKEN` | You make it up (step 6) |
| `FEED_TOKEN` | You make it up (step 6) |
| `OWNER_NUMBER` | Your main WhatsApp number, digits only, e.g. `8801712345678` |

---

## 1. Claude API key

Your claude.ai plan does not cover the API, so this is a separate account.

1. Go to https://platform.claude.com and sign in (or sign up).
2. **Billing**: add a card and buy a small amount of credit, for example $10.
3. **API keys** > **Create key**, name it `whatsapp-bot`. Copy it once into your private note.

## 2. Meta business portfolio and app

1. Go to https://business.facebook.com and create a business portfolio (if ACI's own isn't
   the one you want to use, create a personal one in your name).
2. Go to https://developers.facebook.com > **My Apps** > **Create app**.
3. Pick the use case **Connect with customers through WhatsApp**, give the app a name such as
   `My Work Assistant`, and link it to the business portfolio from step 2.
4. Open the app > **WhatsApp** > **API Setup**. Meta gives you a free **test number**.

### Try it first with the test number (recommended)

You can run everything below with the test number before touching your second SIM:
in **API Setup**, under "To", add your **main** WhatsApp number as a recipient and confirm the code
WhatsApp sends you. Use the test number's **Phone number ID** in step 6. When the bot works,
come back and do step 3 to switch to your own number.

## 3. Move +880 1347-556124 to the bot

> Important: a number can be on the WhatsApp phone app **or** the Cloud API, not both.
> Moving it deletes that WhatsApp account on the phone. Back up anything you need from it first.

1. On the phone that has +8801347556124: WhatsApp > **Settings** > **Account** >
   **Delete my account**. (If it is a WhatsApp Business app account, same place.)
2. Keep the SIM in a phone that can receive SMS or calls.
3. In the Meta app: **WhatsApp** > **API Setup** > **Add phone number**. Enter a display name
   (for example "Rifat's Assistant"), category "Other", then the number, and verify with the SMS
   or voice code.
4. After it's added, copy its **Phone number ID** (a long number, not the phone number).
5. The display name goes through a short Meta review. You can test while it is pending.
6. In **WhatsApp Manager** > **Payment settings**, add a payment method. Scheduled updates sent when
   you haven't messaged the bot in 24 hours use a template message, which Meta charges a small
   per-message fee for. Replies inside the 24-hour window are free.

## 4. The update template

WhatsApp only lets a bot start a conversation with a pre-approved template. The bot uses one,
only when you haven't written to it in the last 24 hours (for example the 9 AM update).

1. **WhatsApp Manager** > **Message templates** > **Create template**.
2. Category **Utility**. Name `task_update`. Language **English** (`en`).
3. Body:
   `Your task update is ready: {{1}}. Reply OK to see it.`
   Sample for `{{1}}`: `3 new, 8 open tasks`
4. Optional: add a **Quick reply** button with the text `OK`.
5. Submit. Approval usually takes minutes.

When you reply OK, the bot sends the full update.

## 5. Permanent access token and app secret

The token on the API Setup page expires in 24 hours, so make a permanent one:

1. https://business.facebook.com > **Settings** > **Users** > **System users** > **Add**.
   Name `whatsapp-bot`, role **Admin**.
2. **Assign assets**: your app (Full control) and your WhatsApp account (Full control).
3. **Generate token**: choose your app, expiry **Never**, and tick
   `whatsapp_business_messaging` and `whatsapp_business_management`. Copy the token.
4. Back in the developer app: **App settings** > **Basic** > **App secret** > Show. Copy it.

## 6. Put the bot online (Railway, about $5 a month)

1. Go to https://railway.com and sign in with GitHub (the `linepen` account that owns this repo).
2. Choose the **Hobby** plan.
3. **New Project** > **Deploy from GitHub repo** > pick `whatsapp-assistant`.
   Railway finds the `Dockerfile` and builds it.
4. In the service: right-click > **Attach volume**, mount path `/data`. This keeps your task list
   when the bot restarts.
5. **Variables** > **Raw editor**, paste and fill in:
   ```
   ANTHROPIC_API_KEY=...
   WHATSAPP_TOKEN=...
   WHATSAPP_PHONE_NUMBER_ID=...
   WHATSAPP_APP_SECRET=...
   WHATSAPP_VERIFY_TOKEN=pick-any-long-random-text-1
   FEED_TOKEN=pick-any-long-random-text-2
   OWNER_NUMBER=8801XXXXXXXXX
   DATABASE_PATH=/data/assistant.db
   TIMEZONE=Asia/Dhaka
   ```
   For the two "pick any" values, use a password generator (30+ characters).
6. **Settings** > **Networking** > **Generate domain**. You get an address like
   `https://whatsapp-assistant-production.up.railway.app`. Open `.../health` in a browser;
   it should show `{"ok":true}`.
7. Keep **Replicas** at 1 (two copies would send every update twice).

## 7. Connect WhatsApp to the bot

1. Developer app > **WhatsApp** > **Configuration** > **Webhook** > **Edit**.
2. Callback URL: your Railway address plus `/webhook`, e.g.
   `https://whatsapp-assistant-production.up.railway.app/webhook`
3. Verify token: the same `WHATSAPP_VERIFY_TOKEN` you set in Railway. **Verify and save**.
4. Under **Webhook fields**, **Subscribe** to `messages`.
5. **App settings** > **Basic**: add a Privacy Policy URL (any simple page you control is fine),
   then switch the app from **Development** to **Live** at the top of the dashboard.

## 8. Say hi

From your **main** WhatsApp, message the bot number `help`. Then try:

- `add: Call Shihab about Pandamart deals`
- `list`
- `done 1`
- `what should I do first today?`

Messages from any other number are ignored.

---

## Feeding tasks from the hourly email and WhatsApp check

The bot can't read ACI mail or your personal WhatsApp itself. The hourly check that already
does that pushes its list to the bot:

```
POST https://<your-bot>/api/feed
Authorization: Bearer <FEED_TOKEN>
{"tasks": [{"number": 4, "text": "Approve Pandamart deals", "category": "Approvals / replies",
            "done": false, "sheet_row": 102}]}
```

`GET /api/tasks` (same header) returns today's list, including what you marked done in the bot,
so the hourly check can update the sheet and its own notes. `scripts/push_tasks.py` does the push
from the daily Markdown list.

## Optional: Google Sheet

To let the bot read the Daily Sync sheet and set Status to Done itself:

1. https://console.cloud.google.com > create a project > enable **Google Sheets API**.
2. **IAM & Admin** > **Service accounts** > create one > **Keys** > **Add key** > JSON. A file downloads.
3. Share the sheet with the service account's email (ends in `iam.gserviceaccount.com`) as **Editor**.
4. In Railway Variables add `SHEET_ID=1x5HV_YK2js5rtHCCRbZO0tbf16DLpQrwT_GoVF3FR8I` and
   `GOOGLE_SERVICE_ACCOUNT_JSON=` followed by the whole contents of the JSON file.
   If the to-do list is not the first tab, also set `SHEET_TAB` to the tab's name.

If this sheet belongs to ACI's Google Workspace, sharing it with an outside service account may be
blocked or need IT's OK. The bot works fine without it.

## Running costs (rough)

- Railway Hobby: about $5 a month.
- Claude: fixed commands (`list`, `done 3`, `add: ...`) don't use Claude at all. A plain-language
  question costs roughly 2 to 3 US cents with Claude Opus 5.5, so 20 a workday is about $10 a month.
  Setting `CLAUDE_MODEL=claude-haiku-5-5` in Railway makes this much cheaper, with simpler answers.
- WhatsApp: replies are free; template updates sent after 24 hours of silence cost a small fee each.

## Troubleshooting

- **Webhook won't verify**: the verify token in Meta and Railway must match exactly; check `/health` works.
- **Bot doesn't answer**: Railway > **Deployments** > **Logs**. "bad signature" means `WHATSAPP_APP_SECRET`
  is wrong. "Ignoring message from a number that is not the owner" means `OWNER_NUMBER` doesn't match
  your main number (digits only, with 880).
- **401 from Meta when sending**: the token expired or lacks permissions; redo step 5.
- **No 9 AM update**: the template must be approved and named exactly `task_update`.
