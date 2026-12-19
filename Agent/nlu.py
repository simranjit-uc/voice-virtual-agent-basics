import datetime
import difflib
import re

MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4,
    "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8,
    "september": 9, "sept": 9, "sep": 9, "october": 10, "oct": 10,
    "november": 11, "nov": 11, "december": 12, "dec": 12,
}
MONTH_RE = "|".join(sorted(MONTHS, key=len, reverse=True))

WEEKDAYS = {
    "monday": 0, "mon": 0, "tuesday": 1, "tues": 1, "tue": 1, "wednesday": 2, "wed": 2,
    "thursday": 3, "thurs": 3, "thur": 3, "thu": 3, "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5, "sunday": 6, "sun": 6,
}

ORDINAL_WORDS = {
    "first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3,
    "fourth": 4, "4th": 4, "fifth": 5, "5th": 5, "last": -1, "final": -1,
}
NUMBER_WORDS = {"one": 1, "1": 1, "two": 2, "2": 2, "three": 3, "3": 3, "four": 4, "4": 4, "five": 5, "5": 5}
ORDINAL_FILLER = {
    "number", "option", "choice", "the", "please", "uh", "um", "uhm", "i", "ill", "i'll", "take",
    "choose", "pick", "want", "would", "like", "select", "go", "with", "for", "lets", "let's",
    "well", "okay", "ok", "yes", "yeah", "ill", "id", "i'd",
}

DEPARTMENT_SYNONYMS = {
    "heart": "cardiology", "cardiac": "cardiology", "cardiologist": "cardiology",
    "skin": "dermatology", "dermatologist": "dermatology",
    "bone": "orthopedics", "bones": "orthopedics", "orthopaedics": "orthopedics",
    "orthopedic": "orthopedics", "orthopaedic": "orthopedics",
}

YES_WORDS = {"yes", "yeah", "yep", "yup", "correct", "right", "sure", "ok", "okay",
             "absolutely", "affirmative", "confirm", "definitely"}
NO_WORDS = {"no", "nope", "nah", "not", "never", "wrong", "incorrect", "negative", "don't", "dont", "won't"}
YES_PHRASES = ("go ahead", "please do", "do it", "sounds good", "that works")
NO_PHRASES = ("never mind", "nevermind", "no thanks", "no thank you")


def words(text):
    """Lowercase word tokens. Keeps apostrophes so "don't" stays as one word."""
    return re.findall(r"[a-z0-9]+(?:'[a-z]+)?", text.lower())


# =============================================================================
# What does the caller want?
# =============================================================================

# Each pattern is a plain regex over the lowercase text. Kept as named constants so the ORDER in
# parse_request() is the only place that decides which intent wins when a phrase fits several.
AGENT_RE = (r"\b(agent|representative|operator|human|receptionist)\b|real person|\b(a|an) (person|human)\b|"
            r"transfer me|(speak|talk) (to|with) (a |an )?(person|someone|somebody)")
GOODBYE_RE = r"\b(bye|goodbye|hang up)\b"
CANCEL_RE = r"\bcancel\w*"
RESCHEDULE_RE = (r"\b(reschedul\w*|postpone\w*|move|change|push (it )?back)\b|"
                 r"(different|another|other) (time|day|date)")
# "change my address / phone / email" is not rescheduling, and we can't do it yet.
CONTACT_UPDATE_RE = (r"\b(change|update|new|correct)\b.{0,15}\b(my|our|the)\b.{0,12}"
                     r"\b(address|phone|number|email|insurance)\b")
BOOK_RE = (r"\b(book\w*|new appointment|availability|available)\b|"
           r"\bopen (slots?|times?|appointments?)\b|"
           r"(make|schedule|set up|need|want|get) (an |a )?(new )?(appointment|visit)\b|"
           r"\bsee (a|an|the) (doctor|specialist|\w+ologist)\b")
RECORDS_RE = (r"\b(medical|health|patient) (records?|history|files?|charts?)\b|\b(my|the) (records?|charts?)\b|"
              r"\b(test|lab|blood|x-?ray|imaging|scan|mri) (results?|reports?)\b|\bresults\b|\brecords\b")
HOURS_RE = (r"\bhours\b|\bopening (hours|times)\b|\b(are|is) (you|the (clinic|office|hospital)) (open|closed)\b|"
            r"\b(do|does|will) (you|the (clinic|office|hospital)) (open|close)\b")
LOCATION_RE = (r"\b(where|address|directions?|located|location|parking)\b|\b(find|get to) (you|the clinic)\b|"
               r"\bhow (do|can) i get (there|to you)\b|\bwhat (street|floor)\b")
CLINIC_INFO_RE = r"\bclinic (info|information|details)\b|\babout (the|your) (clinic|hospital)\b"
LIST_RE = (r"\b(check|list|upcoming)\b|\bnext (appointment|visit)\b|\bdo i have\b|"
           r"\b(what|when|which|see|hear|tell|view)\b.{0,20}\bschedule\b|"
           r"\bappointments?\b.*\b(when|what|which|see|hear|tell|view|any)\b|"
           r"\b(when|what|which|see|hear|tell|view|any)\b.*\bappointments?\b")
APPOINTMENTS_TOPIC_RE = r"\b(appointments?|schedul\w*|visits?)\b"


def parse_request(text):
    # One of: agent, goodbye, cancel, reschedule, book, records, clinic_info, list, appointments,
    # or None. ORDER MATTERS: the first pattern that fits wins, so the specific ones come first.

    t = text.lower().replace("’", "'")
    if re.search(AGENT_RE, t):
        return "agent"
    if re.search(GOODBYE_RE, t):
        return "goodbye"
    if re.search(CANCEL_RE, t):
        return "cancel"
    if re.search(CONTACT_UPDATE_RE, t):
        return None
    if re.search(RESCHEDULE_RE, t):
        return "reschedule"
    if re.search(BOOK_RE, t):
        return "book"
    if re.search(RECORDS_RE, t):
        return "records"
    if re.search(HOURS_RE, t) or re.search(LOCATION_RE, t) or re.search(CLINIC_INFO_RE, t):
        return "clinic_info"
    if re.search(LIST_RE, t):
        return "list"
    if re.search(APPOINTMENTS_TOPIC_RE, t):
        return "appointments"
    return None


def clinic_topics(text):
    # Which clinic_info rows the caller wants: ['hours'], ['address'], or both

    t = text.lower().replace("’", "'")
    hours, where = bool(re.search(HOURS_RE, t)), bool(re.search(LOCATION_RE, t))
    if hours and not where:
        return ["hours"]
    if where and not hours:
        return ["address"]
    return ["hours", "address"]


def parse_command(text):
    # Things a caller can say at ANY point: 'repeat' or 'start_over'
    t = text.lower()
    if re.search(r"\b(repeat|pardon|come again)\b|say (that|it) again", t):
        return "repeat"
    if re.search(r"start over|main menu|go back|begin again|from the top", t):
        return "start_over"
    return None


def is_greeting(text):
    w = set(words(text))
    return bool(w & {"hello", "hi", "hey", "good"}) and w <= {
        "hello", "hi", "hey", "good", "morning", "afternoon", "evening", "there", "uh", "um"}


def yes_no(text):
    # 'yes', 'no', or None. Anything unclear is None, so only a clear yes ever counts as one.
    t = text.lower()
    w = set(words(text))
    yes = bool(w & YES_WORDS) or any(p in t for p in YES_PHRASES)
    no = bool(w & NO_WORDS) or any(p in t for p in NO_PHRASES)
    if yes and no:
        return None           # "that's not right" has both. Ask again rather than guess.
    return "yes" if yes else "no" if no else None


def says_done(text):
    # 'That's all', 'nothing else', 'no thanks'.
    return yes_no(text) == "no" or bool(re.search(
        r"that'?s all|that is all|nothing( else)?|i'?m (good|all set|done)|all set", text.lower()))


# =============================================================================
# Names and dates
# =============================================================================

def parse_spelled(text):
    # 'S I N G H' or 'S. I. N. G. H.' -> 'singh'. None if it isn't proper spelling.
    tokens = re.findall(r"[a-z]+", text.lower())
    letters = [t for t in tokens if len(t) == 1]
    if len(letters) >= 2 and len(letters) >= 0.6 * len(tokens):
        return "".join(letters)
    return None


def name_candidates(text):
    # Words that might be a last name: spoken words, plus a spelled-out name if there is one.
    candidates = [w for w in re.findall(r"[a-z]+", text.lower()) if len(w) >= 3]
    spelled = parse_spelled(text)
    if spelled:
        candidates.append(spelled)
    return candidates


def make_date(year, month, day):
    try:
        return datetime.date(year, month, day)
    except ValueError:
        return None


def parse_dob(text):
    # A full date with a 4-digit year, as ISO text, or None. Handles what smart_format produces.
    t = text.lower()
    found = None

    m = re.search(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", t)
    if m:
        found = make_date(int(m[1]), int(m[2]), int(m[3]))
    if not found:
        m = re.search(r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b", t)
        if m:                                           # month first, unless that can't be a month
            first, second = int(m[1]), int(m[2])
            month, day = (first, second) if first <= 12 else (second, first)
            found = make_date(int(m[3]), month, day)
    if not found:
        m = re.search(rf"\b({MONTH_RE})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s*(?:of\s+)?(\d{{4}})\b", t)
        if m:
            found = make_date(int(m[3]), MONTHS[m[1]], int(m[2]))
    if not found:
        m = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({MONTH_RE})\.?\s*,?\s*(\d{{4}})\b", t)
        if m:
            found = make_date(int(m[3]), MONTHS[m[2]], int(m[1]))

    if found and 1900 <= found.year and found < datetime.date.today():
        return found.isoformat()
    return None


# =============================================================================
# Choosing from a list the caller just heard
# =============================================================================

def parse_ordinal(text):
    # 1..5 for first..fifth, -1 for last, 0 for none.

    # Bare numbers only count when they are the whole answer ("number two", "2"), because "the cardiology one" must not be read as "number one".

    w = words(text)
    for word in w:
        if word in ORDINAL_WORDS:
            return ORDINAL_WORDS[word]
    rest = [word for word in w if word not in ORDINAL_FILLER]
    if len(rest) == 1 and rest[0] in NUMBER_WORDS:
        return NUMBER_WORDS[rest[0]]
    return 0


def parse_department(text, department_names):
    # The lowercase department the caller named (also by synonym or a close misspelling), else ''
    names = [d.lower() for d in department_names]
    for word in words(text):
        if word in DEPARTMENT_SYNONYMS and DEPARTMENT_SYNONYMS[word] in names:
            return DEPARTMENT_SYNONYMS[word]
        for name in names:
            if len(word) >= 5 and difflib.SequenceMatcher(None, word, name).ratio() >= 0.8:
                return name
    return ""


def parse_time(text):
    # '2 PM' or '10:30 AM' -> (hour24, minute), or None.
    m = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)", text.lower())
    if not m:
        return None
    hour, minute = int(m[1]) % 12, int(m[2] or 0)
    if m[3].startswith("p"):
        hour += 12
    return hour, minute


def choose_row(rows, text, department_names):
    # Which of these rows did the caller mean ? Rows are (id, department, doctor, start_iso).

    t = text.lower()
    matches = list(rows)
    had_hint = False

    department = parse_department(text, department_names)
    if department:
        had_hint = True
        matches = [r for r in matches if r[1].lower() == department]

    weekday = next((WEEKDAYS[w] for w in words(text) if w in WEEKDAYS), None)
    if weekday is not None:
        had_hint = True
        matches = [r for r in matches if datetime.datetime.fromisoformat(r[3]).weekday() == weekday]

    month_day = re.search(rf"\b({MONTH_RE})\.?\s+(\d{{1,2}})\b", t) or None
    day_month = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({MONTH_RE})\b", t)
    if month_day or day_month:
        month = MONTHS[month_day[1]] if month_day else MONTHS[day_month[2]]
        day = int(month_day[2]) if month_day else int(day_month[1])
        had_hint = True
        matches = [r for r in matches
                   if (lambda d: d.month == month and d.day == day)(datetime.datetime.fromisoformat(r[3]))]
    else:
        day_only = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)\b", t)
        if day_only and int(day_only[1]) > 5:          # "19th" is a date; "2nd" is "second"
            had_hint = True
            matches = [r for r in matches
                       if datetime.datetime.fromisoformat(r[3]).day == int(day_only[1])]

    clock = parse_time(text)
    if clock:
        had_hint = True
        matches = [r for r in matches
                   if (lambda d: (d.hour, d.minute) == clock)(datetime.datetime.fromisoformat(r[3]))]
    elif "morning" in t:
        had_hint = True
        matches = [r for r in matches if datetime.datetime.fromisoformat(r[3]).hour < 12]
    elif "afternoon" in t:
        had_hint = True
        matches = [r for r in matches if datetime.datetime.fromisoformat(r[3]).hour >= 12]

    ordinal = parse_ordinal(text)
    if ordinal:
        had_hint = True
        i = ordinal - 1 if ordinal > 0 else ordinal
        matches = [matches[i]] if -len(matches) <= i < len(matches) else []

    return matches, had_hint
