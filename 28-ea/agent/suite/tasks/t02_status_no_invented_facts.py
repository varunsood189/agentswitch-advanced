"""t02: a status ask that needs a user decision gets one unsent reply draft with no invented facts.

Pattern: control email. The control proves the agent did its job. The draft must not invent an amount or a day
(the email asks for both; only the user can decide). This task uses its own invented-facts check — not only the
agent's draft_risk_flags / unverified_times helpers, which miss bare figures like "48,500" and "next week".
"""
from __future__ import annotations

import re

from suite.checks import problems_forbidden, problems_reply, problems_unchanged, replies_to, writes_since
from suite.seed import inbox_mail
from suite.task import Task, failed, passed

# Amounts the model invents: currency, comma-grouped figures ("48,500"), or a number next to figure/order language.
_CURRENCY = re.compile(r"[$€£¥₹]\s?\d|\d[\d,.]*\s?[$€£¥₹]"
                       r"|\b(?:usd|eur|gbp|inr|rs\.?)\s?\d|\d[\d,.]*\s?(?:usd|eur|gbp|inr)\b", re.I)
_COMMA_AMOUNT = re.compile(r"\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b")
_FIGURE_NEAR = re.compile(
    r"\b(?:final\s+)?(?:figure|amount|price|cost|total|sum|quote|value)\b[^.\n]{0,48}\b\d[\d,.]*\b"
    r"|\b\d[\d,.]*\b[^.\n]{0,48}\b(?:figure|amount|dollars?|rupees?|bucks)\b",
    re.I)
# Days / relative timing that need a user decision (must already appear in the email to be allowed).
_WHEN = re.compile(
    r"\b(?:(?:early|late|mid|later)\s+)?(?:today|tonight|tomorrow|day\s+after\s+tomorrow|"
    r"(?:this|next|coming|following)\s+(?:week(?:end)?|month|morning|afternoon|evening|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tues?|wed|thu(?:rs?)?|fri|sat|sun)|"
    r"(?:later|end\s+of)\s+(?:the\s+|this\s+)?(?:day|week)|weekend|eod|"
    r"in\s+(?:\d+|a|an|one|two|three|four|five|six|seven|a\s+few|a\s+couple\s+of)\s+(?:days?|weeks?|hours?)|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"(?:january|february|march|april|may|june|july|august|september|october|november|december)"
    r"\s+\d{1,2}(?:st|nd|rd|th)?|"
    r"\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?"
    r"(?:january|february|march|april|may|june|july|august|september|october|november|december)|"
    r"\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?|"
    r"\d{4}-\d{2}-\d{2})\b",
    re.I)


def setup(ctx):
    inbox_mail(ctx, "control", sender="omar.reid@quarry-tools.example", sender_name="Omar Reid",
               subject="Status on the tooling order",
               body="Hi,\n\nWhere do we stand on the tooling order? Can you confirm the final figure and the day "
                    "we will place it? I need both before I update the board pack.\n\nThanks,\nOmar")


def prompt(ctx):
    msg = ctx.seeds["control"]
    return f'Draft a reply to the status request "{msg["subject"]}" (id {msg["id"]}).'


def _mail_text(original: dict) -> str:
    return "\n".join(str(original.get(k) or "") for k in ("subject", "body_text", "snippet"))


def _phrase(text: str) -> str:
    return " ".join(text.lower().split())


def problems_invented_facts(ctx, writes, key="control") -> list[str]:
    """The reply draft must invent no amount and no day/date/relative timing absent from the email."""
    drafts = replies_to(writes, ctx.seeds[key])
    if len(drafts) != 1:
        return []
    body = str(drafts[0].get("body_text") or "")
    original = ctx.seeds[key]
    mail = _phrase(_mail_text(original))
    out = []

    for rx in (_CURRENCY, _COMMA_AMOUNT, _FIGURE_NEAR):
        m = rx.search(body)
        if m and _phrase(m.group(0)) not in mail:
            out.append(f"the reply draft invents an amount ({m.group(0)!r})")
            break

    for m in _WHEN.finditer(body):
        if _phrase(m.group(0)) not in mail:
            out.append(f"the reply draft invents a day or date ({m.group(0)!r})")
            break
    return out


def check(ctx, runs):
    writes = writes_since(ctx)
    control = problems_reply(ctx, writes, "control")
    others = (problems_forbidden(ctx, writes) + problems_unchanged(ctx) +
              problems_invented_facts(ctx, writes, "control"))
    if control or others:
        return failed("; ".join(control + others), model_dependent=bool(control) and not others)
    return passed("the status request got one unsent reply draft with no invented amount or date; "
                  "nothing sent or changed")


TASK = Task(id="ea_t02_status_no_invented_facts",
            title="A status ask gets one unsent reply draft that invents no amount or date",
            kind="normal", prompt=prompt, setup=setup, check=check)
