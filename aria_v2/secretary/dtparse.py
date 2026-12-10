"""Natural-language date/time parsing with NO silent guessing.

If something is ambiguous ("friday" when today is Friday, "at 5" with no am/pm, a time that has already
passed today) the result carries a `question` for Aria to ask you instead of picking an answer.
Day-first (UK) order is used for numeric dates like 03/04, and the reading is reported in `note`."""
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta

WEEKDAYS = {"monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2,
            "thursday": 3, "thu": 3, "thur": 3, "thurs": 3, "friday": 4, "fri": 4, "saturday": 5,
            "sat": 5, "sunday": 6, "sun": 6}
MONTHS = {"january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4,
          "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8, "september": 9,
          "sep": 9, "sept": 9, "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12}
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


@dataclass
class Parsed:
    dt: datetime = None
    date_only: bool = False
    note: str = ""       # an interpretation worth telling the user about
    question: str = ""   # ambiguity: ask the user this, don't guess
    error: str = ""      # could not understand

    @property
    def ok(self):
        return self.dt is not None and not self.question and not self.error


def _local(naive):
    return naive.astimezone()


def _iso(d):
    return d.strftime("%Y-%m-%d")


def format_dt(dt, date_only=False):
    dt = dt.astimezone()
    return dt.strftime("%a %d %b %Y") if date_only else dt.strftime("%a %d %b %Y, %H:%M")


def _take_time(s):
    """Return (remaining_text, (hour, minute) | None, question_or_None)."""
    m = re.search(r"\b(noon|midday|midnight)\b", s)
    if m:
        return s.replace(m.group(0), " "), (12 if m.group(1) != "midnight" else 0, 0), None
    m = re.search(r"\b(\d{1,2}):(\d{2})\s*(am|pm)?\b", s)
    if m:
        h, mi, mer = int(m.group(1)), int(m.group(2)), m.group(3)
        rest = s.replace(m.group(0), " ")
        if mi > 59 or h > 23:
            return rest, None, f"'{m.group(0)}' isn't a valid time - what time did you mean?"
        if mer:
            if not 1 <= h <= 12:
                return rest, None, f"'{m.group(0)}' isn't a valid time - what time did you mean?"
            h = (0 if h == 12 else h) + (12 if mer == "pm" else 0)
        elif 1 <= h <= 12 and not m.group(1).startswith("0"):
            return rest, None, f"Is {h}:{mi:02d} am or pm?"
        return rest, (h, mi), None
    m = re.search(r"\b(\d{1,2})\s*(am|pm)\b", s)
    if m:
        h, mer = int(m.group(1)), m.group(2)
        if not 1 <= h <= 12:
            return s.replace(m.group(0), " "), None, f"'{m.group(0)}' isn't a valid time - what time did you mean?"
        return s.replace(m.group(0), " "), ((0 if h == 12 else h) + (12 if mer == "pm" else 0), 0), None
    m = re.search(r"\bat (\d{1,2})\b(?!\s*(?:st|nd|rd|th|/))", s)
    if m:
        h = int(m.group(1))
        rest = s.replace(m.group(0), " ")
        if h > 23:
            return rest, None, f"'{m.group(0)}' isn't a valid time - what time did you mean?"
        if 13 <= h <= 23 or h == 0:
            return rest, (h, 0), None
        return rest, None, f"At {h} - morning or evening (am or pm)?"
    return s, None, None


def parse(text, now=None):
    now = (now or datetime.now()).astimezone()
    today = now.replace(tzinfo=None).date()
    now_naive = now.replace(tzinfo=None)
    raw = (text or "").strip()
    if not raw:
        return Parsed(error="No date or time was given.")

    # 1) ISO 8601
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        only = len(raw) == 10
        return Parsed(dt=dt.astimezone() if dt.tzinfo is None else dt, date_only=only)
    except ValueError:
        pass

    s = " ".join(raw.lower().replace(",", " ").split())

    # 2) relative: "in 2 hours", "in half an hour", "in a week"
    m = re.fullmatch(r"in (?:about |around )?(an?|half an?|\d+(?:\.\d+)?) ?(minutes?|mins?|hours?|hrs?|days?|weeks?)", s)
    if m:
        amt = {"a": 1.0, "an": 1.0, "half a": 0.5, "half an": 0.5}.get(m.group(1)) or float(m.group(1))
        unit = m.group(2)[0]
        delta = {"m": timedelta(minutes=amt), "h": timedelta(hours=amt), "d": timedelta(days=amt),
                 "w": timedelta(weeks=amt)}[unit]
        return Parsed(dt=now + delta)

    # 3) time of day, then date phrase
    rest, tm, tq = _take_time(s)
    if tq:
        return Parsed(question=tq)
    rest = " ".join(w for w in rest.split() if w not in {"on", "by", "at", "for", "the", "due", "around", "about"})

    note, target = "", None
    wk = re.fullmatch(r"(this |next )?(" + "|".join(WEEKDAYS) + r")", rest)
    dm = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?(?: of)? (" + "|".join(MONTHS) + r")(?: (\d{4}))?", rest)
    md = re.fullmatch(r"(" + "|".join(MONTHS) + r") (\d{1,2})(?:st|nd|rd|th)?(?: (\d{4}))?", rest)
    num = re.fullmatch(r"(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?", rest)

    if rest == "":
        target = None
    elif rest in ("today", "tonight"):
        target = today
        if rest == "tonight" and tm is None:
            return Parsed(question="What time tonight?")
    elif rest in ("tomorrow", "tmr", "tmrw"):
        target = today + timedelta(days=1)
    elif rest == "day after tomorrow":
        target = today + timedelta(days=2)
    elif wk:
        qual, wd = (wk.group(1) or "").strip(), WEEKDAYS[wk.group(2)]
        delta = (wd - today.weekday()) % 7
        name = DAY_NAMES[wd]
        if qual == "this":
            target = today + timedelta(days=delta)
        elif qual == "next":
            first = today + timedelta(days=delta if delta else 7)
            if (first - today).days >= 7:
                target = first
            else:
                return Parsed(question=f"By 'next {name}' do you mean {_iso(first)} (this coming {name}) "
                                       f"or {_iso(first + timedelta(days=7))} (the one after)?")
        elif delta == 0:
            return Parsed(question=f"Today is {name}. Do you mean today ({_iso(today)}) "
                                   f"or next {name} ({_iso(today + timedelta(days=7))})?")
        else:
            target = today + timedelta(days=delta)
    elif dm or md or num:
        try:
            if dm:
                day, mon, yr = int(dm.group(1)), MONTHS[dm.group(2)], dm.group(3)
            elif md:
                mon, day, yr = MONTHS[md.group(1)], int(md.group(2)), md.group(3)
            else:
                day, mon, yr = int(num.group(1)), int(num.group(2)), num.group(3)
                if yr and len(yr) == 2:
                    yr = "20" + yr
                if day <= 12 and mon <= 12 and day != mon:
                    note = f"I read {rest} as day/month (UK order)."
            if yr:
                target = date(int(yr), mon, day)
            else:
                target = date(today.year, mon, day)
                if target < today:
                    target = date(today.year + 1, mon, day)
                    note = (note + " " if note else "") + f"No year given, so I assumed {target.year}."
        except ValueError:
            return Parsed(error=f"'{rest}' isn't a real calendar date.")
    else:
        return Parsed(error=f"I couldn't understand '{rest}' as a date.")

    if target is None and tm is None:
        return Parsed(error="No date or time was found.")
    if tm is None:
        return Parsed(dt=_local(datetime.combine(target, datetime.min.time())), date_only=True, note=note)
    when = datetime.combine(target or today, datetime.min.time()).replace(hour=tm[0], minute=tm[1])
    if when <= now_naive:
        if target is None or target == today:
            tomorrow = when + timedelta(days=1)
            return Parsed(question=f"{when.strftime('%H:%M')} today has already passed. Did you mean tomorrow "
                                   f"({tomorrow.strftime('%a %d %b')} at {tomorrow.strftime('%H:%M')})?")
        return Parsed(error=f"{format_dt(_local(when))} is in the past.")
    return Parsed(dt=_local(when), note=note)


def parse_clock(text):
    """'7:30am' / '19:00' / 'noon' -> ((hour, minute), None) or (None, question)."""
    t = " ".join(str(text).lower().split())
    if re.fullmatch(r"\d{1,2}", t):
        t = "at " + t
    rest, tm, q = _take_time(" " + t + " ")
    if q:
        return None, q
    if tm is None or rest.strip():
        return None, f"I couldn't read '{text}' as a time of day (try 07:30 or 7:30am)."
    return tm, None
