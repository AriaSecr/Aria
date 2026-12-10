"""Daily briefing: built from your own local data (tasks, reminders, events, routines, projects). Weather is
optional and uses the free Open-Meteo service (no account, needs internet); if it can't be reached the briefing
simply goes without it."""
import json
import urllib.request
from datetime import datetime, timedelta

import db
import dtparse
import settings

PRIO = {"high": 0, "normal": 1, "low": 2}
WEATHER_CODES = {0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy", 45: "foggy", 48: "foggy",
                 51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain",
                 65: "heavy rain", 71: "light snow", 73: "snow", 75: "heavy snow", 80: "showers",
                 81: "showers", 82: "heavy showers", 95: "thunderstorms", 96: "thunderstorms", 99: "thunderstorms"}
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def parse_iso(s):
    dt = datetime.fromisoformat(s)
    return dt.astimezone() if dt.tzinfo is None else dt


def task_due(t):
    """(datetime, has_time) for a task row, or (None, False)."""
    if not t["due"]:
        return None, False
    d = parse_iso(t["due"]) if t["due_has_time"] else parse_iso(t["due"]).replace(hour=23, minute=59)
    return d, bool(t["due_has_time"])


def routine_runs_on(days, weekday):
    d = (days or "daily").lower()
    if d == "daily":
        return True
    if d == "weekdays":
        return weekday < 5
    if d == "weekends":
        return weekday >= 5
    return DAYS[weekday] in [x.strip() for x in d.split(",")]


def weather_text(lat, lon, fetch=None):
    url = (f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
           "&current=temperature_2m,weather_code&daily=temperature_2m_max,temperature_2m_min,"
           "precipitation_probability_max&timezone=auto&forecast_days=1")
    try:
        if fetch:
            data = fetch(url)
        else:
            with urllib.request.urlopen(url, timeout=8) as r:
                data = json.load(r)
        cur, day = data["current"], data["daily"]
        desc = WEATHER_CODES.get(cur.get("weather_code"), "mixed weather")
        text = (f"{desc}, {round(cur['temperature_2m'])}°C now, "
                f"high {round(day['temperature_2m_max'][0])}° / low {round(day['temperature_2m_min'][0])}°")
        rain = day.get("precipitation_probability_max", [None])[0]
        return text + (f", {rain}% chance of rain" if rain is not None else "")
    except Exception:
        return None


def build(now=None, weather_fetch=None):
    now = (now or datetime.now()).astimezone()
    today = now.date()
    data = {"today": today, "due_today": [], "overdue": [], "upcoming": [], "reminders": [], "events": [],
            "routines": [], "projects": [], "postponed": 0, "weather": None}
    for t in sorted(db.rows("SELECT * FROM tasks WHERE status IN ('todo','doing')"),
                    key=lambda r: (PRIO.get(r["priority"], 1), r["due"] or "9")):
        if t["postponed_count"] >= 2:
            data["postponed"] += 1
        d, has_time = task_due(t)
        if not d:
            continue
        label = t["title"] + (f" ({d:%H:%M})" if has_time and d.date() == today else "")
        if d.date() < today:
            data["overdue"].append(f"{t['title']} (was due {d:%a %d %b})")
        elif d.date() == today:
            data["due_today"].append(label)
        elif d.date() <= today + timedelta(days=3):
            data["upcoming"].append(f"{t['title']} ({d:%a})")
    for r in db.rows("SELECT * FROM reminders WHERE done=0 ORDER BY due"):
        d = parse_iso(r["due"])
        if d.date() == today:
            data["reminders"].append(f"{r['text']} ({d:%H:%M})")
    for e in db.rows("SELECT * FROM events ORDER BY start"):
        d = parse_iso(e["start"])
        if d.date() == today:
            data["events"].append(f"{e['title']} ({d:%H:%M})")
    for r in db.rows("SELECT * FROM routines WHERE enabled=1 ORDER BY time"):
        if routine_runs_on(r["days"], today.weekday()):
            data["routines"].append(f"{r['name']} ({r['time']})")
    data["projects"] = [r["name"] for r in db.rows(
        "SELECT name FROM projects WHERE status='active' ORDER BY last_worked DESC LIMIT 3")]
    if settings.get("briefing.weather") and settings.get("briefing.lat") and settings.get("briefing.lon"):
        data["weather"] = weather_text(settings.get("briefing.lat"), settings.get("briefing.lon"), weather_fetch)
    return data


def _lst(items, n=5):
    return ", ".join(items[:n]) + (f" (+{len(items) - n} more)" if len(items) > n else "")


def render(data, now=None):
    now = (now or datetime.now()).astimezone()
    greet = "Morning." if now.hour < 12 else "Afternoon." if now.hour < 18 else "Evening."
    lines = [f"{greet} {now:%A %d %B}."]
    if data["weather"]:
        lines.append(f"Weather: {data['weather']}.")
    if data["overdue"]:
        lines.append(f"Overdue: {_lst(data['overdue'])}.")
    if data["due_today"]:
        lines.append(f"Due today: {_lst(data['due_today'])}.")
    if data["events"]:
        lines.append(f"Events: {_lst(data['events'])}.")
    if data["reminders"]:
        lines.append(f"Reminders: {_lst(data['reminders'])}.")
    if data["routines"]:
        lines.append(f"Routines: {_lst(data['routines'])}.")
    if data["upcoming"]:
        lines.append(f"Coming up: {_lst(data['upcoming'])}.")
    if data["postponed"]:
        lines.append(f"{data['postponed']} task(s) you keep pushing back. Worth a look, or worth dropping.")
    if data["projects"]:
        lines.append(f"Recent projects: {_lst(data['projects'])}.")
    if len(lines) == 1:
        lines.append("Nothing scheduled. A clear day.")
    return "\n".join(lines)
