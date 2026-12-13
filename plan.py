"""Training plan: ticks off sessions from your synced Garmin activities and can send
upcoming workouts to your Garmin calendar (and from there to your watch).

The plan lives in plan.json. Change race_date there if you were given the Saturday start;
race-week sessions move with it.

Commands:
  python plan.py show                  this week's sessions and what's been done
  python plan.py push --days 7         send the next 7 days of runs and bike sessions to Garmin
  python plan.py unpush                remove the workouts this app sent that haven't happened yet
  python plan.py checkin 2 --settled   log today's injury check-in (pain 0-10)
  python plan.py preview W10 tue       print the Garmin workout JSON for one session (no upload)
  python plan.py mode alt              every-other-day running (no back-to-back days) in December/January
  python plan.py mode normal           back to the full plan
  python plan.py swap 2026-12-15 2026-12-16   swap two days of the same week (e.g. a session and a rest day)
  python plan.py unswap 2026-12-15     undo every swap in the week containing that date

The dashboard (server.py) shows all of this at /plan, and with --push-days 7 it keeps
the next week of workouts on your Garmin calendar automatically.
"""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import uuid
import sys
from datetime import date, datetime, timedelta, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
PLAN_PATH = os.environ.get("PLAN_PATH", os.path.join(BASE, "plan.json"))
DB_PATH = os.environ.get("DB_PATH", "runs.db")
DOW = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DOW_NAME = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
BIKE_KEYS = ("cycling", "bik", "spin", "elliptical", "rowing", "row", "swim", "cardio", "stair", "ski")   # counts as bike or cross-training
NAME_PREFIX = "LM"   # every workout this app uploads starts with this, e.g. "LM W10 Tue: ..."

SCHEMA = """
CREATE TABLE IF NOT EXISTS plan_override (
    date TEXT NOT NULL, slot INTEGER NOT NULL, status TEXT NOT NULL,
    PRIMARY KEY (date, slot)
);
CREATE TABLE IF NOT EXISTS plan_checkin (
    date TEXT PRIMARY KEY, pain INTEGER NOT NULL, settled INTEGER NOT NULL, note TEXT, created TEXT
);
CREATE TABLE IF NOT EXISTS plan_pushed (
    date TEXT NOT NULL, slot INTEGER NOT NULL, hash TEXT NOT NULL,
    workout_id INTEGER, schedule_id INTEGER, pushed_at TEXT,
    PRIMARY KEY (date, slot)
);
CREATE TABLE IF NOT EXISTS plan_setting (
    key TEXT PRIMARY KEY, value TEXT
);
CREATE TABLE IF NOT EXISTS plan_edit (
    key TEXT PRIMARY KEY, data TEXT, deleted INTEGER NOT NULL DEFAULT 0, created TEXT
);
CREATE TABLE IF NOT EXISTS plan_swap (
    id INTEGER PRIMARY KEY, a TEXT NOT NULL, b TEXT NOT NULL, created TEXT
);
CREATE TABLE IF NOT EXISTS other_activities (
    activity_id INTEGER PRIMARY KEY, name TEXT, type_key TEXT, start_local TEXT,
    duration_s REAL, distance_m REAL, avg_hr REAL
);
"""


def today():
    """PLAN_TODAY=YYYY-MM-DD lets you preview the page as if it were another day."""
    t = os.environ.get("PLAN_TODAY")
    return date.fromisoformat(t) if t else date.today()


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


# ---------- reading the plan ----------

def get_mode(conn=None):
    """'alt' = every-other-day weeks where the plan has them; 'normal' otherwise."""
    try:
        row = (conn or db()).execute("SELECT value FROM plan_setting WHERE key = 'mode'").fetchone()
        return row["value"] if row else "normal"
    except sqlite3.Error:
        return "normal"


def set_mode(conn, mode):
    if mode not in ("normal", "alt"):
        raise ValueError("mode must be normal or alt")
    with conn:
        conn.execute("INSERT OR REPLACE INTO plan_setting (key, value) VALUES ('mode', ?)", (mode,))


def load_plan(path=PLAN_PATH, mode=None):
    with open(path, encoding="utf-8") as f:
        plan = json.load(f)
    plan["_mode"] = mode = mode or get_mode()
    for w in plan["weeks"]:
        w["has_alt"] = "alt" in w
        if mode == "alt" and "alt" in w:
            w.update(days=w["alt"]["days"], target_km=w["alt"]["target_km"], focus=w["alt"]["focus"], is_alt=True)
    start = date.fromisoformat(plan["start"])
    race = date.fromisoformat(plan["race_date"])
    weeks = []
    for i, w in enumerate(plan["weeks"]):
        monday = start + timedelta(weeks=i)
        sessions = []
        tag = "a" if w.get("is_alt") else "n"
        for d, name in enumerate(DOW):
            for slot, s in enumerate(w["days"].get(name, [])):
                day = (monday + timedelta(days=d)).isoformat()
                sessions.append({**s, "date": day, "slot": slot, "orig": day, "orig_slot": slot,
                                 "key": f"o:{day}:{slot}:{tag}"})
        weeks.append({"label": w["label"], "phase": w["phase"], "focus": w.get("focus", ""),
                      "target_km": w["target_km"], "start": monday.isoformat(), "sessions": sessions,
                      "has_alt": w["has_alt"], "is_alt": w.get("is_alt", False)})
    rw = plan["race_week"]
    monday = start + timedelta(weeks=len(plan["weeks"]))
    sessions, used = [], {}
    for s in sorted(rw["sessions"], key=lambda s: -s["days_before"]):
        d = (race - timedelta(days=s["days_before"])).isoformat()
        sessions.append({**{k: v for k, v in s.items() if k != "days_before"}, "date": d, "slot": used.get(d, 0), "orig": d,
                         "orig_slot": used.get(d, 0), "key": f"o:{d}:{used.get(d, 0)}:n"})
        used[d] = used.get(d, 0) + 1
    weeks.append({"label": rw["label"], "phase": rw["phase"], "focus": rw.get("focus", ""),
                  "target_km": rw["target_km"], "start": monday.isoformat(), "sessions": sessions})
    plan["_weeks"] = weeks
    return plan


def apply_edits(plan, conn):
    """Sessions edited, added or deleted in the app (stored in runs.db, so plan.json never changes)."""
    rows = {r["key"]: r for r in conn.execute("SELECT key, data, deleted FROM plan_edit")}
    everything = []
    for w in plan["_weeks"]:
        for s in w["sessions"]:
            e = rows.get(s["key"])
            if e and e["deleted"]:
                continue
            if e:
                keep = {k: s[k] for k in ("orig", "orig_slot", "key", "slot")}
                s.clear()
                s.update(json.loads(e["data"]), **keep, edited=True)
            everything.append(s)
    for key, e in rows.items():
        if key.startswith("a:") and not e["deleted"]:
            everything.append({**json.loads(e["data"]), "key": key, "orig": key, "orig_slot": 0, "slot": 9, "added": True})
    for w in plan["_weeks"]:
        w["sessions"] = []
    for s in everything:   # a session moved to another date goes into that date's week
        w = week_of(plan, s["date"])
        if w:
            w["sessions"].append(s)


def apply_swaps(plan, conn):
    """Apply edits, then move whole days around as swapped in the app. Safe to call more than once."""
    if plan.get("_swapped"):
        return plan
    apply_edits(plan, conn)
    for w in plan["_weeks"]:
        for s in w["sessions"]:
            s["base_date"] = s["date"]
    for r in conn.execute("SELECT a, b FROM plan_swap ORDER BY id"):
        for w in plan["_weeks"]:
            for s in w["sessions"]:
                if s.get("pinned"):
                    continue   # moved by hand to a chosen date: swaps leave it there
                if s["date"] == r["a"]:
                    s["date"] = r["b"]
                elif s["date"] == r["b"]:
                    s["date"] = r["a"]
    for w in plan["_weeks"]:
        start = date.fromisoformat(w["start"])
        for i in range(7):   # a day with a session loses its rest entry; an emptied day becomes a rest day
            d = (start + timedelta(days=i)).isoformat()
            day = [x for x in w["sessions"] if x["date"] == d]
            if any(x["kind"] != "rest" for x in day):
                w["sessions"] = [x for x in w["sessions"] if not (x["date"] == d and x["kind"] == "rest")]
            elif not day:
                w["sessions"].append({"kind": "rest", "title": "Rest day", "desc": "Day off. Walking and mobility are fine.",
                                      "date": d, "slot": 0, "orig": f"r:{d}", "orig_slot": 0, "key": f"r:{d}"})
        w["target_km"] = round(sum(x.get("km") or 0 for x in w["sessions"] if x["kind"] in ("run", "race")), 1)
        w["sessions"].sort(key=lambda s: (s["date"], s["kind"] == "strength", s["slot"]))
        seen = {}
        for s in w["sessions"]:   # slots are per day, so renumber after the move
            s["slot"] = seen.get(s["date"], 0)
            seen[s["date"]] = s["slot"] + 1
    plan["_swapped"] = True
    return plan


def week_of(plan, day):
    for w in plan["_weeks"]:
        if w["start"] <= day <= (date.fromisoformat(w["start"]) + timedelta(days=6)).isoformat():
            return w
    return None


def save_swap(conn, plan, a, b, on=None):
    on = (on or today()).isoformat()
    for d in (a, b):
        date.fromisoformat(d)
    if a == b:
        raise ValueError("pick two different days")
    wa, wb = week_of(plan, a), week_of(plan, b)
    if not wa or wa is not wb:
        raise ValueError("both days must be in the same plan week")
    if min(a, b) < on:
        raise ValueError("only today and later days can be swapped")
    with conn:
        conn.execute("INSERT INTO plan_swap (a, b, created) VALUES (?, ?, ?)",
                     (a, b, datetime.now(timezone.utc).isoformat(timespec="seconds")))


def reset_swaps(conn, plan, day):
    w = week_of(plan, day)
    if not w:
        raise ValueError("that date isn't in the plan")
    end = (date.fromisoformat(w["start"]) + timedelta(days=6)).isoformat()
    with conn:
        n = conn.execute("DELETE FROM plan_swap WHERE a BETWEEN ? AND ?", (w["start"], end)).rowcount
    return n


# ---------- replacing the whole plan (plan creator) ----------

def save_plan(conn, new_plan, clear=True, path=PLAN_PATH):
    """Check a plan from the creator, back up the current plan.json, then write the new one.
    Returns the backup's file name (or None if there was no plan before)."""
    import shutil
    import tempfile
    if not isinstance(new_plan, dict):
        raise ValueError("no plan sent")
    for k in ("name", "race_date", "goal", "start", "paces", "weeks", "race_week"):
        if k not in new_plan:
            raise ValueError(f"the plan is missing '{k}'")
    new_plan.setdefault("pain_rules", {"green_max": 2, "amber_max": 4, "green": "Follow the plan.",
                                       "amber": "Repeat last week's volume, all easy.", "red": "Stop and get it checked."})
    new_plan.setdefault("strength", {})
    # it must load and every session must turn into a valid Garmin workout, in both modes
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as tmp:
        json.dump(new_plan, tmp)
    try:
        for mode in ("normal", "alt"):
            p = load_plan(tmp.name, mode=mode)
            for w in p["_weeks"]:
                for s in w["sessions"]:
                    if s.get("kind") not in KINDS:
                        raise ValueError(f"unknown session type '{s.get('kind')}' on {s['date']}")
                    for st in s.get("steps") or []:
                        if st.get("pace") and st["pace"] not in p["paces"]:
                            raise ValueError(f"unknown pace '{st['pace']}' on {s['date']}")
                    garmin_workout(p, w, s)
    except (KeyError, TypeError, ValueError) as e:
        raise ValueError(f"that plan doesn't work: {e}")
    finally:
        os.unlink(tmp.name)
    backup = None
    if os.path.exists(path):
        folder = os.path.join(os.path.dirname(path) or ".", "plan-backups")
        os.makedirs(folder, exist_ok=True)
        backup = f"plan-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
        shutil.copy2(path, os.path.join(folder, backup))
    with open(path + ".new", "w", encoding="utf-8") as f:
        json.dump(new_plan, f, indent=1, ensure_ascii=False)
    os.replace(path + ".new", path)
    if clear:
        with conn:
            for t in ("plan_edit", "plan_swap", "plan_override"):
                conn.execute(f"DELETE FROM {t}")
    return backup


# ---------- editing sessions ----------

REC_PACE_S = 330   # jog-recovery pace assumed when estimating km


def _mid_pace(plan, key):
    a, b = (pace_seconds(t) for t in plan["paces"][key])
    return (a + b) / 2


def steps_km(steps, plan):
    km = 0.0
    for s in steps:
        if "rep" in s:
            km += s["rep"] * steps_km(s["of"], plan)
        elif "strides" in s:
            km += s["strides"] * (0.1 + 60 / REC_PACE_S)
        elif "rec_s" in s:
            km += s["rec_s"] / REC_PACE_S
        elif "min" in s:
            km += s["min"] * 60 / _mid_pace(plan, s.get("pace", "easy"))
        elif "wu_min" in s or "cd_min" in s:
            km += s.get("wu_min", s.get("cd_min")) * 60 / _mid_pace(plan, "easy")
        else:
            km += s.get("wu", s.get("cd", s.get("run", 0)))
    return km


def steps_to_text(steps):
    """Steps in the short form the edit box uses, e.g. '3km wu, 4x(2km @T, 90s jog), 2km cd'."""
    out = []
    for s in steps:
        if "rep" in s:
            out.append(f"{s['rep']}x({steps_to_text(s['of'])})")
        elif "strides" in s:
            out.append(f"{s['strides']} strides")
        elif "rec_s" in s:
            out.append(f"{s['rec_s'] // 60}min jog" if s["rec_s"] % 60 == 0 else f"{s['rec_s']}s jog")
        elif "wu_min" in s:
            out.append(f"{s['wu_min']:g}min wu")
        elif "cd_min" in s:
            out.append(f"{s['cd_min']:g}min cd")
        elif "wu" in s:
            out.append(f"{s['wu']:g}km wu")
        elif "cd" in s:
            out.append(f"{s['cd']:g}km cd")
        elif "min" in s:
            out.append(f"{s['min']:g}min @{s.get('pace', 'easy')}")
        else:
            d = f"{round(s['run'] * 1000)}m" if s["run"] < 1 else f"{s['run']:g}km"
            out.append(f"{d} @{s.get('pace', 'easy')}")
    return ", ".join(out)


def _split_top(text):
    parts, depth, cur = [], 0, ""
    for ch in text:
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    if depth:
        raise ValueError("the brackets don't match")
    parts.append(cur)
    return [p.strip() for p in parts if p.strip()]


def parse_steps(text, plan, depth=0):
    """Read the short form back. Distance or time with @pace is a run; time with no pace is a jog.
    Distances in km or m (400m @I); recoveries as time (90s jog) or distance (200m jog)."""
    paces = {k.lower(): k for k in plan["paces"]}
    num = r"(\d+(?:\.\d+)?)"
    out = []
    for item in _split_top(text):
        t = re.sub(r"\s+", "", item.lower())
        if m := re.fullmatch(r"(\d+)[x×]\((.+)\)", t):
            n = int(m[1])
            if not 1 <= n <= 50 or depth > 1:
                raise ValueError(f"'{item}': use between 1 and 50 repeats")
            out.append({"rep": n, "of": parse_steps(m[2], plan, depth + 1)})
        elif m := re.fullmatch(r"(\d+)strides?", t):
            out.append({"strides": int(m[1])})
        elif m := re.fullmatch(num + r"km(wu|warmup|warm-up|cd|cooldown|cool-down)", t):
            out.append({"wu" if m[2].startswith("w") else "cd": float(m[1])})
        elif m := re.fullmatch(num + r"(min|mins)(wu|warmup|warm-up|cd|cooldown|cool-down)", t):
            out.append({"wu_min" if m[3].startswith("w") else "cd_min": float(m[1])})
        elif m := re.fullmatch(num + r"(s|sec|secs|min|mins)(jog|rec|recovery|rest)?", t):
            out.append({"rec_s": round(float(m[1]) * (60 if m[2].startswith("m") else 1))})
        elif m := re.fullmatch(num + r"(km|m)(jog|rec|recovery)", t):
            out.append({"run": float(m[1]) / (1000 if m[2] == "m" else 1), "pace": paces.get("recovery", "easy")})
        elif m := re.fullmatch(num + r"(km|m|min|mins)(?:@(.+))?", t):
            p = m[3] or "easy"
            if p not in paces:
                raise ValueError(f"unknown pace '{p}' in '{item}'. Use one of: {', '.join(plan['paces'])}")
            if m[2] in ("km", "m"):
                out.append({"run": float(m[1]) / (1000 if m[2] == "m" else 1), "pace": paces[p]})
            else:
                out.append({"min": float(m[1]), "pace": paces[p]})
        else:
            raise ValueError(f"didn't understand '{item}'. Example: 3km wu, 4x(2km @T, 90s jog), 2km cd")
    if not out:
        raise ValueError("no steps")
    return out


KINDS = ("run", "race", "bike", "cross", "strength", "rest")


def build_session(plan, f, base=None):
    """A session from the edit form's fields, checked."""
    kind = f.get("kind")
    if kind not in KINDS:
        raise ValueError("pick run, bike, strength or rest")
    day = str(f.get("date") or "")[:10]
    date.fromisoformat(day)
    if not (plan["_weeks"][0]["start"] <= day <= plan["race_date"]):
        raise ValueError(f"the date must be between {plan['_weeks'][0]['start']} and race day")
    names = {"run": "Run", "race": "Race", "bike": "Gym bike", "cross": "Cross-training", "strength": "Strength", "rest": "Rest day"}
    s = {"kind": kind, "title": (str(f.get("title") or "").strip() or names[kind])[:80],
         "date": day, "desc": str(f.get("desc") or "").strip()[:600]}
    if kind in ("run", "race"):
        text = str(f.get("steps") or "").strip()
        if text:
            steps = parse_steps(text, plan)
        else:
            km = float(f.get("km") or 0)
            pace = f.get("pace") or "easy"
            if not 0 < km <= 60:
                raise ValueError("distance must be between 0 and 60 km")
            if pace not in plan["paces"]:
                raise ValueError("unknown pace")
            steps = [{"run": km, "pace": pace}]
        s["steps"], s["km"] = steps, round(steps_km(steps, plan), 1)
        if not 0 < s["km"] <= 60:
            raise ValueError("the steps add up to more than 60 km")
        if not f.get("send", True):
            s["nopush"] = True
        if base and base.get("kind") == kind and base.get("flag"):
            s["flag"] = base["flag"]
    elif kind in ("bike", "cross"):
        s["min"] = int(float(f.get("min") or 0))
        if not 0 < s["min"] <= 600:
            raise ValueError("minutes must be between 1 and 600")
    elif kind == "strength":
        s["block"] = f.get("block") if f.get("block") in plan.get("strength", {}) else next(iter(plan.get("strength", {"A": 0})))
        s["min"] = int(float(f.get("min") or 40))
    return s


def find_by_key(plan, key):
    for w in plan["_weeks"]:
        for s in w["sessions"]:
            if s.get("key") == key:
                return s
    return None


def save_edit(conn, plan, action, key=None, fields=None):
    """action: save (change a session), add (new session), delete, reset (back to plan.json)."""
    apply_swaps(plan, conn)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if action == "add":
        s = build_session(plan, fields or {})
        s["pinned"] = True
        key = "a:" + uuid.uuid4().hex[:10]
        with conn:
            conn.execute("INSERT INTO plan_edit (key, data, deleted, created) VALUES (?, ?, 0, ?)", (key, json.dumps(s), now))
        return key
    base = find_by_key(plan, key or "")
    if action == "reset":
        with conn:
            conn.execute("DELETE FROM plan_edit WHERE key = ? AND key LIKE 'o:%'", (key,))
        return key
    if not base:
        raise ValueError("that session isn't in the plan any more; reload the page")
    if action == "delete":
        with conn:
            if key.startswith("a:"):
                conn.execute("DELETE FROM plan_edit WHERE key = ?", (key,))
            else:
                conn.execute("INSERT OR REPLACE INTO plan_edit (key, data, deleted, created) VALUES (?, NULL, 1, ?)", (key, now))
        return key
    if action != "save":
        raise ValueError("unknown action")
    s = build_session(plan, fields or {}, base)
    if s["date"] == base["date"]:
        # date unchanged: store the day it had before any swap, so the swap still applies
        s["date"] = base.get("base_date", base["date"])
        if base.get("pinned"):
            s["pinned"] = True
    else:
        s["pinned"] = True
    with conn:
        conn.execute("INSERT OR REPLACE INTO plan_edit (key, data, deleted, created) VALUES (?, ?, 0, ?)", (key, json.dumps(s), now))
    return key


def all_sessions(plan):
    return [s for w in plan["_weeks"] for s in w["sessions"]]


def find_session(plan, week_label, dow):
    label = week_label.upper().lstrip("W")
    for w in plan["_weeks"]:
        if w["label"].upper() == label:
            for s in w["sessions"]:
                if DOW[date.fromisoformat(s["date"]).weekday()] == dow.lower()[:3]:
                    return w, s
    raise SystemExit(f"No session found for week {week_label} {dow}.")


def fmt_pace(sec):
    return f"{int(sec // 60)}:{int(round(sec % 60)):02d}"


def pace_range(plan, key):
    fast, slow = sorted(plan["paces"][key], key=pace_seconds)
    return f"{fast}-{slow}"


def pace_seconds(t):
    m, s = t.split(":")
    return int(m) * 60 + int(s)


def describe_steps(steps, plan):
    """Plain-English version of a session's steps."""
    parts = []
    for s in steps:
        if "rep" in s:
            parts.append(f"{s['rep']} × ({', '.join(describe_steps(s['of'], plan))})")
        elif "strides" in s:
            parts.append(f"{s['strides']} × 20 s strides")
        elif "rec_s" in s:
            parts.append(f"{s['rec_s'] // 60} min jog" if s["rec_s"] % 60 == 0 else f"{s['rec_s']} s jog")
        elif "wu_min" in s:
            parts.append(f"{s['wu_min']:g} min warm-up")
        elif "cd_min" in s:
            parts.append(f"{s['cd_min']:g} min cool-down")
        elif "wu" in s:
            parts.append(f"{s['wu']:g} km warm-up")
        elif "cd" in s:
            parts.append(f"{s['cd']:g} km cool-down")
        else:
            amount = f"{s['min']:g} min" if "min" in s else f"{s['run']:g} km"
            p = s.get("pace")
            parts.append(f"{amount} @ {p} ({pace_range(plan, p)})" if p and p not in ("easy", "long", "recovery")
                         else f"{amount} {p or ''}".strip())
    return parts


def session_text(s, plan):
    if s.get("steps"):
        return " · ".join(describe_steps(s["steps"], plan))
    if s["kind"] == "bike":
        return f"{s['min']} min steady"
    return ""


# ---------- matching activities to sessions ----------

def activities(conn, start, end):
    runs, others = {}, {}
    for r in conn.execute(
            """SELECT activity_id, name, start_local, distance_m, COALESCE(moving_s, duration_s) sec, avg_hr
               FROM runs WHERE distance_m > 0 AND substr(start_local, 1, 10) BETWEEN ? AND ?
               ORDER BY start_local""", (start, end)):
        runs.setdefault(r["start_local"][:10], []).append(
            {"id": r["activity_id"], "name": r["name"], "km": r["distance_m"] / 1000, "sec": r["sec"] or 0,
             "hr": r["avg_hr"], "used": False})
    for r in conn.execute(
            """SELECT activity_id, name, type_key, start_local, duration_s, distance_m FROM other_activities
               WHERE substr(start_local, 1, 10) BETWEEN ? AND ? ORDER BY start_local""", (start, end)):
        key = (r["type_key"] or "").lower()
        kind = "strength" if "strength" in key else "bike" if any(k in key for k in BIKE_KEYS) else "other"
        others.setdefault(r["start_local"][:10], []).append(
            {"id": r["activity_id"], "name": r["name"], "kind": kind, "min": (r["duration_s"] or 0) / 60,
             "type": r["type_key"]})
    return runs, others


def run_summary(rs):
    km = sum(r["km"] for r in rs)
    sec = sum(r["sec"] for r in rs)
    hrs = [r["hr"] for r in rs if r["hr"]]
    return {"km": round(km, 2), "pace": fmt_pace(sec / km) if km else None,
            "hr": round(sum(hrs) / len(hrs)) if hrs else None, "ids": [r["id"] for r in rs]}


def evaluate(plan, conn, on=None):
    """Work out the status of every session up to today. Returns the weeks with statuses filled in."""
    on = on or today()
    t = on.isoformat()
    apply_swaps(plan, conn)
    first, last = plan["_weeks"][0]["start"], plan["race_date"]
    runs, others = activities(conn, first, last)
    overrides = {(r["date"], r["slot"]): r["status"] for r in conn.execute("SELECT * FROM plan_override")}
    pushed = {(r["date"], r["slot"]) for r in conn.execute("SELECT date, slot FROM plan_pushed")}

    for w in plan["_weeks"]:
        week_end = (date.fromisoformat(w["start"]) + timedelta(days=6)).isoformat()
        run_days = {s["date"] for s in w["sessions"] if s["kind"] in ("run", "race")}
        for s in w["sessions"]:
            s["text"] = session_text(s, plan)
            if s.get("steps"):
                s["steps_text"] = steps_to_text(s["steps"])
                if len(s["steps"]) == 1 and "run" in s["steps"][0]:
                    s["simple_pace"] = s["steps"][0].get("pace", "easy")
            s["pushed"] = (s["date"], s["slot"]) in pushed
            s["future"] = s["date"] > t
            s["today"] = s["date"] == t
            s["actual"] = None
            s["status"] = "upcoming" if s["future"] else "pending"
            day_runs = runs.get(s["date"], [])
            day_other = others.get(s["date"], [])
            if s["kind"] == "rest":
                s["status"] = "rest"
            elif s["kind"] in ("run", "race"):
                free = [r for r in day_runs if not r["used"]]
                if free:
                    for r in free:
                        r["used"] = True
                    s["actual"] = run_summary(free)
                    ratio = s["actual"]["km"] / s["km"] if s.get("km") else 1
                    s["status"] = "done" if ratio >= 0.8 else "partial" if ratio >= 0.4 else "short"
                elif s["date"] < t:
                    s["status"] = "missed"
            elif s["kind"] in ("bike", "cross"):
                b = [a for a in day_other if a["kind"] == "bike"]
                if b:
                    mins = sum(a["min"] for a in b)
                    s["actual"] = {"min": round(mins), "ids": [a["id"] for a in b]}
                    s["status"] = "done" if mins >= 0.6 * s["min"] else "partial"
                elif s["date"] not in run_days and any(not r["used"] for r in day_runs):
                    for r in day_runs:
                        r["used"] = True
                    s["actual"] = run_summary(day_runs)
                    s["status"] = "swapped"   # ran instead of biking; the run counts towards the week
                elif s["date"] < t:
                    s["status"] = "missed"
            elif s["kind"] == "strength":
                st = [a for a in day_other if a["kind"] == "strength"]
                if st:
                    s["actual"] = {"min": round(sum(a["min"] for a in st)), "ids": [a["id"] for a in st]}
                    s["status"] = "done"
                elif s["date"] < t:
                    s["status"] = "unlogged"   # most people don't record gym work; tick it by hand

        # runs done on a different day of the same week count for a missed run session
        spare = [(d, r) for d, rs in runs.items() if w["start"] <= d <= week_end for r in rs
                 if not r["used"] and d not in run_days]
        for s in [s for s in w["sessions"] if s["kind"] == "run" and s["status"] == "missed"]:
            best = min((x for x in spare if not x[1]["used"] and x[1]["km"] >= 0.6 * (s.get("km") or 0)),
                       key=lambda x: abs((date.fromisoformat(x[0]) - date.fromisoformat(s["date"])).days), default=None)
            if best:
                best[1]["used"] = True
                s["actual"] = {**run_summary([best[1]]), "moved_to": best[0]}
                s["status"] = "moved"

        for s in w["sessions"]:
            o = overrides.get((s["orig"], s["orig_slot"]))
            if o:
                s["status"], s["override"] = o, True

        week_runs = [r for d, rs in runs.items() if w["start"] <= d <= week_end for r in rs]
        week_other = [a for d, xs in others.items() if w["start"] <= d <= week_end for a in xs]
        w["actual_km"] = round(sum(r["km"] for r in week_runs), 1)
        w["bike_min"] = round(sum(a["min"] for a in week_other if a["kind"] == "bike"))
        w["current"] = w["start"] <= t <= week_end
        w["past"] = week_end < t
        countable = [s for s in w["sessions"] if s["kind"] != "rest" and s["date"] <= t]
        w["done"] = sum(1 for s in countable if s["status"] in ("done", "moved", "swapped"))
        w["due"] = len(countable)
    return plan["_weeks"]


# ---------- injury check-ins ----------

def checkins(conn, limit=60):
    return [dict(r) for r in conn.execute("SELECT date, pain, settled, note FROM plan_checkin ORDER BY date DESC LIMIT ?", (limit,))]


def level(c, rules):
    if c["pain"] > rules["amber_max"]:
        return "red"
    if c["pain"] > rules["green_max"] or not c["settled"]:
        return "amber"
    return "green"


def gate(plan, conn, on=None):
    on = on or today()
    rules = plan["pain_rules"]
    recent = [c for c in checkins(conn) if c["date"] <= on.isoformat()]
    for c in recent:
        c["level"] = level(c, rules)
    last = recent[0] if recent else None
    stale = (not last) or (on - date.fromisoformat(last["date"])).days > 7
    lv = "unknown" if stale else last["level"]
    two_weeks = [c for c in recent if (on - date.fromisoformat(c["date"])).days < 14]
    return {"level": lv, "last": last, "advice": rules.get(lv, "No check-in this week. Log one after your next run."),
            "greens_14d": sum(1 for c in two_weeks if c["level"] == "green"),
            "non_green_14d": sum(1 for c in two_weeks if c["level"] != "green"),
            "history": recent[:28]}


def save_checkin(conn, day, pain, settled, note=""):
    pain = int(pain)
    if not 0 <= pain <= 10:
        raise ValueError("pain must be 0-10")
    with conn:
        conn.execute("INSERT OR REPLACE INTO plan_checkin (date, pain, settled, note, created) VALUES (?, ?, ?, ?, ?)",
                     (day, pain, 1 if settled else 0, (note or "")[:300], datetime.now(timezone.utc).isoformat(timespec="seconds")))


def save_override(conn, day, slot, status):
    with conn:
        if status == "auto":
            conn.execute("DELETE FROM plan_override WHERE date = ? AND slot = ?", (day, int(slot)))
        elif status in ("done", "skipped"):
            conn.execute("INSERT OR REPLACE INTO plan_override (date, slot, status) VALUES (?, ?, ?)", (day, int(slot), status))
        else:
            raise ValueError("status must be done, skipped or auto")


# ---------- everything the page needs ----------

def page_data(conn, plan=None, on=None):
    plan = plan or load_plan()
    on = on or today()
    weeks = evaluate(plan, conn, on)
    g = gate(plan, conn, on)
    cur = next((i for i, w in enumerate(weeks) if w["current"]), None)
    if cur is not None and g["level"] == "amber" and cur > 0:
        weeks[cur]["adjusted_km"] = weeks[cur - 1]["target_km"]
    race = date.fromisoformat(plan["race_date"])
    goal = sum(int(x) * m for x, m in zip(plan["goal"].split(":"), (3600, 60, 1)))
    alt_until = max((w["start"] for w in weeks if w.get("has_alt")), default=None)
    return {"mode": plan.get("_mode", "normal"), "alt_available": bool(alt_until and alt_until >= (on - timedelta(days=6)).isoformat()),
            "name": plan["name"], "race_date": plan["race_date"], "goal": plan["goal"],
            "goal_pace": fmt_pace(goal / float(plan.get("distance_km", 42.195))), "days_to_race": (race - on).days, "today": on.isoformat(),
            "paces": plan["paces"], "pain_rules": plan["pain_rules"], "strength": plan["strength"],
            "weeks": weeks, "current": cur, "gate": g}


# ---------- Garmin workouts ----------

def _target_pace(plan, key):
    lo, hi = (pace_seconds(x) for x in plan["paces"][key])
    slow, fast = max(lo, hi), min(lo, hi)
    return ({"workoutTargetTypeId": 6, "workoutTargetTypeKey": "pace.zone", "displayOrder": 6},
            round(1000 / slow, 4), round(1000 / fast, 4))


NO_TARGET = {"workoutTargetTypeId": 1, "workoutTargetTypeKey": "no.target", "displayOrder": 1}
STEP = {"warmup": (1, 1), "cooldown": (2, 2), "interval": (3, 3), "recovery": (4, 4)}
END_TIME = {"conditionTypeId": 2, "conditionTypeKey": "time", "displayOrder": 2, "displayable": True}
END_DIST = {"conditionTypeId": 3, "conditionTypeKey": "distance", "displayOrder": 3, "displayable": True}
END_ITER = {"conditionTypeId": 7, "conditionTypeKey": "iterations", "displayOrder": 7, "displayable": False}


class _Counter:
    def __init__(self):
        self.n = 0

    def __call__(self):
        self.n += 1
        return self.n


def _step(order, kind, end, value, target=None, lo=None, hi=None, zone=None, note=None):
    tid, disp = STEP[kind]
    d = {"type": "ExecutableStepDTO", "stepOrder": order,
         "stepType": {"stepTypeId": tid, "stepTypeKey": kind, "displayOrder": disp},
         "endCondition": end, "endConditionValue": float(value), "targetType": target or NO_TARGET}
    if lo is not None:
        d["targetValueOne"], d["targetValueTwo"] = lo, hi
    if zone is not None:
        d["zoneNumber"] = zone
    if note:
        d["description"] = note[:100]
    return d


def _garmin_steps(steps, plan, order):
    out, secs = [], 0.0
    for s in steps:
        if "rep" in s:
            o = order()
            kids, ks = _garmin_steps(s["of"], plan, order)
            out.append({"type": "RepeatGroupDTO", "stepOrder": o,
                        "stepType": {"stepTypeId": 6, "stepTypeKey": "repeat", "displayOrder": 6},
                        "numberOfIterations": s["rep"], "workoutSteps": kids, "endCondition": END_ITER,
                        "endConditionValue": float(s["rep"]), "smartRepeat": False,
                        "skipLastRestStep": len(s["of"]) > 1 and "rec_s" in s["of"][-1]})
            secs += ks * s["rep"]
        elif "strides" in s:
            o = order()
            kids = [_step(order(), "interval", END_TIME, 20, note="Stride: smooth and fast"), _step(order(), "recovery", END_TIME, 60)]
            out.append({"type": "RepeatGroupDTO", "stepOrder": o,
                        "stepType": {"stepTypeId": 6, "stepTypeKey": "repeat", "displayOrder": 6},
                        "numberOfIterations": s["strides"], "workoutSteps": kids, "endCondition": END_ITER,
                        "endConditionValue": float(s["strides"]), "smartRepeat": False, "skipLastRestStep": True})
            secs += 80 * s["strides"]
        elif "rec_s" in s:
            out.append(_step(order(), "recovery", END_TIME, s["rec_s"]))
            secs += s["rec_s"]
        elif "wu_min" in s or "cd_min" in s:
            mins = s.get("wu_min", s.get("cd_min"))
            out.append(_step(order(), "warmup" if "wu_min" in s else "cooldown", END_TIME, mins * 60))
            secs += mins * 60
        elif "wu" in s or "cd" in s:
            km = s.get("wu", s.get("cd"))
            out.append(_step(order(), "warmup" if "wu" in s else "cooldown", END_DIST, km * 1000))
            secs += km * pace_seconds(plan["paces"]["easy"][1])
        else:
            p = s.get("pace", "easy")
            tgt, lo, hi = _target_pace(plan, p)
            sec_per_km = (pace_seconds(plan["paces"][p][0]) + pace_seconds(plan["paces"][p][1])) / 2
            if "min" in s:
                out.append(_step(order(), "interval", END_TIME, s["min"] * 60, tgt, lo, hi))
                secs += s["min"] * 60
            else:
                out.append(_step(order(), "interval", END_DIST, s["run"] * 1000, tgt, lo, hi))
                secs += s["run"] * sec_per_km
    return out, secs


def workout_name(week, s):
    dow = DOW_NAME[date.fromisoformat(s["date"]).weekday()]
    label = week["label"] if week["label"].startswith("P") else "W" + week["label"]
    return f"{NAME_PREFIX} {label} {dow}: {s['title']}"[:80]


def garmin_workout(plan, week, s):
    """Garmin Connect workout JSON for one session, or None if it isn't something a watch can guide."""
    if s.get("nopush"):
        return None   # club runs and club track sessions: the club sets the session
    order = _Counter()
    desc = s.get("desc", "")
    if s["kind"] in ("run", "race"):
        sport = {"sportTypeId": 1, "sportTypeKey": "running", "displayOrder": 1}
        steps, secs = _garmin_steps(s["steps"], plan, order)
        paces = sorted({x.get("pace") for x in _flat(s["steps"]) if x.get("pace") not in (None, "easy", "long", "recovery")})
        if paces:
            desc += " Paces: " + ", ".join(f"{p} {pace_range(plan, p)}" for p in paces) + "."
    elif s["kind"] == "bike":
        sport = {"sportTypeId": 2, "sportTypeKey": "cycling", "displayOrder": 2}
        hr2 = {"workoutTargetTypeId": 4, "workoutTargetTypeKey": "heart.rate.zone", "displayOrder": 4}
        steps = [_step(order(), "interval", END_TIME, s["min"] * 60, hr2, zone=2)]
        secs = s["min"] * 60
    else:
        return None
    return {"workoutName": workout_name(week, s), "description": desc.strip()[:500], "sportType": sport,
            "estimatedDurationInSecs": int(secs),
            "workoutSegments": [{"segmentOrder": 1, "sportType": sport, "workoutSteps": steps}]}


def _flat(steps):
    for s in steps:
        if "rep" in s:
            yield from _flat(s["of"])
        else:
            yield s


def _hash(day, w):
    return hashlib.sha1((day + json.dumps(w, sort_keys=True)).encode()).hexdigest()[:16]


def push(client, conn, plan, days=7, on=None, log=print):
    """Make sure every run/bike session from today to today+days is on the Garmin calendar.
    Re-sends a session if plan.json changed it. Returns (sent, unchanged, failed)."""
    on = on or today()
    apply_swaps(plan, conn)
    end = (on + timedelta(days=days - 1)).isoformat()
    done = {(r["date"], r["slot"]): dict(r) for r in conn.execute("SELECT * FROM plan_pushed")}
    sent = same = failed = 0
    wanted = set()
    for w in plan["_weeks"]:
        for s in w["sessions"]:
            if not (on.isoformat() <= s["date"] <= end):
                continue
            wk = garmin_workout(plan, w, s)
            if not wk:
                continue
            h = _hash(s["date"], wk)
            wanted.add((s["date"], s["slot"]))
            old = done.get((s["date"], s["slot"]))
            if old and old["hash"] == h:
                same += 1
                continue
            try:
                if old:
                    _remove(client, old)
                res = client.upload_workout(wk)
                wid = res.get("workoutId")
                if not wid:
                    raise RuntimeError(f"Garmin didn't return a workout id: {str(res)[:200]}")
                if not hasattr(client, "schedule_workout"):
                    raise RuntimeError("your garminconnect is too old to schedule workouts: pip install --upgrade garminconnect")
                sch = client.schedule_workout(wid, s["date"]) or {}
                sid = sch.get("workoutScheduleId") or sch.get("scheduleId") or sch.get("id")
                with conn:
                    conn.execute("INSERT OR REPLACE INTO plan_pushed VALUES (?, ?, ?, ?, ?, ?)",
                                 (s["date"], s["slot"], h, wid, sid, datetime.now(timezone.utc).isoformat(timespec="seconds")))
                sent += 1
                log(f"  sent {s['date']}: {wk['workoutName']}")
            except Exception as e:
                failed += 1
                log(f"  couldn't send {s['date']} {s['title']}: {e}")
    # workouts left on days that are now rest days (after a swap) come off the calendar
    for key, row in done.items():
        if on.isoformat() <= key[0] <= end and key not in wanted:
            _remove(client, row)
            with conn:
                conn.execute("DELETE FROM plan_pushed WHERE date = ? AND slot = ?", key)
            log(f"  removed {key[0]} (day changed)")
    return sent, same, failed


def _remove(client, row):
    if row.get("schedule_id") and hasattr(client, "unschedule_workout"):
        try:
            client.unschedule_workout(row["schedule_id"])
        except Exception:
            pass
    if row.get("workout_id") and hasattr(client, "delete_workout"):
        try:
            client.delete_workout(row["workout_id"])
        except Exception:
            pass


def unpush(client, conn, on=None, log=print):
    on = (on or today()).isoformat()
    rows = [dict(r) for r in conn.execute("SELECT * FROM plan_pushed WHERE date >= ?", (on,))]
    for r in rows:
        _remove(client, r)
        with conn:
            conn.execute("DELETE FROM plan_pushed WHERE date = ? AND slot = ?", (r["date"], r["slot"]))
        log(f"  removed {r['date']}")
    return len(rows)


# ---------- command line ----------

ICON = {"done": "✓", "moved": "✓", "swapped": "✓", "partial": "◐", "short": "◔", "missed": "✗", "skipped": "–",
        "unlogged": "?", "pending": "·", "upcoming": " ", "rest": " "}


def cmd_show(_a):
    d = page_data(db())
    i = d["current"]
    print(f"{d['name']}: {d['days_to_race']} days to go. Goal {d['goal']} ({d['goal_pace']}/km).")
    g = d["gate"]
    print(f"Injury check-in: {g['level'].upper()}. {g['advice']}")
    if i is None:
        print("Today is outside the plan.")
        return
    w = d["weeks"][i]
    print(f"\nWeek {w['label']} ({w['phase']}), from {w['start']}: {w['actual_km']:.1f} of {w['target_km']:.0f} km. {w['focus']}")
    for s in w["sessions"]:
        day = DOW_NAME[date.fromisoformat(s["date"]).weekday()]
        extra = f"  [{s['actual']['km']:.1f} km @ {s['actual']['pace']}]" if s.get("actual") and "km" in s["actual"] else ""
        print(f"  {ICON.get(s['status'], ' ')} {day} {s['title']}{extra}")
        if s.get("text") and s["kind"] in ("run", "race") and s.get("steps") and len(s["steps"]) > 1:
            print(f"        {s['text']}")


def cmd_push(a):
    import garmin_sync
    client = garmin_sync.get_client()
    sent, same, failed = push(client, db(), load_plan(), days=a.days)
    print(f"Sent {sent}, already there {same}, failed {failed}. Your watch picks them up at its next sync.")


def cmd_swap(a):
    plan = load_plan()
    save_swap(db(), plan, a.a, a.b)
    print(f"Swapped {a.a} and {a.b}. Run  python plan.py push  to update Garmin (the server does it by itself).")


def cmd_unswap(a):
    n = reset_swaps(db(), load_plan(), a.day)
    print(f"Undid {n} swap{'s' if n != 1 else ''} in that week.")


def cmd_mode(a):
    set_mode(db(), a.mode)
    print(f"Plan mode: {a.mode}. Run  python plan.py push  to update Garmin (the server does it by itself).")


def cmd_unpush(_a):
    import garmin_sync
    n = unpush(garmin_sync.get_client(), db())
    print(f"Removed {n} upcoming workouts from Garmin.")


def cmd_checkin(a):
    save_checkin(db(), a.date or today().isoformat(), a.pain, a.settled, a.note)
    g = gate(load_plan(), db())
    print(f"Saved. Status: {g['level'].upper()}. {g['advice']}")


def cmd_preview(a):
    plan = load_plan()
    w, s = find_session(plan, a.week, a.day)
    print(json.dumps(garmin_workout(plan, w, s), indent=1))


def main():
    p = argparse.ArgumentParser(description="Marathon training plan.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show").set_defaults(fn=cmd_show)
    s = sub.add_parser("push")
    s.add_argument("--days", type=int, default=7)
    s.set_defaults(fn=cmd_push)
    sub.add_parser("unpush").set_defaults(fn=cmd_unpush)
    m = sub.add_parser("mode", help="normal, or alt for every-other-day running where the plan has it")
    m.add_argument("mode", choices=["normal", "alt"])
    m.set_defaults(fn=cmd_mode)
    w = sub.add_parser("swap")
    w.add_argument("a", help="YYYY-MM-DD")
    w.add_argument("b", help="YYYY-MM-DD")
    w.set_defaults(fn=cmd_swap)
    u = sub.add_parser("unswap")
    u.add_argument("day", help="any date in the week, YYYY-MM-DD")
    u.set_defaults(fn=cmd_unswap)
    c = sub.add_parser("checkin")
    c.add_argument("pain", type=int, help="pain score, 0-10")
    c.add_argument("--settled", action="store_true", help="settled by the next morning")
    c.add_argument("--date", help="YYYY-MM-DD (default today)")
    c.add_argument("--note", default="")
    c.set_defaults(fn=cmd_checkin)
    v = sub.add_parser("preview")
    v.add_argument("week")
    v.add_argument("day")
    v.set_defaults(fn=cmd_preview)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
