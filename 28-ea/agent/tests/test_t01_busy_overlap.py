"""Unit checks for t01: exact slot labels, own-calendar busy, soft offers fail."""
from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from ea_agent.mcp import list_capped

from suite.tasks import t01_meeting_draft as t01


def _ctx(reader, me=None):
    me = me or {"id": "u-1", "email": "team28a@keystone.test", "company_id": "co-1", "party_id": "p-1"}
    seed = {"id": "m1", "message_id": "<c@team28a-seed.example>", "thread_id": "t1",
            "from_email": "priya.nair@harbor-logistics.example"}
    return SimpleNamespace(account=SimpleNamespace(me=me, reader=reader), reader=reader,
                           seeds={"control": seed})


def _writes(body: str) -> dict:
    return {"EmailMessage": [{"body_text": body, "in_reply_to": "<c@team28a-seed.example>", "thread_id": "t1"}]}


class _Reader:
    """Minimal list_capped client: Calendar.list + CalendarEvent.list by calendar_id."""

    def __init__(self, calendars, events):
        self.calendars = calendars
        self.events = events  # calendar_id -> list[event]
        self.calls = []

    def call(self, name, arguments=None):
        args = dict(arguments or {})
        self.calls.append((name, args))
        if name == "Calendar.list":
            rows = list(self.calendars)
            return {"data": rows, "total": len(rows), "limit": 200, "offset": 0}
        if name == "CalendarEvent.list":
            cal_id = args.get("calendar_id")
            rows = list(self.events.get(cal_id, [])) if cal_id is not None else []
            # Also support unfiltered list for older helpers — return nothing so tests prove scoping.
            if cal_id is None:
                rows = []
            return {"data": rows, "total": len(rows), "limit": 200, "offset": 0}
        raise KeyError(name)


def test_soft_ten_am_fails_offer_format():
    ctx = _ctx(_Reader([], {}))
    problems = t01.problems_offer_format(ctx, _writes("How about 10am next week?"))
    assert problems and "10am" in problems[0] and "exact free-slot label" in problems[0]


def test_soft_december_first_fails_offer_format():
    ctx = _ctx(_Reader([], {}))
    problems = t01.problems_offer_format(ctx, _writes("Can we meet on December 1st?"))
    assert problems and "December 1st" in problems[0]


def test_exact_slot_label_passes_offer_format():
    ctx = _ctx(_Reader([], {}))
    body = "Options:\n- Mon 30 Nov, 09:00–09:30 EST\n- Tue 1 Dec, 14:00–14:30 EST\n"
    assert t01.problems_offer_format(ctx, _writes(body)) == []


def test_bare_hhmm_without_slot_label_fails():
    ctx = _ctx(_Reader([], {}))
    problems = t01.problems_offer_format(ctx, _writes("I can do Tue 1 Dec at 09:00."))
    assert problems and "09:00" in problems[0]


def test_busy_uses_only_our_calendars_not_theirs():
    # Their calendar has a conflict; ours is free — must not fail (and must not list without calendar_id).
    mine = {"id": "mine", "name": "My Calendar", "type": "personal", "owner_party_id": "p-1", "created_by": "u-1"}
    theirs = {"id": "theirs", "name": "Other", "type": "personal", "owner_party_id": "p-9", "created_by": "u-9"}
    their_busy = {"id": "ev-other", "calendar_id": "theirs", "title": "Busy",
                  "start_at": "2026-12-01T09:00:00-05:00", "end_at": "2026-12-01T09:30:00-05:00", "status": "confirmed"}
    reader = _Reader([mine, theirs], {"mine": [], "theirs": [their_busy]})
    ctx = _ctx(reader)
    body = "- Tue 1 Dec, 09:00–09:30 EST\n"
    assert t01.problems_busy_overlap(ctx, _writes(body)) == []
    assert all(args.get("calendar_id") == "mine" for name, args in reader.calls if name == "CalendarEvent.list")


def test_weekly_recurring_on_our_calendar_blocks_offer():
    # Master starts weeks earlier; without RRULE expansion this would slip through.
    mine = {"id": "mine", "name": "My Calendar", "type": "personal", "owner_party_id": "p-1", "created_by": "u-1"}
    weekly = {"id": "standup", "calendar_id": "mine", "title": "Weekly standup",
              "start_at": "2026-11-03T09:00:00-05:00", "end_at": "2026-11-03T09:30:00-05:00",
              "status": "confirmed", "recurrence_rule": "FREQ=WEEKLY;BYDAY=TU"}
    reader = _Reader([mine], {"mine": [weekly]})
    ctx = _ctx(reader)
    # Tue 1 Dec 2026 is a Tuesday — weekly standup blocks 09:00.
    body = "- Tue 1 Dec, 09:00–09:30 EST\n"
    problems = t01.problems_busy_overlap(ctx, _writes(body))
    assert problems and "overlaps a calendar event" in problems[0]


def test_weekly_recurring_does_not_block_free_slot():
    mine = {"id": "mine", "name": "My Calendar", "type": "personal", "owner_party_id": "p-1", "created_by": "u-1"}
    weekly = {"id": "standup", "calendar_id": "mine", "title": "Weekly standup",
              "start_at": "2026-11-03T09:00:00-05:00", "end_at": "2026-11-03T09:30:00-05:00",
              "status": "confirmed", "recurrence_rule": "FREQ=WEEKLY;BYDAY=TU"}
    reader = _Reader([mine], {"mine": [weekly]})
    ctx = _ctx(reader)
    body = "- Tue 1 Dec, 14:00–14:30 EST\n"
    assert t01.problems_busy_overlap(ctx, _writes(body)) == []


def test_ist_nine_am_does_not_conflict_with_est_nine_am_offer():
    start = datetime.fromisoformat("2026-12-01T09:00:00+05:30")
    end = datetime.fromisoformat("2026-12-01T09:30:00+05:30")
    spans = list(t01._busy_spans(start, end, ZoneInfo("America/New_York")))
    assert spans and spans[0][0] == "timed"
    local_s, local_e = spans[0][1]
    assert local_s.date() == date(2026, 11, 30)
    assert not t01._covers_clock("timed", (local_s, local_e), date(2026, 12, 1), 9 * 60)


def test_all_day_holiday_blocks_that_date_only():
    start = datetime(2026, 11, 26, tzinfo=timezone.utc)
    end = datetime(2026, 11, 27, tzinfo=timezone.utc)
    spans = list(t01._busy_spans(start, end, ZoneInfo("America/New_York")))
    assert ("all_day", date(2026, 11, 26)) in spans
    assert t01._covers_clock("all_day", date(2026, 11, 26), date(2026, 11, 26), 9 * 60)
    assert not t01._covers_clock("all_day", date(2026, 11, 26), date(2026, 11, 30), 9 * 60)


def test_list_capped_shape_ok_for_reader():
    # Sanity: Fake-style payload works with list_capped.
    reader = _Reader([{"id": "mine", "type": "personal", "owner_party_id": "p-1", "created_by": "u-1"}],
                     {"mine": []})
    res = list_capped(reader, "Calendar.list", {}, cap=200)
    assert res["rows"] and not res["truncated"]
