import datetime
import difflib
import os
import pathlib
import re
import sqlite3

NAME_MATCH_THRESHOLD = 0.8     # tolerance for speech-recognition spelling errors
MAX_SLOTS_OFFERED = 3

db = None

def get_today():
    return datetime.date.today()


class DatabaseError(RuntimeError):
    """The database is missing, can't be opened, or doesn't have the structure the agent needs."""


REQUIRED_SCHEMA = {
    "patients": {"patient_id", "first_name", "last_name", "dob"},
    "appointments": {"appt_id", "patient_id", "department", "doctor", "start", "status"},
    "slots": {"slot_id", "department", "doctor", "start", "taken"},
    "audit_log": {"ts", "session_id", "event", "detail"},
    "turns": {"ts", "session_id", "caller", "reply"},
    "clinic_info": {"info_key", "info_value"},
}

def init_db(path):
    """
    Open an EXISTING database for reading and writing, and verify its structure.
    Raises DatabaseError (with a plain-English reason) instead of creating anything.
    """
    global db
    if not os.path.isfile(path):
        raise DatabaseError(f"Database file not found: {path}")

    uri = pathlib.Path(path).resolve().as_uri() + "?mode=rw"
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as err:
        raise DatabaseError(f"Could not open database {path}: {err}") from err
    try:
        check_schema(conn)
    except sqlite3.Error as err:                  # e.g. the file isn't a SQLite database at all
        conn.close()
        raise DatabaseError(f"Could not read database {path}: {err}") from err
    except DatabaseError:
        conn.close()
        raise
    db = conn


def check_schema(conn):
    # Raise DatabaseError listing every missing table or column.
    problems = []
    for table, needed in REQUIRED_SCHEMA.items():
        found = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if not found:
            problems.append(f"table '{table}' is missing")
        elif needed - found:
            problems.append(f"table '{table}' is missing column(s): {', '.join(sorted(needed - found))}")
    if problems:
        raise DatabaseError("Database structure does not match what the agent needs: " + "; ".join(problems)
                            + ". See schema.sql for the expected structure.")


# =============================================================================
# Logging
# =============================================================================
def audit(session_id, event, detail=""):
    # Record who did what. Never put names or dates of birth in here.
    with db:
        db.execute("INSERT INTO audit_log (ts, session_id, event, detail) VALUES (?, ?, ?, ?)",
                   (datetime.datetime.now().isoformat(timespec="seconds"), session_id, event, detail))


def log_turn(session_id, caller_text, reply_text):
    # Save one exchange. Only for this demo...In production, redact personal details before storing.
    with db:
        db.execute("INSERT INTO turns (ts, session_id, caller, reply) VALUES (?, ?, ?, ?)",
                   (datetime.datetime.now().isoformat(timespec="seconds"), session_id, caller_text, reply_text))

# =============================================================================
# Reading
# =============================================================================
def departments():
    return [row[0] for row in db.execute("SELECT DISTINCT department FROM slots ORDER BY department")]


def find_patient(dob, spoken_words):
    # Exact date of birth, plus a last name close enough to any word the caller said.
    # spoken_words: list of lowercase words (speech-to-text is imperfect, so we are tolerate slips).
    # Returns (patient_id, first_name) or None.

    rows = db.execute("SELECT patient_id, first_name, last_name FROM patients WHERE dob = ?", (dob,)).fetchall()
    for patient_id, first_name, last_name in rows:
        stored = re.sub(r"[^a-z]", "", last_name.lower())
        for word in spoken_words:
            if len(word) >= 3 and difflib.SequenceMatcher(None, word, stored).ratio() >= NAME_MATCH_THRESHOLD:
                return patient_id, first_name
    return None


def upcoming_appointments(patient_id):
    return db.execute(
        "SELECT appt_id, department, doctor, start FROM appointments "
        "WHERE patient_id = ? AND status = 'scheduled' AND start >= ? ORDER BY start",
        (patient_id, get_today().isoformat())).fetchall()


def get_appointment(patient_id, appt_id):
    return db.execute(
        "SELECT appt_id, department, doctor, start FROM appointments "
        "WHERE appt_id = ? AND patient_id = ? AND status = 'scheduled'",
        (appt_id, patient_id)).fetchone()


def appointment_rows(patient_id, appt_ids):
    # This patient's upcoming appointments with these ids, in the same order as appt_ids.
    upcoming = upcoming_appointments(patient_id)
    return [row for appt_id in appt_ids for row in upcoming if row[0] == appt_id]


def open_slots(department):
    return db.execute(
        "SELECT slot_id, department, doctor, start FROM slots "
        "WHERE department = ? AND taken = 0 AND start >= ? ORDER BY start LIMIT ?",
        (department, get_today().isoformat(), MAX_SLOTS_OFFERED)).fetchall()


def slot_rows(slot_ids):
    # The still-open slots with these ids, in the same order as slot_ids.
    if not slot_ids:
        return []
    marks = ",".join("?" * len(slot_ids))
    found = db.execute(
        f"SELECT slot_id, department, doctor, start FROM slots WHERE taken = 0 AND slot_id IN ({marks})",
        slot_ids).fetchall()
    return [row for slot_id in slot_ids for row in found if row[0] == slot_id]


def clinic_info(key):
    # Clinic-owned text to read aloud (e.g. 'hours', 'address'), or None if the clinic hasn't set it.
    row = db.execute("SELECT info_value FROM clinic_info WHERE info_key = ?", (key,)).fetchone()
    return row[0].strip() if row and row[0] and row[0].strip() else None


def patient_busy_at(patient_id, start, ignoring_appt_id=None):
    # True if this patient already has a scheduled appointment at exactly this time (any department).
    row = db.execute(
        "SELECT 1 FROM appointments WHERE patient_id = ? AND status = 'scheduled' AND start = ? "
        "AND appt_id IS NOT ? LIMIT 1", (patient_id, start, ignoring_appt_id)).fetchone()
    return row is not None

# =============================================================================
# Changing
# =============================================================================
def _free_time(department, doctor, start):
    # Make this time bookable again. Reuses the slot row for that time if there is one, so a time
    # never ends up listed twice. Must be called inside a transaction (the callers do).

    rows = db.execute("SELECT slot_id, taken FROM slots WHERE department = ? AND doctor = ? AND start = ?",
                      (department, doctor, start)).fetchall()
    if not rows:
        db.execute("INSERT INTO slots (department, doctor, start, taken) VALUES (?, ?, ?, 0)",
                   (department, doctor, start))
    elif all(taken for _, taken in rows):
        db.execute("UPDATE slots SET taken = 0 WHERE slot_id = ?", (rows[0][0],))


def _claim_slot(slot_id):
    # Take an open slot. Returns (department, doctor, start), or None if it is gone
    # The UPDATE only succeeds while taken = 0, so two callers can never both get the same slot.

    if db.execute("UPDATE slots SET taken = 1 WHERE slot_id = ? AND taken = 0", (slot_id,)).rowcount != 1:
        return None
    return db.execute("SELECT department, doctor, start FROM slots WHERE slot_id = ?", (slot_id,)).fetchone()


def book_appointment(patient_id, slot_id):
    # Book a NEW appointment for this patient in an open slot. Returns the new appt_id, or None if the
    # slot has just been taken or the patient already has an appointment at that time. All or nothing.

    with db:
        slot = db.execute("SELECT start FROM slots WHERE slot_id = ?", (slot_id,)).fetchone()
        if slot is None or patient_busy_at(patient_id, slot[0]):
            return None
        claimed = _claim_slot(slot_id)
        if claimed is None:
            return None
        cur = db.execute(
            "INSERT INTO appointments (patient_id, department, doctor, start, status) "
            "VALUES (?, ?, ?, ?, 'scheduled')", (patient_id, *claimed))
        return cur.lastrowid


def cancel_appointment(patient_id, appt_id):
    # Cancel and free the time. Returns False if it isn't this patient's scheduled appointment."""
    with db:
        appt = get_appointment(patient_id, appt_id)
        if appt is None:
            return False
        db.execute("UPDATE appointments SET status = 'cancelled' WHERE appt_id = ? AND patient_id = ?",
                   (appt_id, patient_id))
        _free_time(appt[1], appt[2], appt[3])
    return True


def reschedule_appointment(patient_id, appt_id, slot_id):
    # Move an appointment to an open slot in the same department. Returns False if not possible
    # (not this patient's appointment, slot gone or in another department, or the patient already
    # has a different appointment at the new time). All or nothing.

    with db:
        appt = get_appointment(patient_id, appt_id)
        slot = db.execute("SELECT department, start FROM slots WHERE slot_id = ?", (slot_id,)).fetchone()
        if appt is None or slot is None or slot[0] != appt[1]:
            return False
        if patient_busy_at(patient_id, slot[1], ignoring_appt_id=appt_id):
            return False
        claimed = _claim_slot(slot_id)
        if claimed is None:
            return False
        _free_time(appt[1], appt[2], appt[3])                                # free the old time
        db.execute("UPDATE appointments SET doctor = ?, start = ? WHERE appt_id = ? AND patient_id = ?",
                   (claimed[1], claimed[2], appt_id, patient_id))
    return True
