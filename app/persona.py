"""How the bot talks: a grumpy teenager who turns into a passive-aggressive owl when ignored.

Every line is built from an opener + a middle + a closer, so each kind of message has
hundreds of combinations. `Voice` remembers what it said today and never repeats a line
the same day (until a pool is used up).
"""
from __future__ import annotations

import hashlib
import random
from typing import Any

NAME = "Rifat"

# Each kind: (openers, middles, closers). Placeholders: {name} {n} {text} {when}
LINES: dict[str, tuple[list[str], list[str], list[str]]] = {
    "header0": (
        ["ugh.", "ok so.", "hiii (not excited).", "sigh.", "listen.", "bruh.", "ok don't panic but", "fun fact:",
         "breaking news:", "update nobody asked for:", "it's me. again.", "knock knock.", "guess what.",
         "hourly drama time.", "ahem."],
        ["{name}, you've got {n} things pending", "{n} tasks are just sitting there, {name}",
         "{name} still has {n} open tasks", "the to-do pile is at {n}, {name}", "{n} things waiting on you, {name}",
         "you have {n} pending. {n}. that's a number, {name}", "{name}'s backlog: {n} items and counting",
         "{n} tasks. still. alive. {name}", "here are your {n} chores, {name}", "{n} unfinished things, {name}"],
        ["🙄", "😒", "💀", "not my problem tho", "i'm just the messenger", "whatever", "do with that what you will",
         "no pressure (pressure)", "🫠", "i'm so tired", "ok bye", "carry on ig", "😮‍💨", "🤷", "anyway"],
    ),
    "header1": (
        ["hellooo??", "uh, {name}??", "wow.", "ok rude.", "excuse me??", "read receipts don't lie.", "👀👀",
         "so we're ignoring me now?", "hi it's the bot you left on read.", "cool cool cool."],
        ["you left me on read", "i KNOW you saw the last one", "not even a 👍? ok", "i'm literally right here",
         "you're giving ghost energy", "silence is not a reply, {name}", "i see how it is",
         "you read it and said nothing. iconic", "the audacity of ignoring a bot", "i'm not crying you're crying"],
        ["{n} still pending 😤", "{n} tasks. still. 👀", "anyway {n} pending", "{n} left btw 🙃",
         "{n} things are waiting 😑", "{n} tasks say hi 👋", "{n} open. i'll wait. 😐"],
    ),
    "header2": (
        ["🦉 Hi {name}!", "🦉 It's me again!", "🦉🦉", "🦉 Just checking in!", "🦉 Hey there, {name}!",
         "🦉 Remember me?", "🦉 Friendly reminder!", "🦉 Knock knock!"],
        ["These {n} tasks won't do themselves", "{n} tasks miss you", "you made a promise to these {n} tasks",
         "your streak with these {n} tasks is in danger", "{n} tasks are waiting patiently. unlike me",
         "a few minutes now saves {n} tasks later", "{n} tasks are wondering where you went",
         "it only takes one tap to start on these {n}"],
        ["🥺", "😢", "🙂", "🔥 keep the streak alive!", "don't let them down 😔", "they believe in you 🥹",
         "you can do it! (please do it)", "💚", "i'm not mad 🙂"],
    ),
    "header3": (
        ["🦉🦉🦉 {name}.", "🦉💔", "🦉 Ok.", "🦉🔪", "🦉 {name}?? 😭", "🦉 This is your owl speaking.",
         "🦉 Last warning (not really).", "🦉 So."],
        ["{n} tasks. I am not angry. I am disappointed", "these reminders don't seem to be working",
         "{n} tasks are crying. so am i", "i've started telling the other bots about you",
         "i will be back every hour. forever. {n} tasks", "your {n} tasks have filed a missing person report",
         "i know where you live (in my database)", "{n} tasks and zero replies. we need to talk"],
        ["🙂🔪", "😭😭", "🥀", "reply to me 😤", "this is not a drill 🚨", "i'm waiting. menacingly. 🦉",
         "you know what to do 🫵", "🕯️"],
    ),
    "tail": (
        ["tap done when it's done", "tap ✅ when you finish", "one tap. that's all i ask",
         "hit done or i'll keep asking", "done button's right there", "tap it when it's dead",
         "snooze if you must. coward", "it's literally one button", "finish it, tap it, freedom",
         "you know the drill"],
        ["", "🙄", "😒", "💀", "🫠", "👀", "😤", "🤨", "😮‍💨", "✨"],
        ["", "(if ever)", "ok?", "pls", "i'm begging", "thx", "(no rush) (rush)", "k", "capisce?"],
    ),
    "done": (
        ["omg.", "wait what.", "no way.", "ok who are you.", "hold on.", "excuse me??", "fine.", "ugh ok.",
         "stop it.", "wow.", "is this real.", "screenshotting this.", "huh.", "look at you.", "alright alright."],
        ["{name} actually finished something", "one less thing for me to nag about", "that's done. crossed off",
         "task {n}: dead. gone. buried", "you did a thing", "productivity jumpscare", "character development",
         "the list got shorter. weird feeling", "{name} said bye to task {n}", "marked done. happy now?",
         "i'm lowkey impressed", "one down"],
        ["😳", "✅", "proud of you i guess. whatever", "don't let it go to your head", "🎉 (sarcastic) (not really)",
         "don't get used to the praise", "📉 my nagging budget", "🫡", "now do the rest 🙄", "✨", "ok carry on"],
    ),
    "undo": (
        ["seriously?", "bruh.", "lol what.", "classic.", "of course.", "uh huh.", "wow.", "and we're back."],
        ["reopened {n}", "task {n} is back from the dead", "un-done. {n} lives again",
         "so {n} wasn't actually done huh", "{n} is open again"],
        ["🙄", "💀", "i knew it", "called it", "🫠", "sure jan"],
    ),
    "missing": (
        ["um.", "{name}.", "bruh.", "hmm.", "nope."],
        ["there's no task {n} today", "task {n} doesn't exist", "{n}?? never heard of it", "no {n} on the list"],
        ["can you read 💀", "check *list* 🙄", "nice try", "🤨", "are you ok"],
    ),
    "added": (
        ["fine.", "ok ok.", "ugh.", "noted.", "sure.", "great, more stuff.", "adding.", "on it (eye roll)."],
        ["added as *{n}*: {text}", "*{n}* is now: {text}", "put it on the list as *{n}*: {text}",
         "new task *{n}*: {text}"],
        ["🙄", "📝", "the list grows 😮‍💨", "as if you needed more", "💀", "✍️"],
    ),
    "remind_set": (
        ["ok fine ⏰", "noted ⏰", "ugh ok ⏰", "set ⏰", "fine, i'll remember ⏰", "sure ⏰"],
        ["{when}: {text}", "i'll bug you {when} about: {text}", "{when} → {text}", "reminder for {when}: {text}"],
        ["because i have no life 🙄", "you're welcome", "even on weekends. i'm that loyal 😒",
         "don't make me regret it", "🫡", "i never forget. unlike you"],
    ),
    "remind_fire": (
        ["⏰ {name}.", "⏰ hey.", "⏰ ding ding.", "⏰ psst.", "⏰ reminder time.", "⏰ it's time.",
         "⏰ you asked for this."],
        ["you told me to remind you: *{text}*", "*{text}*. that's the thing", "remember *{text}*? now's the time",
         "*{text}*. go"],
        ["so. here i am. reminding 🙄", "don't shoot the messenger", "you're welcome 😒", "now go", "🫡",
         "i did my part 💅"],
    ),
    "snoozed": (
        ["fine.", "coward.", "ok procrastinator.", "sure.", "ugh."],
        ["i'll bring up task {n} again {when}", "snoozed {n} till {when}", "task {n} will haunt you {when}"],
        ["😒", "🙄", "😴", "running from it won't help", "🫠"],
    ),
    "all_clear": (
        ["wait.", "hold up.", "ok what.", "no way.", "huh."],
        ["nothing pending", "zero tasks left", "the list is empty"],
        ["who are you and what did you do with {name} 🤨", "proud of you i guess. whatever 😳",
         "enjoy it while it lasts 🙄", "suspicious 🤨"],
    ),
    "unknown": (
        ["{name}.", "uh.", "bruh.", "ok so.", "hmm."],
        ["i didn't get that", "no idea what that means", "i'm a bot with no brain budget (no AI key) so that went over my head"],
        ["🙄 here's what i understand:", "😒 try one of these:", "💀 use these:"],
    ),
    "error": (
        ["ugh.", "oops.", "bruh."],
        ["something broke on my side", "i glitched", "my brain fell over"],
        ["try again in a minute 😤", "give me a sec 🫠"],
    ),
}


class Voice:
    """Picks lines without repeating any of today's (per kind)."""

    def __init__(self, store: Any = None, today: Any = None, rng: Any = None):
        self.store = store
        self.today = today or (lambda: "")
        self.rng = rng or random.Random()

    def _used(self) -> dict[str, list[str]]:
        if not self.store:
            return {}
        data = self.store.get("voice_used") or {}
        if data.get("day") != self.today():
            data = {"day": self.today(), "kinds": {}}
        return data

    def say(self, kind: str, **fmt: Any) -> str:
        openers, middles, closers = LINES[kind]
        data = self._used()
        used = set((data.get("kinds") or {}).get(kind, []))
        total = len(openers) * len(middles) * len(closers)
        if len(used) >= total:
            used = set()
        for _ in range(60):
            o, m, c = self.rng.choice(openers), self.rng.choice(middles), self.rng.choice(closers)
            key = hashlib.md5(f"{o}|{m}|{c}".encode()).hexdigest()[:8]
            if key not in used:
                break
        if self.store is not None:
            kinds = data.setdefault("kinds", {})
            kinds[kind] = list(used | {key})[-500:]
            self.store.set("voice_used", data)
        fmt.setdefault("name", NAME)
        line = " ".join(x for x in (o, m, c) if x).replace(" ,", ",")
        return line.format(**fmt).strip()


def header(voice: Voice, n_pending: int, ignored: int) -> str:
    return voice.say(f"header{min(max(ignored, 0), 3)}", n=n_pending)


def task_card(voice: Voice, t: dict[str, Any]) -> str:
    cat = t.get("category") or "General"
    return f"📌 *{t['number']}* · {cat}\n{t['text']}\n\n_{voice.say('tail', n=t['number'])}_"
