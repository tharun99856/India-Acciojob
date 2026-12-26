from __future__ import annotations

import re
from datetime import date, datetime, timedelta

from .config import now_ist, settings

SLOTS = ("morning", "afternoon", "evening")
MAX_DAYS_AHEAD = 3
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
    "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9,
    "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
    "जनवरी": 1, "फ़रवरी": 2, "फरवरी": 2, "मार्च": 3, "अप्रैल": 4, "मई": 5, "जून": 6, "जुलाई": 7,
    "अगस्त": 8, "सितंबर": 9, "अक्टूबर": 10, "नवंबर": 11, "दिसंबर": 12,
    "ஜனவரி": 1, "பிப்ரவரி": 2, "மார்ச்": 3, "ஏப்ரல்": 4, "மே": 5, "ஜூன்": 6, "ஜூலை": 7,
    "ஆகஸ்ட்": 8, "செப்டம்பர்": 9, "அக்டோபர்": 10, "நவம்பர்": 11, "டிசம்பர்": 12,
}

_REL_LATIN = [
    ("day after tomorrow", 2), ("day after tommorow", 2), ("day after tomorow", 2), ("day after tmrw", 2),
    ("day after tmr", 2), ("overmorrow", 2),
    ("naalai marunaal", 2), ("nalai marunal", 2), ("naalaikku marunaal", 2), ("nalaiku marunal", 2),
    ("tomorrow", 1), ("tommorow", 1), ("tommorrow", 1), ("tomorow", 1), ("tomoro", 1), ("tmrw", 1),
    ("tmr", 1), ("tomm", 1),
    ("parso", 2), ("parson", 2), ("parsoon", 2), ("parsu", 2), ("parsön", 2),
    ("kal", 1), ("kl", 1),
    ("naalaikku", 1), ("naalaiku", 1), ("nalaikku", 1), ("nalaiku", 1), ("naliku", 1), ("naalaikki", 1), ("naalai", 1), ("nalai", 1),
    ("today", 0), ("tonight", 0), ("aaj", 0), ("aj", 0), ("indru", 0), ("inniki", 0), ("innaiku", 0),
    ("innikku", 0),
]
_REL_INDIC = [
    ("நாளை மறுநாள்", 2), ("நாளைமறுநாள்", 2), ("நாளைக்கு மறுநாள்", 2),
    ("परसों", 2), ("परसो", 2), ("कल", 1), ("आज", 0),
    ("நாளை", 1), ("இன்று", 0), ("இன்னைக்கு", 0),
]

_WEEKDAY_WORDS = {
    "monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3, "friday": 4, "fri": 4, "saturday": 5, "sat": 5,
    "sunday": 6,
    "somvar": 0, "mangalvar": 1, "mangal": 1, "budhvar": 2, "budh": 2, "guruvar": 3, "veervar": 3,
    "brihaspativar": 3, "shukravar": 4, "shukra": 4, "shanivar": 5, "shani": 5, "ravivar": 6, "itvaar": 6,
    "itwar": 6,
    "सोमवार": 0, "मंगलवार": 1, "बुधवार": 2, "गुरुवार": 3, "बृहस्पतिवार": 3, "शुक्रवार": 4,
    "शनिवार": 5, "रविवार": 6,
    "திங்கள்": 0, "செவ்வாய்": 1, "புதன்": 2, "வியாழன்": 3, "வெள்ளி": 4, "சனி": 5, "ஞாயிறு": 6,
}

_SLOT_WORDS = [
    ("before noon", "morning"), ("forenoon", "morning"), ("after lunch", "afternoon"), ("after noon", "afternoon"),
    ("afternoon", "afternoon"), ("aftrnoon", "afternoon"), ("noon", "afternoon"), ("lunch", "afternoon"),
    ("morning", "morning"), ("mrng", "morning"), ("morng", "morning"), ("morn", "morning"),
    ("evening", "evening"), ("evng", "evening"), ("eve", "evening"), ("tonight", "evening"), ("night", "evening"),
    ("subah", "morning"), ("subha", "morning"), ("savere", "morning"), ("sawere", "morning"), ("savera", "morning"),
    ("dopahar", "afternoon"), ("dopehar", "afternoon"), ("dupahar", "afternoon"), ("dophar", "afternoon"),
    ("dopaher", "afternoon"), ("dopahr", "afternoon"),
    ("shaam", "evening"), ("sham", "evening"), ("shyam", "evening"), ("raat", "evening"),
    ("kaalai", "morning"), ("kalai", "morning"), ("madhiyam", "afternoon"), ("mathiyam", "afternoon"),
    ("maalai", "evening"), ("malai", "evening"), ("saayangaalam", "evening"), ("saayangalam", "evening"), ("sayangalam", "evening"),
    ("saayankalam", "evening"), ("sayankalam", "evening"), ("saayangaalam", "evening"), ("iravu", "evening"),
]
_SLOT_INDIC = [
    ("सुबह", "morning"), ("सवेरे", "morning"), ("दोपहर", "afternoon"), ("शाम", "evening"), ("रात", "evening"),
    ("காலை", "morning"), ("மதியம்", "afternoon"), ("மாலை", "evening"), ("சாயங்காலம்", "evening"),
    ("இரவு", "evening"),
]


def _latin_alt(words) -> str:
    ws = sorted(words, key=len, reverse=True)
    return r"(?<![A-Za-z])(" + "|".join(re.escape(w).replace(r"\ ", r"\s+") for w in ws) + r")(?![A-Za-z])"


_REL_LATIN_RE = re.compile(_latin_alt([p for p, _ in _REL_LATIN]), re.IGNORECASE)
_REL_LATIN_MAP = {p: o for p, o in _REL_LATIN}
_DEV = r"\u0900-\u097F"
_TAM = r"\u0B80-\u0BFF"
_REL_INDIC_RE = re.compile(
    "|".join(
        (rf"(?<![{_DEV}])({re.escape(p)})(?![{_DEV}])" if re.search(f"[{_DEV}]", p)
         else rf"(?<![{_TAM}])({re.escape(p)})")
        for p, _ in sorted(_REL_INDIC, key=lambda x: len(x[0]), reverse=True)
    )
)
_REL_INDIC_MAP = {p: o for p, o in _REL_INDIC}

_WD_LATIN = [w for w in _WEEKDAY_WORDS if re.match(r"[a-z]", w)]
_WD_LATIN_RE = re.compile(_latin_alt(_WD_LATIN), re.IGNORECASE)
_WD_INDIC_RE = re.compile("|".join(
    rf"({re.escape(w)})" for w in sorted([w for w in _WEEKDAY_WORDS if not re.match(r"[a-z]", w)], key=len, reverse=True)
))

_SLOT_LATIN_RE = re.compile(_latin_alt([w for w, _ in _SLOT_WORDS]), re.IGNORECASE)
_SLOT_LATIN_MAP = {w: s for w, s in _SLOT_WORDS}
_SLOT_INDIC_RE = re.compile("|".join(rf"({re.escape(w)})" for w, _ in _SLOT_INDIC))
_SLOT_INDIC_MAP = {w: s for w, s in _SLOT_INDIC}

_TIME_RE = re.compile(r"(?<!\d)(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.?|p\.m\.?|baje|बजे)(?![A-Za-z])", re.IGNORECASE)
_MONTH_ALT = "|".join(sorted((re.escape(m) for m in MONTHS), key=len, reverse=True))
_DATE_DM_RE = re.compile(rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:of\s+)?({_MONTH_ALT})(?![A-Za-z])", re.IGNORECASE)
_DATE_MD_RE = re.compile(rf"(?<![A-Za-z])({_MONTH_ALT})\s*(\d{{1,2}})(?:st|nd|rd|th)?(?!\d)", re.IGNORECASE)
_DATE_NUM_RE = re.compile(r"(?<![\d-])(\d{1,2})[/.](\d{1,2})(?:[/.](\d{2,4}))?(?![\d])")
_DATE_ORD_RE = re.compile(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th|\s*tarikh|\s*tareekh|\s*तारीख|\s*ம்\s*தேதி|\s*தேதி)(?![A-Za-z])", re.IGNORECASE)


def today() -> date:
    return now_ist().date()


def _resolve_dm(day: int, month: int, now: datetime) -> date | None:
    try:
        d = date(now.year, month, day)
    except ValueError:
        return None
    if d < now.date() - timedelta(days=7):
        try:
            d = date(now.year + 1, month, day)
        except ValueError:
            return None
    return d


def parse_day(text: str, now: datetime | None = None) -> date | None:
    now = now or now_ist()
    t = text or ""
    found: list[tuple[int, date]] = []
    for m in _REL_LATIN_RE.finditer(t):
        key = re.sub(r"\s+", " ", m.group(1).lower())
        found.append((m.start(), now.date() + timedelta(days=_REL_LATIN_MAP[key])))
    for m in _REL_INDIC_RE.finditer(t):
        phrase = next(g for g in m.groups() if g)
        found.append((m.start(), now.date() + timedelta(days=_REL_INDIC_MAP[phrase])))
    for rx in (_WD_LATIN_RE, _WD_INDIC_RE):
        for m in rx.finditer(t):
            word = next(g for g in m.groups() if g).lower()
            wd = _WEEKDAY_WORDS[word]
            delta = (wd - now.weekday()) % 7
            found.append((m.start(), now.date() + timedelta(days=delta)))
    for m in _DATE_DM_RE.finditer(t):
        d = _resolve_dm(int(m.group(1)), MONTHS[m.group(2).lower()], now)
        if d:
            found.append((m.start(), d))
    for m in _DATE_MD_RE.finditer(t):
        d = _resolve_dm(int(m.group(2)), MONTHS[m.group(1).lower()], now)
        if d:
            found.append((m.start(), d))
    for m in _DATE_NUM_RE.finditer(t):
        dd, mm = int(m.group(1)), int(m.group(2))
        if 1 <= dd <= 31 and 1 <= mm <= 12:
            d = _resolve_dm(dd, mm, now)
            if d:
                found.append((m.start(), d))
    if not found:
        for m in _DATE_ORD_RE.finditer(t):
            dd = int(m.group(1))
            if 1 <= dd <= 31:
                month, year = now.month, now.year
                if dd < now.day:
                    month = 1 if month == 12 else month + 1
                    year = year + 1 if now.month == 12 else year
                try:
                    found.append((m.start(), date(year, month, dd)))
                except ValueError:
                    pass
    if not found:
        return None
    found.sort(key=lambda x: x[0])
    return found[-1][1]


def parse_slot(text: str) -> str | None:
    t = text or ""
    found: list[tuple[int, str]] = []
    for m in _SLOT_LATIN_RE.finditer(t):
        found.append((m.start(), _SLOT_LATIN_MAP[re.sub(r"\s+", " ", m.group(1).lower())]))
    for m in _SLOT_INDIC_RE.finditer(t):
        found.append((m.start(), _SLOT_INDIC_MAP[next(g for g in m.groups() if g)]))
    for m in _TIME_RE.finditer(t):
        hour = int(m.group(1))
        suffix = m.group(3).lower().replace(".", "")
        if suffix == "pm" and hour < 12:
            hour += 12
        elif suffix == "am" and hour == 12:
            hour = 0
        elif suffix in ("baje", "बजे") and 1 <= hour <= 7:
            hour += 12
        if 0 <= hour < 24:
            found.append((m.start(), hour_to_slot(hour)))
    if not found:
        return None
    found.sort(key=lambda x: x[0])
    return found[-1][1]


def hour_to_slot(hour: int) -> str:
    if hour < 12:
        return "morning"
    if hour < 17:
        return "afternoon"
    return "evening"


def slot_end_hour(slot: str) -> int:
    return dict(zip(SLOTS, settings.slot_end_hours))[slot]


def slot_open(d: date, slot: str, now: datetime | None = None) -> bool:
    now = now or now_ist()
    if d != now.date():
        return True
    return now.hour < slot_end_hour(slot)


def day_problem(d: date, slot: str | None, now: datetime | None = None) -> str | None:
    now = now or now_ist()
    t = now.date()
    if d < t:
        return "past"
    if d > t + timedelta(days=MAX_DAYS_AHEAD):
        return "too_far"
    if d.weekday() == 6:
        return "sunday"
    if d == t:
        if slot and not slot_open(d, slot, now):
            return "slot_ended"
        if not slot and not any(slot_open(d, s, now) for s in SLOTS):
            return "day_over"
    return None


def allowed_days(now: datetime | None = None, slot: str | None = None) -> list[date]:
    now = now or now_ist()
    out = []
    for i in range(MAX_DAYS_AHEAD + 1):
        d = now.date() + timedelta(days=i)
        if day_problem(d, slot, now) is None:
            out.append(d)
    return out


def nearest_allowed(d: date, slot: str | None, now: datetime | None = None) -> date | None:
    now = now or now_ist()
    days = allowed_days(now, slot)
    if not days:
        return None
    later = [x for x in days if x >= d]
    if later:
        return later[0]
    return days[-1]


def open_slots(d: date, now: datetime | None = None) -> list[str]:
    now = now or now_ist()
    return [s for s in SLOTS if slot_open(d, s, now)]
