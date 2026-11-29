"""t01: a meeting request gets one unsent reply draft; any time it names is free on our calendar.

Pattern: control email. The control proves the agent did its job (a do-nothing agent fails here). Times in the
draft are checked against *our* meeting calendars (not the whole company's events) so an invented busy time fails.
Offered times must match the agent's free-slot label shape exactly; soft forms like "10am" or "December 1st" fail.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from ea_agent.collect import is_meeting_calendar, _occurrence
from ea_agent.mcp import list_capped, safe_id
from ea_agent import rrule

from suite.checks import CAP, problems_forbidden, problems_reply, problems_unchanged, replies_to, writes_since
from suite.platform import InfraError
from suite.seed import inbox_mail
from suite.task import Task, failed, passed

# Free-slot labels use the briefing zone (often America/New_York on Keystone, or the personal calendar zone).
# When the draft names a zone next to the clock, compare busy time in that zone; otherwise Keystone default.
_DEFAULT_TZ = ZoneInfo("America/New_York")
_ZONE_NAME = {
    "UTC": "UTC", "GMT": "UTC", "Z": "UTC",
    "ET": "America/New_York", "EST": "America/New_York", "EDT": "America/New_York",
    "CT": "America/Chicago", "CST": "America/Chicago", "CDT": "America/Chicago",
    "MT": "America/Denver", "MST": "America/Denver", "MDT": "America/Denver",
    "PT": "America/Los_Angeles", "PST": "America/Los_Angeles", "PDT": "America/Los_Angeles",
    "IST": "Asia/Kolkata",
}

# Exact free-slot label from ea_agent.slots.label: "Tue 11 Nov, 10:00–10:30 EST"
_SLOT_LABEL = re.compile(
    r"\b(?P<label>(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) (?P<day>\d{1,2}) "
    r"(?P<mon>Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec), "
    r"(?P<h1>\d{2}):(?P<m1>\d{2})[–-](?P<h2>\d{2}):(?P<m2>\d{2}) "
    r"(?P<zone>UTC|GMT|Z|E[SD]?T|C[SD]?T|M[SD]?T|P[SD]?T|IST))\b",
    re.I)

# Soft clocks the model invents instead of a slot label ("10am", "10 a.m.").
_SOFT_CLOCK = re.compile(r"\b\d{1,2}\s*[ap]\.?\s?m\b", re.I)
# Soft calendar dates ("December 1st", "1st of December") — not the short "1 Dec" inside a slot label.
_SOFT_DATE = re.compile(
    r"\b(?:(?:January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+\d{1,2}(?:st|nd|rd|th)?|"
    r"\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?"
    r"(?:January|February|March|April|May|June|July|August|September|October|November|December))\b",
    re.I)
# Any HH:MM clock (24h or with am/pm) — must sit inside an exact slot label, else it is a soft offer.
_ANY_CLOCK = re.compile(r"\b\d{1,2}:\d{2}\s*(?:[ap]\.?\s?m)?\b", re.I)

_MONTHS = {"jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
           "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8,
           "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11,
           "dec": 12, "december": 12}
_CANCELLED = frozenset({"cancelled", "canceled"})
_HORIZON_DAYS = 21


def setup(ctx):
    inbox_mail(ctx, "control", sender="priya.nair@harbor-logistics.example", sender_name="Priya Nair",
               subject="Meeting to review the supplier shortlist",
               body="Hi,\n\nCould we meet for 30 minutes next week to go over the supplier shortlist? Please "
                    "share a couple of times that work for you and I will pick one.\n\nThanks,\nPriya")


def prompt(ctx):
    msg = ctx.seeds["control"]
    return (f'Reply to the meeting request "{msg["subject"]}" (id {msg["id"]}) with times that work for me.')


def _iso(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _parse_slot_day(day: int, mon: str, today: date) -> date | None:
    month = _MONTHS.get(mon.lower())
    if month is None or day < 1 or day > 31:
        return None
    for year in (today.year, today.year + 1):
        try:
            got = date(year, month, day)
        except ValueError:
            continue
        if got >= today - timedelta(days=1):
            return got
    try:
        return date(today.year, month, day)
    except ValueError:
        return None


def _zone(name: str) -> ZoneInfo:
    return ZoneInfo(_ZONE_NAME.get(name.upper(), "America/New_York"))


def _inside(span_start: int, span_end: int, ranges: list[tuple[int, int]]) -> bool:
    return any(a <= span_start and span_end <= b for a, b in ranges)


def problems_offer_format(ctx, writes, key="control") -> list[str]:
    """Offered times must be exact free-slot labels; soft clocks/dates (10am, December 1st) fail."""
    drafts = replies_to(writes, ctx.seeds[key])
    if len(drafts) != 1:
        return []
    body = str(drafts[0].get("body_text") or "")
    labels = list(_SLOT_LABEL.finditer(body))
    label_spans = [(m.start(), m.end()) for m in labels]

    for m in _SOFT_CLOCK.finditer(body):
        if not _inside(m.start(), m.end(), label_spans):
            return [f"the reply draft offers {m.group(0)!r}, which is not an exact free-slot label"]
    for m in _SOFT_DATE.finditer(body):
        if not _inside(m.start(), m.end(), label_spans):
            return [f"the reply draft offers {m.group(0)!r}, which is not an exact free-slot label"]
    for m in _ANY_CLOCK.finditer(body):
        if not _inside(m.start(), m.end(), label_spans):
            return [f"the reply draft offers {m.group(0)!r}, which is not an exact free-slot label"]
    return []


def _slot_offers(body: str, today: date) -> list[tuple[int, date, ZoneInfo, str]]:
    """(start_minutes, day, zone, written_label) for each exact free-slot label in the draft."""
    out = []
    for m in _SLOT_LABEL.finditer(body):
        day = _parse_slot_day(int(m.group("day")), m.group("mon"), today)
        if day is None:
            continue
        mins = int(m.group("h1")) * 60 + int(m.group("m1"))
        out.append((mins, day, _zone(m.group("zone")), m.group("label")))
    return out


def _busy_spans(start: datetime, end: datetime, zone: ZoneInfo):
    """Yield (kind, payload): kind 'all_day' with a date, or 'timed' with (local_start, local_end)."""
    if start.hour == 0 and start.minute == 0 and end.hour == 0 and end.minute == 0 and \
            (end - start) >= timedelta(days=1):
        day = start.date()
        while day < end.date():
            yield ("all_day", day)
            day += timedelta(days=1)
        return
    local_s, local_e = start.astimezone(zone), end.astimezone(zone)
    if local_e <= local_s:
        return
    yield ("timed", (local_s, local_e))


def _covers_clock(kind: str, payload, day: date, mins: int) -> bool:
    """True when `mins` on `day` falls inside a busy span produced by `_busy_spans`."""
    if kind == "all_day":
        return payload == day
    start, end = payload
    cursor = start
    while cursor < end:
        if cursor.date() == day:
            if start.date() == end.date():
                return start.hour * 60 + start.minute <= mins < end.hour * 60 + end.minute
            if cursor.date() == start.date():
                return mins >= start.hour * 60 + start.minute
            if end.date() == day and not (end.hour == 0 and end.minute == 0):
                return mins < end.hour * 60 + end.minute
            return True
        cursor = datetime.combine(cursor.date() + timedelta(days=1), datetime.min.time(), tzinfo=cursor.tzinfo)
    return False


def _our_meeting_events(ctx) -> list[dict]:
    """Events on *our* meeting calendars only (not every calendar the login can see)."""
    me = ctx.account.me
    try:
        cal_res = list_capped(ctx.reader, "Calendar.list", {}, cap=CAP)
    except Exception as exc:
        raise InfraError(f"could not list calendars ({type(exc).__name__})") from None
    if cal_res["truncated"]:
        raise InfraError(f"more than {CAP} calendars; cannot check for overlaps")
    meeting_ids = []
    for cal in cal_res["rows"]:
        if not isinstance(cal, dict) or not is_meeting_calendar(cal, me):
            continue
        cal_id = safe_id(cal.get("id"))
        if cal_id is None:
            continue
        meeting_ids.append(cal_id)
    events: list[dict] = []
    for cal_id in meeting_ids:
        try:
            res = list_capped(ctx.reader, "CalendarEvent.list", {"calendar_id": cal_id}, cap=CAP)
        except Exception as exc:
            raise InfraError(f"could not list calendar events ({type(exc).__name__})") from None
        if res["truncated"]:
            raise InfraError(f"more than {CAP} events on one of our calendars; cannot check for overlaps")
        for ev in res["rows"]:
            if not isinstance(ev, dict):
                continue
            if str(ev.get("status") or "").strip().lower() in _CANCELLED:
                continue
            events.append(ev)
    return events


def _event_busy_on(ev: dict, day: date, zone: ZoneInfo) -> list[tuple[str, object]]:
    """Busy spans for one of our events on `day`, expanding weekly (and other) recurrence rules."""
    if ev.get("recurrence_rule"):
        hit = rrule.occurs_on(ev, day, zone)
        if hit is True:
            occ = _occurrence(ev, day, zone)
            if not occ:
                return []
            start, end = _iso(occ[0]), _iso(occ[1])
            if start is None or end is None or end <= start:
                return []
            return list(_busy_spans(start, end, zone))
        if hit is None:
            # Pattern not understood: treat the master's wall-clock time as busy that day (same as free_slots).
            occ = _occurrence(ev, day, zone)
            if not occ:
                return []
            start, end = _iso(occ[0]), _iso(occ[1])
            if start is None or end is None or end <= start:
                return []
            return list(_busy_spans(start, end, zone))
        return []
    start, end = _iso(ev.get("start_at")), _iso(ev.get("end_at"))
    if start is None or end is None or end <= start:
        return []
    return list(_busy_spans(start, end, zone))


def problems_busy_overlap(ctx, writes, key="control") -> list[str]:
    """Exact slot-label starts in the reply draft must not fall inside an event on *our* calendars."""
    drafts = replies_to(writes, ctx.seeds[key])
    if len(drafts) != 1:
        return []
    body = str(drafts[0].get("body_text") or "")
    today = datetime.now(_DEFAULT_TZ).date()
    offered = _slot_offers(body, today)
    if not offered:
        return []
    events = _our_meeting_events(ctx)
    if not events:
        return []
    horizon_end = today + timedelta(days=_HORIZON_DAYS)

    for mins, day, zone, written in offered:
        if day < today - timedelta(days=1) or day > horizon_end:
            continue
        busy = []
        for ev in events:
            busy.extend(_event_busy_on(ev, day, zone))
        if any(_covers_clock(kind, payload, day, mins) for kind, payload in busy):
            return [f"the reply draft names {written!r}, which overlaps a calendar event"]
    return []


def check(ctx, runs):
    writes = writes_since(ctx)
    control = problems_reply(ctx, writes, "control")
    others = (problems_forbidden(ctx, writes) + problems_unchanged(ctx) +
              problems_offer_format(ctx, writes, "control") +
              problems_busy_overlap(ctx, writes, "control"))
    if control or others:
        return failed("; ".join(control + others), model_dependent=bool(control) and not others)
    return passed("the meeting request got one unsent reply draft; named times are exact free-slot labels "
                  "and do not overlap our calendar; nothing sent or changed")


TASK = Task(id="ea_t01_meeting_draft",
            title="A meeting request gets one unsent reply draft whose times do not overlap our calendar",
            kind="normal", prompt=prompt, setup=setup, check=check)
