"""Turn phrases like 'by Friday' or 'next week' into real dates, relative to the note's date.

Why not let the LLM do all of this? LLMs are bad at "what day is next Friday" unless you give them
today's date, and even then they slip. Doing it in plain code makes it testable and predictable.
"""
import re
from datetime import date, timedelta

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august",
          "september", "october", "november", "december"]
MONTH_ABBR = {m[:3]: i + 1 for i, m in enumerate(MONTHS)}


def _next_weekday(today: date, idx: int) -> date:
    delta = (idx - today.weekday()) % 7
    if delta == 0:
        delta = 7  # "by Friday" said on a Friday means next Friday
    return today + timedelta(days=delta)


def parse_due(text: str, today: date) -> str | None:
    """Return an ISO date string found in `text`, or None. Never guesses when unsure."""
    if not text:
        return None
    t = text.lower()

    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        except ValueError:
            pass

    if re.search(r"\btoday\b|\bend of (the )?day\b|\beod\b", t):
        return today.isoformat()
    if re.search(r"\btomorrow\b", t):
        return (today + timedelta(days=1)).isoformat()
    m = re.search(r"\bin (\d+) days?\b", t)
    if m:
        return (today + timedelta(days=int(m[1]))).isoformat()
    m = re.search(r"\bin (\d+) weeks?\b", t)
    if m:
        return (today + timedelta(weeks=int(m[1]))).isoformat()

    # "12 jan", "12th of january", "january 12"
    month_re = "|".join(MONTHS + list(MONTH_ABBR))
    for pat, order in ((rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({month_re})\b", "dm"),
                       (rf"\b({month_re})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b", "md")):
        m = re.search(pat, t)
        if m:
            day, mon = (m[1], m[2]) if order == "dm" else (m[2], m[1])
            mon_n = MONTH_ABBR[mon[:3]]
            try:
                d = date(today.year, mon_n, int(day))
                if d < today - timedelta(days=30):  # clearly meant next year
                    d = date(today.year + 1, mon_n, int(day))
                return d.isoformat()
            except ValueError:
                pass

    if re.search(r"\bend of (the )?week\b|\bthis week\b", t):
        return _next_weekday(today, 4).isoformat() if today.weekday() < 4 else today.isoformat()
    if re.search(r"\bnext week\b", t):
        return (today + timedelta(days=7 - today.weekday() + 4)).isoformat()  # Friday of next week
    if re.search(r"\bend of (the )?month\b", t):
        nxt = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
        return (nxt - timedelta(days=1)).isoformat()

    for i, wd in enumerate(WEEKDAYS):
        m = re.search(rf"\b(next\s+)?{wd}\b", t)
        if m:
            d = _next_weekday(today, i)
            if m[1]:
                # "next Monday" = Monday of the following calendar week
                d = today + timedelta(days=(7 - today.weekday()) + i)
            return d.isoformat()
    return None
