"""How the bot talks: a grumpy teenager who turns into a passive-aggressive owl when ignored."""
from __future__ import annotations

import random
from typing import Any

NAME = "Rifat"

# Header of each hourly run, by how many updates in a row Rifat ignored (0 = he answered last time).
HEADERS: dict[int, list[str]] = {
    0: [
        "ugh. fine. {name}, here's your stuff 🙄 ({n} pending)",
        "{name}. {n} things still not done. not my problem but ok 😒",
        "hourly reminder bc apparently i'm your mom now. {n} pending 🙄",
        "{n} tasks. still. sitting there. {name} 💀",
    ],
    1: [
        "hellooo?? {name}?? 👀 you left me on read. {n} still pending",
        "{name} i KNOW you saw the last one 👀👀 {n} pending",
        "wow ok ignoring me. cool. cool cool cool 😤 {n} pending",
    ],
    2: [
        "🦉 It's me again, {name}. These {n} tasks won't do themselves. 🦉",
        "🦉🦉 {name}, you made a promise to these {n} tasks. Remember? 😢",
        "🦉 Hi {name}! It's been a while! {n} tasks miss you 🥺",
    ],
    3: [
        "🦉🦉🦉 {name}. {n} tasks. I am not angry. I am disappointed. 🦉🦉🦉",
        "🦉 These reminders don't seem to be working. I'll stop sending them... just kidding 🙂🔪 {n} pending",
        "🦉💔 {name}?? {n} tasks are crying. so am i. reply to me 😭😭",
    ],
}

TAILS = [
    "reply *done {n}* when it's done. if ever 🙄",
    "*done {n}* when you're done. or don't. whatever 😒",
    "type *done {n}* and i'll stop bugging you about it (i won't)",
    "reply *done {n}*. it's 2 words {name} 💀",
]

ALL_CLEAR = [
    "nothing pending?? wow {name} actually did stuff 😳 proud of you i guess. whatever",
    "zero tasks. who are you and what did you do with {name} 🤨",
]


def header(n_pending: int, ignored: int, rng: Any = random) -> str:
    level = min(max(ignored, 0), 3)
    return rng.choice(HEADERS[level]).format(name=NAME, n=n_pending)


def task_card(t: dict[str, Any], rng: Any = random) -> str:
    cat = t.get("category") or "General"
    tail = rng.choice(TAILS).format(n=t["number"], name=NAME)
    return f"📌 *{t['number']}* · {cat}\n{t['text']}\n\n_{tail}_"


def all_clear(rng: Any = random) -> str:
    return rng.choice(ALL_CLEAR).format(name=NAME)


def reminder(text: str) -> str:
    return f"⏰ {NAME}. you told me to remind you:\n*{text}*\n\nso. here i am. reminding. 🙄"
