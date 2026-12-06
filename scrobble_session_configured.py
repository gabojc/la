#!/usr/bin/env python3
"""
scrobble_session.py - one-off: scrobbles a listening session to Last.fm, in order, with start times
inside the window  Sat 28 Nov 2026 21:30  ->  Sun 29 Nov 2026 00:02  (Costa Rica time, UTC-6).

    1. i think he's got a girl                       Slayyyter            (1 track)
    2. Since I Left You (20th Anniversary Deluxe)    The Avalanches       (17 tracks, no Avalanche Rock)
    3. This Is Happening                             LCD Soundsystem      (9 tracks)
    4. Give Up (tracks before Recycled Air)          The Postal Service   (4 tracks)

Standard library only. Three steps:

    python3 scrobble_session.py auth     # once: log in to Last.fm, saves a session key (~/.lastfm_scrobble.json)
    python3 scrobble_session.py plan     # shows exactly what would be sent; changes nothing on Last.fm
    python3 scrobble_session.py send     # sends it (asks you to type SEND first)

The tracks play back to back. The only random part is how many seconds after 21:30 the session starts
(0 to the spare time in the window); it is picked once and saved in scrobble_plan.json, so running
`plan` or `send` again never changes it, and tracks Last.fm already accepted are never sent twice.
Last.fm ignores scrobbles older than 2 weeks, so send before 12 Dec 2026.
"""
import argparse
import getpass
import hashlib
import json
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

API_URL = os.environ.get("LASTFM_API_URL", "https://ws.audioscrobbler.com/2.0/")
AUTH_URL = "https://www.last.fm/api/auth/"
CR = timezone(timedelta(hours=-6), "Costa Rica")            # Costa Rica has no daylight saving time
WINDOW_START = datetime(2026, 11, 28, 21, 30, 0, tzinfo=CR)
WINDOW_END = datetime(2026, 11, 29, 0, 2, 0, tzinfo=CR)
MAX_AGE = 14 * 24 * 3600 - 3600                              # Last.fm drops scrobbles older than 2 weeks
HERE = Path(__file__).resolve().parent
PLAN_FILE = HERE / "scrobble_plan.json"
CONFIG_FILE = Path.home() / ".lastfm_scrobble.json"
BATCH = 50                                                   # most scrobbles Last.fm takes per request

# Credentials supplied by the user. Environment variables override these values.
DEFAULT_API_KEY = "4957a00523160e5103f765ce5a274f44"
DEFAULT_API_SECRET = "bdcb7da352266f6c0848f611dabb49a8"


def mmss(text):
    m, s = text.split(":")
    return int(m) * 60 + int(s)


TRACKS = []


def add(artist, album, items):
    for number, title, length in items:
        TRACKS.append({"artist": artist, "track": title, "album": album, "albumArtist": artist,
                       "trackNumber": number, "duration": mmss(length)})


add("Slayyyter", "i think he's got a girl", [(1, "i think he's got a girl", "3:34")])
add("The Avalanches", "Since I Left You (20th Anniversary Deluxe Edition)", [        # track 5, Avalanche Rock, left out
    (1, "Since I Left You", "4:23"), (2, "Stay Another Season", "2:19"), (3, "Radio", "4:21"),
    (4, "Two Hearts In 3/4 Time", "3:24"), (6, "Flight Tonight", "3:53"), (7, "Close To You", "3:56"),
    (8, "Diners Only", "1:34"), (9, "A Different Feeling", "4:23"), (10, "Electricity", "3:30"),
    (11, "Tonight May Have To Last Me All My Life", "2:20"), (12, "Pablo's Cruise", "0:52"),
    (13, "Frontier Psychiatrist", "4:48"), (14, "Etoh", "5:04"), (15, "Summer Crane", "4:39"),
    (16, "Little Journey", "1:36"), (17, "Live At Dominoes", "5:39"), (18, "Extra Kings", "3:42")])
add("LCD Soundsystem", "This Is Happening", [
    (1, "Dance Yrself Clean", "8:56"), (2, "Drunk Girls", "3:42"), (3, "One Touch", "7:45"),
    (4, "All I Want", "6:41"), (5, "I Can Change", "5:52"), (6, "You Wanted a Hit", "9:06"),
    (7, "Pow Pow", "8:23"), (8, "Somebody's Calling Me", "6:53"), (9, "Home", "7:53")])
add("The Postal Service", "Give Up", [                                               # only the tracks before Recycled Air
    (1, "The District Sleeps Alone Tonight", "4:44"), (2, "Such Great Heights", "4:26"),
    (3, "Sleeping In", "4:21"), (4, "Nothing Better", "3:46")])


class LastFmError(Exception):
    def __init__(self, code, message):
        super().__init__(f"Last.fm error {code}: {message}")
        self.code = code


# ----------------------------------------------------------------------------- API
def sign(params, secret):
    """Last.fm signature: md5 of every parameter (sorted by name, except format/callback) as name+value, plus the secret."""
    text = "".join(k + str(params[k]) for k in sorted(params) if k not in ("format", "callback")) + secret
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def call(params, secret):
    params = dict(params)
    params["api_sig"] = sign(params, secret)
    params["format"] = "json"
    body = urllib.parse.urlencode({k: str(v) for k, v in params.items()}).encode("utf-8")
    req = urllib.request.Request(API_URL, data=body, headers={"User-Agent": "scrobble_session/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:                       # Last.fm explains errors in the body
        raw = exc.read()
    data = json.loads(raw.decode("utf-8"))
    if "error" in data:
        raise LastFmError(data["error"], data.get("message", ""))
    return data


def load_config():
    cfg = {"api_key": DEFAULT_API_KEY, "api_secret": DEFAULT_API_SECRET}
    if CONFIG_FILE.exists():
        cfg.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
    for key, env in (("api_key", "LASTFM_API_KEY"), ("api_secret", "LASTFM_API_SECRET"), ("session_key", "LASTFM_SESSION_KEY")):
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    return cfg


def cmd_auth(_args):
    key = os.environ.get("LASTFM_API_KEY", DEFAULT_API_KEY).strip()
    secret = os.environ.get("LASTFM_API_SECRET", DEFAULT_API_SECRET).strip()
    if not key or not secret:
        sys.exit("Both the API key and the shared secret are needed (https://www.last.fm/api/accounts).")
    token = call({"method": "auth.getToken", "api_key": key}, secret)["token"]
    print("\nOpen this link in a browser where you're logged in to YOUR Last.fm account and click 'Yes, allow access':\n")
    print(f"  {AUTH_URL}?api_key={key}&token={token}\n")
    input("Press Enter once you have allowed access... ")
    session = call({"method": "auth.getSession", "api_key": key, "token": token}, secret)["session"]
    cfg = {"api_key": key, "api_secret": secret, "session_key": session["key"], "username": session["name"]}
    fd = os.open(CONFIG_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    os.chmod(CONFIG_FILE, 0o600)
    print(f"Logged in as {session['name']}. Saved to {CONFIG_FILE} (readable only by you).")
    print("Next: python3 scrobble_session.py plan")


# ----------------------------------------------------------------------------- the plan
def fingerprint():
    return hashlib.sha256(json.dumps(TRACKS, sort_keys=True).encode()).hexdigest()[:16]


def spare_seconds():
    total = sum(t["duration"] for t in TRACKS)
    spare = int((WINDOW_END - WINDOW_START).total_seconds()) - total
    if spare < 0:
        sys.exit(f"The tracks ({total} s) don't fit in the window.")
    return spare


def save_plan(plan):
    tmp = PLAN_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(plan, indent=1), encoding="utf-8")
    os.replace(tmp, PLAN_FILE)


def load_plan():
    if PLAN_FILE.exists():
        plan = json.loads(PLAN_FILE.read_text(encoding="utf-8"))
        if plan.get("fingerprint") != fingerprint():
            sys.exit(f"{PLAN_FILE.name} was made for a different track list. Delete it only if nothing was sent yet.")
        return plan
    plan = {"offset": random.SystemRandom().randint(0, spare_seconds()), "fingerprint": fingerprint(),
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"), "done": []}
    save_plan(plan)
    return plan


def schedule(offset):
    """Back-to-back start times, in order: the first track starts `offset` seconds after the window opens."""
    t = WINDOW_START + timedelta(seconds=offset)
    out = []
    for tr in TRACKS:
        out.append(dict(tr, timestamp=int(t.timestamp())))
        t += timedelta(seconds=tr["duration"])
    return out, t


def show_plan(plan):
    sched, end = schedule(plan["offset"])
    fmt = lambda ts: datetime.fromtimestamp(ts, CR).strftime("%a %d %b %H:%M:%S")
    print(f"Window (Costa Rica time): {WINDOW_START:%a %d %b %H:%M:%S} -> {WINDOW_END:%a %d %b %H:%M:%S}")
    print(f"Session: {fmt(sched[0]['timestamp'])} -> {end:%a %d %b %H:%M:%S}, "
          f"{int((WINDOW_END - end).total_seconds())} s before the window closes\n")
    for i, s in enumerate(sched):
        mark = "sent" if i in plan["done"] else "    "
        print(f"{i + 1:>2}. {fmt(s['timestamp'])}  {s['timestamp']}  {s['artist']} - {s['track']}  "
              f"[{s['album']} #{s['trackNumber']}, {s['duration'] // 60}:{s['duration'] % 60:02d}] {mark}")
    now = time.time()
    first, last = sched[0]["timestamp"], sched[-1]["timestamp"]
    age = (now - first) / 86400
    problem = None
    if last > now:
        problem = "some of these times are still in the future by this computer's clock; Last.fm rejects those"
    elif now - first > MAX_AGE:
        problem = "the first scrobble is more than 14 days old; Last.fm ignores those"
    print(f"\n{len(sched)} tracks, {len(plan['done'])} already sent. Oldest scrobble is {age:.1f} days old"
          f" (Last.fm accepts up to 14).")
    if problem:
        print("WARNING: " + problem + ".")
    return sched, problem


def cmd_plan(_args):
    show_plan(load_plan())
    print(f"\n(Saved in {PLAN_FILE}. Nothing has been sent. To send: python3 scrobble_session.py send)")


# ----------------------------------------------------------------------------- sending
def send_batch(cfg, sched, indices):
    params = {"method": "track.scrobble", "api_key": cfg["api_key"], "sk": cfg["session_key"]}
    for pos, idx in enumerate(indices):
        s = sched[idx]
        for field in ("artist", "track", "album", "albumArtist", "timestamp", "trackNumber", "duration"):
            params[f"{field}[{pos}]"] = s[field]
    for attempt in range(4):
        try:
            return call(params, cfg["api_secret"])
        except LastFmError as exc:
            if exc.code in (11, 16, 29) and attempt < 3:        # Last.fm says: temporary problem, nothing was stored
                wait = (5, 15, 45)[attempt]
                print(f"  {exc}; trying again in {wait} s...")
                time.sleep(wait)
                continue
            raise


def cmd_send(args):
    cfg = load_config()
    missing = [k for k in ("api_key", "api_secret", "session_key") if not cfg.get(k)]
    if missing:
        sys.exit("Not logged in yet. Run: python3 scrobble_session.py auth")
    plan = load_plan()
    sched, problem = show_plan(plan)
    pending = [i for i in range(len(sched)) if i not in plan["done"]]
    if not pending:
        sys.exit("\nEverything in this plan was already accepted by Last.fm. Nothing to send.")
    if problem and not args.ignore_clock:
        sys.exit("\nNot sending. (If this computer's clock is wrong, check it, or run again with --ignore-clock.)")
    if not args.yes:
        who = cfg.get("username", "this Last.fm account")
        answer = input(f"\nSend {len(pending)} scrobbles to {who}? Type SEND to continue: ").strip()
        if answer != "SEND":
            sys.exit("Cancelled. Nothing was sent.")
    failed = 0
    for start in range(0, len(pending), BATCH):
        batch = pending[start:start + BATCH]
        try:
            data = send_batch(cfg, sched, batch)
        except LastFmError as exc:
            print(f"\nStopped: {exc}")
            if exc.code in (4, 9, 14, 15):
                print("Your login is invalid or expired: run `python3 scrobble_session.py auth` again.")
            elif exc.code in (10, 13, 26):
                print("Last.fm refused the API key or signature: check the key and shared secret.")
            sys.exit(1)
        scrobbles = data.get("scrobbles", {})
        items = scrobbles.get("scrobble", [])
        if isinstance(items, dict):
            items = [items]
        attr = scrobbles.get("@attr", {})
        if len(items) != len(batch):
            if str(attr.get("accepted")) == str(len(batch)) and str(attr.get("ignored", "0")) == "0":
                plan["done"] = sorted(set(plan["done"]) | set(batch))
                save_plan(plan)
                print(f"Last.fm accepted all {len(batch)} scrobbles.")
                continue
            print(f"\nUnexpected answer from Last.fm (accepted={attr.get('accepted')}, ignored={attr.get('ignored')}). "
                  "Check your profile before running again.")
            sys.exit(1)
        for idx, item in zip(batch, items):
            msg = item.get("ignoredMessage") or {}
            code = str(msg.get("code", "0"))
            s = sched[idx]
            name = f"{s['artist']} - {s['track']}"
            if code == "0":
                plan["done"] = sorted(set(plan["done"]) | {idx})
                fixed = [k for k in ("track", "artist", "album", "albumArtist")
                         if isinstance(item.get(k), dict) and str(item[k].get("corrected")) == "1"]
                print(f"  accepted: {name}" + (f"   (Last.fm corrected: {', '.join(fixed)})" if fixed else ""))
            else:
                failed += 1
                print(f"  IGNORED (code {code}): {name}  {msg.get('#text', '')}")
        save_plan(plan)
    left = [i for i in range(len(sched)) if i not in plan["done"]]
    print(f"\n{len(plan['done'])} of {len(sched)} scrobbles accepted.")
    if left:
        print("Some were ignored (see above). Running `send` again only sends those.")
        sys.exit(2)
    if cfg.get("username"):
        print(f"Have a look: https://www.last.fm/user/{urllib.parse.quote(cfg['username'])}/library")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", nargs="?", default="plan", choices=["auth", "plan", "send"])
    ap.add_argument("--yes", action="store_true", help="send: skip the 'type SEND' question")
    ap.add_argument("--ignore-clock", action="store_true", help="send: ignore the check of this computer's clock")
    args = ap.parse_args()
    {"auth": cmd_auth, "plan": cmd_plan, "send": cmd_send}[args.command](args)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nCancelled.")
    except LastFmError as exc:
        sys.exit(f"{exc}")
    except urllib.error.URLError as exc:
        sys.exit(f"Could not reach Last.fm: {exc}")
