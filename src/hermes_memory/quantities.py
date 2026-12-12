"""Typed quantity rules, the aggregate router, and the aggregate line (Sprint 4, ROADMAP item 5).

Spec: docs/superpowers/specs/2026-12-03-typed-fact-aggregation-design.md sections 3.1-3.4.

Pure: no I/O. Deterministic rules only; no model is ever called here.
High precision by design: a sentence that cannot name an item and a number,
duration, money amount or date writes nothing (spec principle 7).

Owner decisions adopted as defaults (Ray may override; see spec section 6):
  * A bare "$" means USD inside this rules version (QUANTITY_RULES_VERSION).
  * "once" / "twice" / "thrice" / "three times" store count_value 1 / 2 / 3 / 3
    as ONE event row, not N rows.
"""
from __future__ import annotations

import hashlib
import html
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Optional

from .reception import normalize_surface
from .work_summarize import _redact_secrets

QUANTITY_EXTRACTOR = "rules_quantity"
STATE_MEASURE_VERBS = frozenset({"amount_is", "count_is"})
SUMMARY_MAX_CHARS = 160
MAX_ITEM_TOKENS = 6
MAX_RENDERED_SPANS = 20

WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
}
ONCE_WORDS = {"once": 1, "twice": 2, "thrice": 3}
_NUM = r"(?:\d+(?:\.\d+)?|" + "|".join(WORD_NUMBERS) + r")"
_MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"], start=1)}
_MONTH_ABBR = {m[:3]: i for m, i in _MONTHS.items()}
UNIT_OF = {
    "hour": "hour", "hours": "hour", "hr": "hour", "hrs": "hour",
    "minute": "minute", "minutes": "minute", "min": "minute", "mins": "minute",
    "day": "day", "days": "day", "week": "week", "weeks": "week",
}
# Minutes per duration unit, for SUM in one unit.
MINUTES_PER = {"minute": Decimal(1), "hour": Decimal(60), "day": Decimal(1440), "week": Decimal(10080)}

# --- sentence and clause plumbing -------------------------------------------

_SENTENCE_RE = re.compile(r"[^.!?\n]+(?:[.!?]+|$)")
# A '.' between digits is a decimal point, not a sentence end.
_DECIMAL_DOT = re.compile(r"(?<=\d)\.(?=\d)")
_CLAUSE_SPLIT = re.compile(r"[,;:()\u2014]|\s-\s|\bwhich\b|\bthat\b|\band\b|\bbut\b|\bwhile\b", re.IGNORECASE)

# Bounds abstain ("over $1,000", "at least 5 hours"). Approximations ("around 70 hours",
# "about $200") are stored as the number the user stated (Sprint 4 follow-up decision).
_HEDGE_BEFORE = re.compile(
    r"(?:\bover|\bmore than|\bless than|\bup to|\bat least|\bat most|\bunder|\bsome)\s*$", re.IGNORECASE)
# A question or an aux opener still keeps a number whose own clause is first-person past
# ("..., which took me 10 hours to complete?").
_FIRST_PERSON_PAST = re.compile(
    r"\b(?:took me|cost me|I (?:spent|paid|bought|got|raised|earned|made|sold|drove|rode|ran|walked|watched"
    r"|read|finished|completed|did|used)|I'?ve (?:spent|paid|made|done|worn|tried|put))\b", re.IGNORECASE)
_CLAUSE_HEAD_SPLIT = re.compile(r"[,;:]|\bwhich\b|\bthat\b|\band\b|\bbut\b", re.IGNORECASE)
# Mention aspect (V26 quantity_span.mention). A running total ("six times now", "so far") replaces
# earlier mentions of the same thing; a recap cue ("recently", "like I said") marks a restatement
# that collapses into a matching event at aggregate time.
_RUNNING_TOTAL = re.compile(
    r"\b(?:so far|already|to date|in total|altogether|total of|up to now|until now|till now)\b"
    r"|\b(?:times?|hours?|minutes?|days?|weeks?|twice|once)\s+now\b", re.IGNORECASE)
_RECAP = re.compile(
    r"\b(?:recently|the other day|as I (?:mentioned|said)|like I (?:said|mentioned)|I (?:told you|mentioned)"
    r"|as mentioned|remember|last time)\b", re.IGNORECASE)
_ABSTAIN_SENTENCE = re.compile(
    r"^\s*(?:if|should|would|could|can|do|does|did|is|are|am|will|have|has)\b", re.IGNORECASE)
_MODAL = re.compile(
    r"\b(?:will|would|could|should|might|may|plan(?:ning)? to|going to|gonna|want(?:ed)? to|hope to"
    r"|hoping to|intend(?:ing)? to|need to|thinking (?:about|of)|considering|budget(?:ing)? for)\b",
    re.IGNORECASE)
_NEGATION = re.compile(r"\b(?:not|never|didn'?t|don'?t|doesn'?t|haven'?t|hasn'?t|wasn'?t|no longer)\b",
                       re.IGNORECASE)

_STOP = frozenset("""
a an the of to in on for and or but so as at by with from into onto over under about around than then
too very really just also still even only lately recently now today yesterday tonight tomorrow ago
i me my mine myself we us our ours you your yours he him his she her hers they them their theirs it its
this that these those there here which who whom whose what when where why how while
is are was were be been being am have has had having do does did done doing will would could should
can may might must shall get got gets getting spent spend spends spending paid pay pays paying cost
costs costing took take takes taking totally total worth each every per some any all both
week weeks day days hour hours minute minutes min mins hr hrs month months year years time times
usd dollars dollar bucks once twice thrice x around roughly nearly almost
new last first next other another one more most much many lot lots
later earlier afterwards finally eventually again
remember think know guess believe like actually basically honestly pretty costed totaling totalling
totaled totalled exact exactly
""".split())

_MONEY_RE = re.compile(
    r"(?P<neg>-)?\$\s?(?P<num>\d{1,3}(?:,\d{3})+|\d+)(?P<cents>\.\d{1,2})?"
    r"(?![\d,]*\s?(?:k|m|b|million|billion|thousand)\b)"
    r"|(?P<num2>\d{1,3}(?:,\d{3})+|\d+)(?P<cents2>\.\d{1,2})?\s?USD\b"
    r"|\bUSD\s?(?P<num3>\d{1,3}(?:,\d{3})+|\d+)(?P<cents3>\.\d{1,2})?",
)
_COUNT_RE = re.compile(rf"\b(?P<n>{_NUM})\s*(?:times\b|x\b)", re.IGNORECASE)
_ONCE_RE = re.compile(r"\b(?P<w>once|twice|thrice)\b", re.IGNORECASE)
_DURATION_RE = re.compile(
    rf"\b(?P<n>{_NUM})\s*-?\s*(?P<u>hours?|hrs?|minutes?|mins?|days?|weeks?)\b", re.IGNORECASE)
_RATE_AFTER = re.compile(r"^\s*(?:a|an|per|every|each)\s+(?:day|week|month|year|night|morning|evening)\b",
                         re.IGNORECASE)
_RELATIVE_AFTER = re.compile(r"^\s*(?:ago|later|earlier|before|after|from now|old)\b", re.IGNORECASE)
_EVERY_BEFORE = re.compile(r"\b(?:every|each|per)\s*$", re.IGNORECASE)
_HALF_AFTER_N = re.compile(rf"\b(?P<n>{_NUM})\s+and\s+a\s+half\s+(?P<u>hours?|days?|weeks?|minutes?)\b",
                           re.IGNORECASE)
_ONE_AND_HALF = re.compile(r"\b(?:a|an|one)\s+(?P<u>hour|day|week|minute)\s+and\s+a\s+half\b", re.IGNORECASE)
_HALF_AN = re.compile(r"\bhalf\s+an?\s+(?P<u>hour|day)\b", re.IGNORECASE)
_QTY_BEFORE_PRICE = re.compile(
    rf"\b(?:sold|bought|purchased|ordered|got)\s+(?P<n>\d+|{'|'.join(WORD_NUMBERS)})\b", re.IGNORECASE)
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_LAST_WEEKDAY = re.compile(r"\blast\s+(?P<wd>" + "|".join(_WEEKDAYS) + r")\b", re.IGNORECASE)
_UNIT_PRICE_AFTER = re.compile(
    r"^\s*(?:each|apiece|a piece|per\b|an?\s+(?:hour|night|person|piece|ticket|head|pop|unit))\b", re.IGNORECASE)

_ISO_DATE = re.compile(r"\b(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})\b")
_MONTH_DATE = re.compile(
    r"\b(?P<mon>january|february|march|april|may|june|july|august|september|october|november|december"
    r"|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\.?\s+(?P<d>\d{1,2})(?:st|nd|rd|th)?"
    r"(?:,?\s+(?P<y>\d{4}))?\b", re.IGNORECASE)
_DAYS_AGO = re.compile(rf"\b(?P<n>{_NUM})\s+(?P<u>days?|weeks?)\s+ago\b", re.IGNORECASE)
_YESTERDAY = re.compile(r"\byesterday\b", re.IGNORECASE)
_TODAY = re.compile(r"\btoday\b", re.IGNORECASE)

_STATE_AMOUNT = re.compile(
    r"\bmy\s+(?P<attr>[a-z][a-z\-]*(?:\s+[a-z][a-z\-]*){0,2})\s+(?:is|was)\s+(?:now\s+)?"
    r"(?P<val>-?\$\s?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?)(?![\d,]*\s?(?:k|m|million|billion|thousand)\b)",
    re.IGNORECASE)
_STATE_COUNT = re.compile(
    rf"\b(?:(?:I|we)(?:'ve|\s+have)?\s+(?:currently\s+|now\s+|still\s+|just\s+)?(?:have|own|got|reached)"
    rf"|(?:I'?m|I\s+am|we'?re|we\s+are)\s+(?:now\s+)?at)\s+(?P<n>{_NUM})\s+"
    r"(?P<noun>[a-z][a-z\-]*(?:\s+[a-z][a-z\-]*){0,1})\b",
    re.IGNORECASE)
_STATE_NOUN_SKIP = frozenset(UNIT_OF) | {"times", "time", "dollars", "dollar", "bucks", "usd", "percent"}


def _to_decimal(raw: str) -> Optional[Decimal]:
    raw = (raw or "").strip().lower().replace(",", "")
    if raw in WORD_NUMBERS:
        return Decimal(WORD_NUMBERS[raw])
    try:
        return Decimal(raw)
    except (InvalidOperation, ValueError):
        return None


def _sentences(text: str) -> list[tuple[int, str]]:
    masked = _DECIMAL_DOT.sub("\x00", text)
    out = []
    for m in _SENTENCE_RE.finditer(masked):
        if m.group(0).strip():
            out.append((m.start(), text[m.start():m.end()]))
    return out


def _content_tokens(text: str) -> list[str]:
    toks = []
    for tok in normalize_surface(text).split():
        if tok in _STOP or tok in WORD_NUMBERS or tok in _MONTHS or tok in _MONTH_ABBR:
            continue
        if any(ch.isdigit() for ch in tok) or len(tok) < 2:
            continue
        toks.append(tok)
    return toks


def _clauses(sentence: str) -> list[tuple[int, int]]:
    bounds, start = [], 0
    for m in _CLAUSE_SPLIT.finditer(sentence):
        bounds.append((start, m.start()))
        start = m.end()
    bounds.append((start, len(sentence)))
    return bounds


def _item_for(sentence: str, start: int, end: int, prev: str = "") -> str:
    """Item = content words of the clause holding the number.

    If that clause has none, borrow the nearest earlier clause, then the next clause, then the
    previous sentence ("Could I claim the car cover? I remember it cost me $120.").
    """
    clauses = _clauses(sentence)
    idx = next((i for i, (a, b) in enumerate(clauses) if a <= start <= b), len(clauses) - 1)
    for j in (idx, *range(idx - 1, -1, -1), idx + 1):
        if not 0 <= j < len(clauses):
            continue
        a, b = clauses[j]
        if j == idx:
            before = _content_tokens(sentence[a:start])
            after = _content_tokens(sentence[end:b])
            keep_after = min(len(after), MAX_ITEM_TOKENS - min(len(before), MAX_ITEM_TOKENS // 2))
            keep_before = MAX_ITEM_TOKENS - keep_after
            tokens = (before[-keep_before:] if keep_before else []) + after[:keep_after]
        else:
            tokens = _content_tokens(sentence[a:b])[-MAX_ITEM_TOKENS:]
        if tokens:
            return " ".join(tokens)
    tokens = _content_tokens(prev)[-MAX_ITEM_TOKENS:]
    return " ".join(tokens)


def _sentence_abstains(sentence: str, start: int) -> bool:
    stripped = sentence.strip()
    clause_head = re.split(r"[,;:]", sentence[:start])[-1]
    if _MODAL.search(clause_head) or _NEGATION.search(clause_head):
        return True
    if stripped.endswith("?") or _ABSTAIN_SENTENCE.match(stripped):
        own = _CLAUSE_HEAD_SPLIT.split(sentence[:start])[-1]
        return not (_FIRST_PERSON_PAST.search(own) and len(_CLAUSE_HEAD_SPLIT.split(sentence[:start])) > 1)
    return False


def _mention(sentence: str, start: int, end: int) -> str:
    clauses = _clauses(sentence)
    a, b = next(((x, y) for x, y in clauses if x <= start <= y), (0, len(sentence)))
    if _RUNNING_TOTAL.search(sentence[a:max(b, end)]):
        return "running_total"
    if _RECAP.search(sentence):
        return "recap"
    return "event"


def _resolve_date(sentence: str, anchor: Optional[datetime]) -> Optional[date]:
    m = _ISO_DATE.search(sentence)
    if m:
        try:
            return date(int(m["y"]), int(m["m"]), int(m["d"]))
        except ValueError:
            return None
    m = _MONTH_DATE.search(sentence)
    if m:
        mon_raw = m["mon"].lower()
        month = _MONTHS.get(mon_raw) or _MONTH_ABBR.get(mon_raw[:3])
        if mon_raw == "may" and m["y"] is None:
            month = None  # "may 3" is too often the modal verb; it needs a year
        year = int(m["y"]) if m["y"] else (anchor.year if anchor is not None else None)
        if month and year:
            try:
                return date(year, month, int(m["d"]))
            except ValueError:
                return None
    if anchor is None:
        return None
    base = anchor.date()
    m = _DAYS_AGO.search(sentence)
    if m:
        n = _to_decimal(m["n"])
        if n is not None and n == n.to_integral_value():
            days = int(n) * (7 if m["u"].lower().startswith("week") else 1)
            return base - timedelta(days=days)
    if _YESTERDAY.search(sentence):
        return base - timedelta(days=1)
    m = _LAST_WEEKDAY.search(sentence)
    if m:
        back = (base.weekday() - _WEEKDAYS.index(m["wd"].lower())) % 7 or 7
        return base - timedelta(days=back)
    if _TODAY.search(sentence):
        return base
    return None


def _slice(sentence: str, start: int, end: int) -> str:
    """The matched slice: redacted first, then bounded to SUMMARY_MAX_CHARS around the match."""
    redacted = re.sub(r"\s+", " ", _redact_secrets(sentence.strip()))
    if len(redacted) <= SUMMARY_MAX_CHARS:
        return redacted
    lead = len(sentence) - len(sentence.lstrip())
    center = max(0, min(len(redacted), (start + end) // 2 - lead))
    a = max(0, min(center - SUMMARY_MAX_CHARS // 2, len(redacted) - SUMMARY_MAX_CHARS))
    return redacted[a:a + SUMMARY_MAX_CHARS].strip()


def _hash(summary: str) -> str:
    return hashlib.sha256(summary.encode()).hexdigest()


def parse_state_measure(verb: str, surface: str) -> tuple[Optional[Decimal], Optional[str], Optional[str]]:
    """Typed copy of a state quantity's literal: (amount, unit, currency), or all None."""
    raw = (surface or "").strip()
    if verb == "amount_is":
        m = re.fullmatch(r"(-)?\$\s?(\d{1,3}(?:,\d{3})+|\d+)(\.\d{1,2})?", raw)
        if not m:
            return None, None, None
        val = _to_decimal((m.group(2) or "") + (m.group(3) or ""))
        if val is None:
            return None, None, None
        return (-val if m.group(1) else val), "usd", "USD"
    if verb == "count_is":
        val = _to_decimal(raw)
        if val is None:
            return None, None, None
        return val, "count", None
    return None, None, None


def _event(sentence: str, s_off: int, start: int, end: int, anchor, prev: str = "",
           **measure) -> Optional[dict]:
    item = _item_for(sentence, start, end, prev)
    if not item:
        return None
    summary = _slice(sentence, start, end)
    row = {
        "kind": "event",
        "item_canon": item,
        "count_value": None,
        "amount": None,
        "unit": None,
        "currency": None,
        "event_date": _resolve_date(sentence, anchor),
        "summary": summary,
        "slice_hash": _hash(summary),
        "slice_start": s_off + start,
        "mention": _mention(sentence, start, end),
    }
    row.update(measure)
    return row


def _free(taken: list[tuple[int, int]], a: int, b: int) -> bool:
    return all(b <= x or a >= y for x, y in taken)


def _states_in(sentence: str, s_off: int, taken: list[tuple[int, int]]) -> list[dict]:
    out: list[dict] = []
    for m in _STATE_AMOUNT.finditer(sentence):
        if _sentence_abstains(sentence, m.start()):
            continue
        attr = " ".join(_content_tokens(m["attr"]))
        val = re.sub(r"\s+", "", m["val"])
        amount, unit, currency = parse_state_measure("amount_is", val)
        if not attr or amount is None:
            continue
        summary = _slice(sentence, m.start(), m.end())
        out.append({"kind": "state", "subject": attr, "verb": "amount_is", "object": val,
                    "amount": amount, "unit": unit, "currency": currency,
                    "summary": summary, "slice_hash": _hash(summary), "slice_start": s_off + m.start()})
        taken.append((m.start(), m.end()))
    for m in _STATE_COUNT.finditer(sentence):
        if _sentence_abstains(sentence, m.start()) or not _free(taken, m.start(), m.end()):
            continue
        n = _to_decimal(m["n"])
        noun = " ".join(_content_tokens(m["noun"]))
        if m["noun"].split()[0].lower() in _STATE_NOUN_SKIP:
            continue
        if n is None or not noun or n != n.to_integral_value():
            continue
        summary = _slice(sentence, m.start(), m.end())
        out.append({"kind": "state", "subject": noun, "verb": "count_is", "object": str(int(n)),
                    "amount": n, "unit": "count", "currency": None,
                    "summary": summary, "slice_hash": _hash(summary), "slice_start": s_off + m.start()})
        taken.append((m.start(), m.end()))
    return out


# Sprint 4b, events only (state claims keep their V25/V26 rules): a habit ("used to", "each time")
# and an ability or plan ("I think I can manage to") are not one event.
_EVENT_HABIT = re.compile(r"\b(?:used to|each time|every time|can|could)\b", re.IGNORECASE)
# "... in the last six weeks" is the window a count happened in, not how long one event took.
_WINDOW_BEFORE = re.compile(r"\b(?:in|over|during|within|for)\s+the\s+(?:last|past)\s*$", re.IGNORECASE)


def _blocked(sentence: str, a: int, *, hedge: bool = True) -> bool:
    if hedge and _HEDGE_BEFORE.search(sentence[:a]):
        return True
    if re.search(r"\bused to\b", sentence[:a], re.IGNORECASE):
        return True
    if _EVENT_HABIT.search(re.split(r"[,;:]|\s-\s", sentence[:a])[-1]):
        return True
    return _sentence_abstains(sentence, a)


def _events_in(sentence: str, s_off: int, taken: list[tuple[int, int]], anchor, prev: str = "") -> list[dict]:
    out: list[dict] = []

    def keep(ev: Optional[dict], a: int, b: int) -> None:
        if ev:
            out.append(ev)
            taken.append((a, b))

    def event(a: int, b: int, **measure) -> Optional[dict]:
        return _event(sentence, s_off, a, b, anchor, prev, **measure)

    for m in _MONEY_RE.finditer(sentence):
        a, b = m.start(), m.end()
        if not _free(taken, a, b) or _blocked(sentence, a):
            continue
        if _RATE_AFTER.match(sentence[b:]):
            continue  # "$20 a night" is a rate, not one spend
        num = m["num"] or m["num2"] or m["num3"]
        amount = _to_decimal(num + (m["cents"] or m["cents2"] or m["cents3"] or ""))
        if amount is None:
            continue
        if _UNIT_PRICE_AFTER.match(sentence[b:]):
            # "$7.5 each" is a unit price: one total only when the clause states the quantity
            # ("sold 20 plants ... for $7.5 each" -> $150); otherwise abstain.
            qty = [q for q in _QTY_BEFORE_PRICE.finditer(sentence[:a])]
            n = _to_decimal(qty[-1]["n"]) if qty else None
            if n is None or n <= 0 or n != n.to_integral_value():
                continue
            amount = amount * n
        if m["neg"]:
            amount = -amount
        keep(event(a, b, amount=amount, unit="usd", currency="USD"), a, b)

    for m in _COUNT_RE.finditer(sentence):
        a, b = m.start(), m.end()
        if not _free(taken, a, b) or _blocked(sentence, a) or _RATE_AFTER.match(sentence[b:]):
            continue
        n = _to_decimal(m["n"])
        if n is None or n != n.to_integral_value() or n <= 0:
            continue
        keep(event(a, b, count_value=n, unit="count"), a, b)

    for m in _ONCE_RE.finditer(sentence):
        a, b = m.start(), m.end()
        if not _free(taken, a, b) or _blocked(sentence, a, hedge=False):
            continue
        before, after = sentence[:a], sentence[b:]
        if not before.strip() or re.search(r"[,;:]\s*$", before):
            continue  # "Once I got home" / ", once we ..." is a conjunction
        if re.search(r"\bat\s*$", before, re.IGNORECASE):
            continue  # "at once"
        if _RATE_AFTER.match(after) or re.match(r"^\s*(?:again|more|upon|in a while)\b", after, re.IGNORECASE):
            continue
        if re.match(r"^\s*(?:I|we|you|he|she|they|it|the|my|our)\b", after, re.IGNORECASE):
            continue  # "... once I finish" is a conjunction too
        keep(event(a, b, count_value=Decimal(ONCE_WORDS[m["w"].lower()]), unit="count"), a, b)

    half_forms = (
        (_HALF_AFTER_N, lambda m: ((_to_decimal(m["n"]) or Decimal(0)) + Decimal("0.5"), UNIT_OF[m["u"].lower()])),
        (_ONE_AND_HALF, lambda m: (Decimal("1.5"), UNIT_OF[m["u"].lower()])),
        (_HALF_AN, lambda m: ((Decimal(30), "minute") if m["u"].lower() == "hour" else (Decimal("0.5"), "day"))),
    )
    for rx, measure in half_forms:
        for m in rx.finditer(sentence):
            a, b = m.start(), m.end()
            if not _free(taken, a, b) or _blocked(sentence, a):
                continue
            if _RELATIVE_AFTER.match(sentence[b:]) or _RATE_AFTER.match(sentence[b:]):
                continue
            if _WINDOW_BEFORE.search(sentence[:a]):
                continue
            value, unit = measure(m)
            if value <= Decimal("0.5") and rx is _HALF_AFTER_N:
                continue
            keep(event(a, b, amount=value, unit=unit), a, b)

    for m in _DURATION_RE.finditer(sentence):
        a, b = m.start(), m.end()
        if not _free(taken, a, b) or _blocked(sentence, a):
            continue
        if _RELATIVE_AFTER.match(sentence[b:]) or _RATE_AFTER.match(sentence[b:]):
            continue
        if _EVERY_BEFORE.search(sentence[:a]) or _WINDOW_BEFORE.search(sentence[:a]):
            continue
        n = _to_decimal(m["n"])
        if n is None or n <= 0:
            continue
        keep(event(a, b, amount=n, unit=UNIT_OF[m["u"].lower()]), a, b)
    return out


def extract_quantities(text: str, *, anchor: Optional[datetime] = None) -> list[dict]:
    """Event and state quantities from one authored user segment. Pure and deterministic.

    'anchor' is conversations.ts of the span; relative dates resolve only with it.
    """
    out: list[dict] = []
    prev = ""
    for s_off, sentence in _sentences(text or ""):
        taken: list[tuple[int, int]] = []
        out.extend(_states_in(sentence, s_off, taken))
        out.extend(_events_in(sentence, s_off, taken, anchor, prev))
        prev = sentence
    out.sort(key=lambda r: (r["slice_start"], r["kind"]))
    return out


# --- router (section 3.4) ---------------------------------------------------

_Q_STOP = _STOP | frozenset("""
how many much often long number amount money total combined altogether overall sum all whole
did do does have has had am is are was were i my me in on of the a an for to with since this past
currently current latest now these days moment right far so ever spend spent spending cost
between passed after before apart take took it
""".split())
_DATE_DIFF_RE = re.compile(
    r"\bhow many (?:days|weeks|months)\b.*\b(?:between|after|before|since|passed|apart|until)\b"
    r"|\bhow long (?:after|before|between|since|did it take)\b", re.IGNORECASE)
_LATEST_RE = re.compile(r"\b(?:currently|right now|now|these days|latest|at the moment|at present)\b",
                        re.IGNORECASE)
_LATEST_OPENER = re.compile(r"\b(?:how many|how much|what(?:'s| is| was) my|what are my)\b", re.IGNORECASE)
# Precision tuning from the Sprint 4 ablation (spec 3.4: "tune only by the ablation"). Comparisons,
# rates, relative dates and "most recent" are not sums; distinct-thing counts ("how many plants")
# are not event counts. Those stay on today's vector path.
_NOT_AGGREGATE_Q = re.compile(
    r"\b(?:more|less|fewer|difference|compared?|cheaper|save|saved|saving|savings|discount|each|apiece"
    r"|per|average|typical|typically|usually|ago|most recent|last time|first time|percent|percentage"
    r"|when|years|months|a (?:day|week|month|year)|exceed|exceeded)\b",
    re.IGNORECASE)
_TOTAL_CUE = re.compile(r"\b(?:total|in total|altogether|combined|in all|all together)\b", re.IGNORECASE)
_HOW_LONG = re.compile(r"\bhow (?:long|much time)\b", re.IGNORECASE)
_DURATION_Q = re.compile(r"\b(?:how many|number of) (hours|minutes|days|weeks)\b", re.IGNORECASE)
# Sprint 4b: the named items of a count / sum question, split on "," and "and"; a trailing "for X" /
# "at X" phrase is context (who it was for, where), not the thing asked about.
_GROUP_SPLIT = re.compile(r"[,;&]|\band\b", re.IGNORECASE)
_CONTEXT_PREP = re.compile(r"\b(?:for|at)\b", re.IGNORECASE)
_GENERIC_ITEM = frozenset("old recent purchased bought main little big few several whole entire latest".split())
_MULTI_CUE = re.compile(r"\b(?:total|altogether|combined|in all|all together|all (?:the|my|of)|across)\b",
                        re.IGNORECASE)
_MONEY_SUM_Q = re.compile(r"\b(?:how much|total)\b", re.IGNORECASE)
_COUNT_Q_RE = re.compile(r"\b(?:how many|number of) times\b", re.IGNORECASE)
_MONEY_Q = re.compile(r"\b(?:money|spend|spent|cost|costs|pay|paid|raise|raised|price|dollars?|earn|earned"
                      r"|budget|salary|expenses?|bucks|save|saved)\b|\$", re.IGNORECASE)
_UNIT_Q = re.compile(r"\b(hours?|minutes?|days?|weeks?)\b", re.IGNORECASE)
_BETWEEN = re.compile(r"\bbetween\s+(?P<a>.+?)\s+and\s+(?P<b>.+?)(?:\?|$)", re.IGNORECASE)


@dataclass(frozen=True)
class AggregateQuery:
    route: str  # count | sum | date_diff | latest | lookup
    item_tokens: tuple[str, ...] = ()
    unit_class: Optional[str] = None  # count | money | duration | date
    target_unit: Optional[str] = None  # hour | minute | day | week
    items: tuple[tuple[str, ...], ...] = field(default_factory=tuple)
    item: str = ""  # the question's item words, for the rendered line
    item_phrases: tuple[str, ...] = ()  # date_diff: the two event phrases, embedded to find their turns
    # count / sum (Sprint 4b): ((item tokens, context tokens), ...) per named item, and whether the
    # question asks for a total over several things ("in total", "combined", "across all").
    groups: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = ()
    multi: bool = False


@dataclass(frozen=True)
class AggregateResult:
    route: str
    item: str
    value: Optional[Decimal]
    unit: Optional[str]
    rows: int
    span_ids: tuple[int, ...] = ()


def token_variants(tokens: list[str]) -> tuple[str, ...]:
    """Each token plus a naive singular/plural twin, so 'games' meets 'game'."""
    out: list[str] = []
    for tok in tokens:
        singular = tok[:-1] if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss") else None
        plural = tok + "s" if not tok.endswith("s") else None
        for v in (tok, singular, plural):
            if v and v not in out:
                out.append(v)
    return tuple(out)


def _q_tokens(text: str) -> list[str]:
    return [t for t in normalize_surface(text).split()
            if t not in _Q_STOP and not t.isdigit() and t not in WORD_NUMBERS and t not in UNIT_OF
            and len(t) > 1]


def _event_phrase(part: str) -> str:
    """'the day I repotted the fern' -> 'I repotted the fern' (bounded; embedded, never stored)."""
    p = re.sub(r"^\s*(?:the\s+(?:day|time|date|week|night|morning|evening)\s+(?:when\s+|that\s+)?)", "",
               part.strip(), flags=re.IGNORECASE)
    return p.strip(" ?.!,'\"")[:200]


def _item_groups(question: str) -> tuple[tuple[tuple[str, ...], tuple[str, ...]], ...]:
    out: list[tuple[tuple[str, ...], tuple[str, ...]]] = []
    for part in _GROUP_SPLIT.split(question):
        m = _CONTEXT_PREP.search(part)
        head, ctx = (part[:m.start()], part[m.end():]) if m else (part, "")
        items = tuple(t for t in _q_tokens(head) if t not in _GENERIC_ITEM)
        context = tuple(t for t in _q_tokens(ctx) if t not in _GENERIC_ITEM)
        if items:
            out.append((items, context))
        elif context and out:
            out[-1] = (out[-1][0], out[-1][1] + context)
    return tuple(out)


def _counted(query: AggregateQuery, question: str) -> AggregateQuery:
    return replace(query, groups=_item_groups(question), multi=bool(_MULTI_CUE.search(question)))


def classify_aggregate(question: str) -> AggregateQuery:
    """Keyword router, not a model. Unknown shapes are 'lookup' (today's vector path)."""
    q = (question or "").strip()
    if not q:
        return AggregateQuery("lookup")
    unit_m = _UNIT_Q.search(q)
    target = UNIT_OF.get(unit_m.group(1).lower()) if unit_m else None
    words = _q_tokens(q)
    tokens = token_variants(words)
    item = " ".join(words)
    if re.search(r"\bhow many (?:months|years)\b", q, re.IGNORECASE):
        return AggregateQuery("lookup")  # no month/year unit in the closed list
    if _DATE_DIFF_RE.search(q):
        m = _BETWEEN.search(q)
        if not m:
            return AggregateQuery("lookup")
        items = tuple(token_variants(_q_tokens(part)) for part in (m["a"], m["b"]))
        if not all(items):
            return AggregateQuery("lookup")
        phrases = tuple(_event_phrase(part) for part in (m["a"], m["b"]))
        return AggregateQuery("date_diff", tokens, "date", target or "day", items, item, phrases)
    if _NOT_AGGREGATE_Q.search(q):
        return AggregateQuery("lookup")
    if _LATEST_RE.search(q) and _LATEST_OPENER.search(q):
        unit_class = "money" if _MONEY_Q.search(q) and "how many" not in q.lower() else "count"
        return AggregateQuery("latest", tokens, unit_class, item=item)
    duration = _DURATION_Q.search(q)
    if duration:
        return _counted(AggregateQuery("sum", tokens, "duration", UNIT_OF[duration.group(1).lower()], item=item), q)
    if _HOW_LONG.search(q):
        if _TOTAL_CUE.search(q):
            return _counted(AggregateQuery("sum", tokens, "duration", None, item=item), q)
        return AggregateQuery("lookup")
    if _COUNT_Q_RE.search(q):
        return _counted(AggregateQuery("count", tokens, "count", item=item), q)
    if _MONEY_Q.search(q) and _MONEY_SUM_Q.search(q):
        return _counted(AggregateQuery("sum", tokens, "money", item=item), q)
    return AggregateQuery("lookup")


# --- aggregate-time restatement rules (Sprint 4 follow-up) -------------------

def _measure(row: dict) -> Optional[Decimal]:
    return row.get("count_value") if row.get("unit") == "count" else row.get("amount")


def _same_item(a: str, b: str) -> bool:
    ta, tb = set((a or "").split()), set((b or "").split())
    if not ta or not tb:
        return False
    return len(ta & tb) / min(len(ta), len(tb)) >= 0.5


def _stated_order(row: dict) -> tuple:
    t = row.get("event_time") or datetime.min.replace(tzinfo=timezone.utc)
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    d = row.get("event_date") or t.date()
    return (d, t, row.get("span_id") or 0)


def collapse_restatements(rows: list[dict]) -> list[dict]:
    """The rows that are separate events, from the rows one aggregate matched. Pure.

    1. Running totals ("six times now", "so far", "a total of"): the latest running total of a
       unit replaces every earlier row of that unit; later plain events still add to it.
    2. Restatements: a row with the same unit, the same value and the same item (half of the
       smaller item's tokens shared) as a kept row is the same event when either row carries a
       recap cue ("recently", "like I said") or both carry the same explicit event_date.
    Two plain mentions with no date ("I spent $15 on coffee." twice) stay two events.
    """
    ordered = sorted(rows, key=lambda r: (r.get("event_time") or datetime.min, r.get("span_id") or 0))
    latest_total: dict[Optional[str], dict] = {}
    for r in sorted(ordered, key=_stated_order):  # Sprint 4b: the stated date first, then the session time
        if r.get("mention") == "running_total":
            latest_total[r.get("unit")] = r
    survivors = []
    for r in ordered:
        total = latest_total.get(r.get("unit"))
        if total is not None and r is not total:
            if r.get("mention") == "running_total" or _stated_order(r) <= _stated_order(total):
                continue
            if _measure(r) == _measure(total) and _same_item(r.get("item_canon", ""), total.get("item_canon", "")):
                continue  # "we've met up twice before" restates "twice already"
        survivors.append(r)
    kept: list[dict] = []
    # Per (unit, value) bucket: every kept row, kept recaps, and kept rows by explicit date. A plain
    # undated row can only restate a kept recap, so it is checked against recaps only.
    buckets: dict[tuple, tuple[list[dict], list[dict], dict]] = {}
    for r in survivors:
        rows_b, recaps_b, by_date_b = buckets.setdefault((r.get("unit"), _measure(r)), ([], [], {}))
        if r.get("mention") == "recap":
            pool = rows_b
        else:
            pool = recaps_b + by_date_b.get(r.get("event_date"), []) if r.get("event_date") else recaps_b
        item = r.get("item_canon", "")
        if any(_same_item(k.get("item_canon", ""), item) for k in pool):
            continue
        kept.append(r)
        rows_b.append(r)
        if r.get("mention") == "recap":
            recaps_b.append(r)
        if r.get("event_date") is not None:
            by_date_b.setdefault(r.get("event_date"), []).append(r)
    return kept


def stem(tok: str) -> str:
    return tok[:-1] if len(tok) > 3 and tok.endswith("s") and not tok.endswith("ss") else tok


_ROW_WORD = re.compile(r"[a-z0-9]+")




def _group_hit(row: dict, items: set[str], context: set[str]) -> bool:
    """A row is about one named item when its item words or its summary hold at least two of that
    item's words (one, for a one-word item). Context words ("for Rex", "at the market") never count."""
    words = {stem(t) for t in (row.get("item_canon") or "").split()}
    words |= {stem(t) for t in _ROW_WORD.findall((row.get("summary") or "").lower())}
    hit = words & items
    if not hit:
        return False
    return len(hit) >= min(2, len(items))


def select_rows(query: AggregateQuery, rows: list[dict]) -> list[dict]:
    """The separate events one count / sum answers from, or [] to inject nothing (Sprint 4b). Pure.

    Keeps rows that name one of the question's items, collapses restatements, then abstains when a
    named item has no row (a partial total is a wrong total) or when a total over several things
    rests on one row.
    """
    groups = query.groups or ((tuple(query.item_tokens), ()),)
    sets = [({stem(t) for t in items}, {stem(t) for t in context}) for items, context in groups]
    matched = [r for r in rows if any(_group_hit(r, i, c) for i, c in sets)]
    kept = collapse_restatements(matched)
    if not kept:
        return []
    if any(not any(_group_hit(r, i, c) for r in kept) for i, c in sets):
        return []
    if query.multi and len(sets) == 1 and len(kept) == 1:
        return []
    return kept


def event_date_from_turn(text: str, item_tokens, *, anchor: datetime) -> date:
    """The date one turn gives for an event: a date phrase in the sentence that names the event
    ("on February 26th", "yesterday", "3 days ago", "last Tuesday"), else the turn's own date."""
    wanted = set(item_tokens or ())
    best, best_score = "", 0
    for _off, sentence in _sentences(text or ""):
        score = len(wanted & set(_content_tokens(sentence)))
        if score > best_score:
            best, best_score = sentence, score
    resolved = _resolve_date(best, anchor) if best else None
    return resolved or anchor.date()


# --- renderer ---------------------------------------------------------------

def _fmt_decimal(value: Decimal) -> str:
    if value == value.to_integral_value():
        return str(value.quantize(Decimal(1)))
    return format(value.normalize(), "f")


def format_aggregate_line(result: AggregateResult) -> str:
    """One aggregate line. An empty result says so; it never renders a zero it did not sum."""
    item = html.escape(result.item or "", quote=True)
    unit = html.escape(result.unit or "", quote=True)
    if result.value is None or result.rows == 0:
        return (f'<aggregate op="{result.route}" item="{item}" value="none" unit="{unit}" rows="0" '
                f'note="no stored quantity"/>')
    spans = ",".join(str(int(s)) for s in result.span_ids[:MAX_RENDERED_SPANS])
    return (f'<aggregate op="{result.route}" item="{item}" value="{_fmt_decimal(result.value)}" '
            f'unit="{unit}" rows="{int(result.rows)}" spans="{spans}"/>')


def attach_aggregate(block: str, line: str) -> str:
    """Put the aggregate line first inside the memory block (or a bare block when no excerpts)."""
    if not line:
        return block
    if not (block or "").strip():
        return f"<memory>\n  {line}\n</memory>\n"
    if block.startswith("<memory>\n"):
        return block.replace("<memory>\n", f"<memory>\n  {line}\n", 1)
    return f"{line}\n{block}"
