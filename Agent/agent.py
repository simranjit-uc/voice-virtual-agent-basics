import datetime
import os
import time

import hospital_db as data
import nlu

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hospital.db")

MAX_RETRIES = 2              # reprompts per question before handing over to a person
MAX_VERIFY_FAILURES = 3
MAX_APPOINTMENTS_READ = 5

MENU_PROMPT = "You can say appointments, clinic hours and location, or medical records."
APPT_MENU_PROMPT = "You can say check my appointments, book, reschedule, or cancel."
WELCOME = "Welcome to Singh clinic. " + MENU_PROMPT
RECORDS_MESSAGE = ("I'm sorry, I'm not connected to the medical records system yet. "
                   "If you'd like to speak with a team member, just say agent.")
MORE_PROMPT = "Is there anything else I can help with?"
DOB_REPROMPT = "Please say your date of birth, for example June 3rd, 1978."
SPELL_PROMPT = "Please spell your last name, one letter at a time."

sessions = {}                # session_id -> session dict. One entry per call.


# =============================================================================
# SESSION: the memory of one call
# =============================================================================

def get_session(session_id):
    # Find or create the memory for one call. Keyed by session id, so calls never mix.
    if session_id not in sessions:
        sessions[session_id] = {
            "history": [],                     # transcript
            "state": "menu",                   # what we are listening for
            "prompt": MENU_PROMPT,             # the last question, for 'repeat' & reprompts
            "retries": 0,                      # consecutive failures to understand
            "verified": False,
            "patient_id": None,
            "first_name": None,
            "dob": None,                       # held between the date-of-birth and name questions
            "verify_failures": 0,
            "pending": None,                   # (request, words) held until verification succeeds
                "action": None,                    # "cancel", "reschedule" or "book"
            "listed": [],                      # appointment ids in the order we read them out
            "target_appt": None,
            "offered_slots": [],               # slot ids in the order we offered them
            "chosen_slot": None,
            "booking_department": None,        # department chosen for a new booking
            "ended": False,
            "end_reason": None,                # "goodbye", "transfer" or "emergency"
        }
    return sessions[session_id]


def ask(s, state, text, prompt=None):
    # Say something AND remember what we are now listening for.
    s["state"] = state
    s["prompt"] = prompt or text
    return text


def end_call(s, reason, reply):
    s["ended"] = True
    s["end_reason"] = reason
    return reply


def reset_flow(s):
    # Forget the in-progress request, not who the caller is.
    s.update(action=None, listed=[], target_appt=None, offered_slots=[], chosen_slot=None,
             booking_department=None, pending=None)


# =============================================================================
# WORDING: Fixed sentences
# =============================================================================

def spoken_when(iso):
    d = datetime.datetime.fromisoformat(iso)
    hour = d.hour % 12 or 12
    ampm = "AM" if d.hour < 12 else "PM"
    clock = f"{hour} {ampm}" if d.minute == 0 else f"{hour}:{d.minute:02d} {ampm}"
    return f"{d:%A}, {d:%B} {d.day} at {clock}"


def describe_appointment(row):
    _, department, doctor, start = row
    return f"{department.lower()} appointment with {doctor} on {spoken_when(start)}"


def describe_slot(row):
    return f"{row[2]} on {spoken_when(row[3])}"


def join_names(names):
    # ['Cardiology', 'Dermatology', 'Orthopedics'] -> 'Cardiology, Dermatology, or Orthopedics'.
    if len(names) <= 2:
        return " or ".join(names)
    return ", ".join(names[:-1]) + ", or " + names[-1]


def read_out(rows, describe):
    ordinals = ["First", "Second", "Third", "Fourth", "Fifth"]
    return " ".join(f"{ordinals[i]}, {describe(row)}." for i, row in enumerate(rows))


# =============================================================================
# ENTRY POINTS
# =============================================================================

def start_call(session_id):
    s = get_session(session_id)
    s["history"].append({"role": "assistant", "text": WELCOME})
    return WELCOME


def respond(session_id, text):
    # The caller said something. Returns what to say back.
    s = get_session(session_id)
    reply = run_turn(session_id, s, text)
    s["history"].append({"role": "caller", "text": text})
    s["history"].append({"role": "assistant", "text": reply})
    return reply


def no_input(session_id):
    # The caller said nothing for a while. Same retry rules as not being understood.
    s = get_session(session_id)
    reply = no_match(session_id, s, "I didn't hear anything. ")
    s["history"].append({"role": "assistant", "text": reply})
    return reply


def run_turn(session_id, s, text):
    request = nlu.parse_request(text)
    command = nlu.parse_command(text)
    if request == "agent":
        data.audit(session_id, "transfer_requested")
        return end_call(s, "transfer", "Of course. I'll transfer you to a team member now.")
    if request == "goodbye":
        return end_call(s, "goodbye", "Thank you for calling. Goodbye!")
    if command == "repeat":
        return s["prompt"]
    if command == "start_over":
        reset_flow(s)
        return ask(s, "menu", "Okay, let's start over. " + MENU_PROMPT, MENU_PROMPT)

    reply = HANDLERS[s["state"]](session_id, s, text)
    if reply is None:
        return no_match(session_id, s, "Sorry, I didn't catch that. ")
    s["retries"] = 0
    return reply


def no_match(session_id, s, lead):
    # 'I didn't understand': reprompt twice, then hand over to a person.
    s["retries"] += 1
    if s["retries"] > MAX_RETRIES:
        data.audit(session_id, "transfer_no_match", s["state"])
        return end_call(s, "transfer",
                        "I'm sorry, I'm having trouble understanding. "
                        "I'll transfer you to a team member who can help.")
    return (lead if s["retries"] == 1 else "I'm still having trouble. ") + s["prompt"]


# =============================================================================
# STATE HANDLERS
# =============================================================================

def route(session_id, s, request, text):
    # What to do with a clear request, wherever in the call it comes up (main menu, appointments
    # menu, "anything else?").

    if request in ("list", "cancel", "reschedule", "book"):
        return start_request(session_id, s, request, text)
    if request == "appointments":                       # they named the topic, not the action
        return ask(s, "appt_menu", "Sure. " + APPT_MENU_PROMPT, APPT_MENU_PROMPT)
    if request == "clinic_info":                        # public information: no verification needed
        return clinic_info_reply(session_id, s, text)
    if request == "records":
        data.audit(session_id, "records_requested")
        return ask(s, "more", RECORDS_MESSAGE + " " + MORE_PROMPT, MORE_PROMPT)
    return None


def handle_menu(session_id, s, text):
    reply = route(session_id, s, nlu.parse_request(text), text)
    if reply:
        return reply
    if nlu.is_greeting(text):
        return ask(s, "menu", "Hello! " + MENU_PROMPT, MENU_PROMPT)
    return None


def handle_appt_menu(session_id, s, text):
    return route(session_id, s, nlu.parse_request(text), text)


CLINIC_INFO_LABELS = {"hours": "our opening hours", "address": "our address"}


def clinic_info_reply(session_id, s, text):
    # Read the clinic's own wording from the database.
    topics = nlu.clinic_topics(text)
    data.audit(session_id, "clinic_info", ",".join(topics))
    parts = []
    for topic in topics:
        info = data.clinic_info(topic)
        parts.append(info if info else f"I'm sorry, I don't have {CLINIC_INFO_LABELS[topic]} on file.")
    return ask(s, "more", " ".join(parts) + " " + MORE_PROMPT, MORE_PROMPT)


def start_request(session_id, s, request, text):
    # Caller identification first.
    if not s["verified"]:
        s["pending"] = (request, text)
        return ask(s, "ask_dob",
                   "I can help with that. First I need to verify your identity. "
                   "Please say your date of birth.", DOB_REPROMPT)
    return run_request(session_id, s, request, text)


def handle_ask_dob(session_id, s, text):
    dob = nlu.parse_dob(text)
    if not dob:
        return None
    s["dob"] = dob
    patient = data.find_patient(dob, nlu.name_candidates(text))
    if patient:
        return verified(session_id, s, patient)
    if s["verify_failures"] > 0:                  # saying the name failed before so we ask for spelling
        return ask(s, "ask_name", "Thank you. " + SPELL_PROMPT, SPELL_PROMPT)
    return ask(s, "ask_name", "Thank you. And your last name?", "Please say your last name.")


def handle_ask_name(session_id, s, text):
    candidates = nlu.name_candidates(text)
    if not candidates:
        return None
    patient = data.find_patient(s["dob"], candidates)
    if patient:
        return verified(session_id, s, patient)

    s["verify_failures"] += 1
    data.audit(session_id, "verify_fail", f"attempt {s['verify_failures']}")
    if s["verify_failures"] >= MAX_VERIFY_FAILURES:
        data.audit(session_id, "verify_locked_out")
        return end_call(s, "transfer",
                        "I'm sorry, I wasn't able to verify your details, so I'll transfer you "
                        "to a team member who can help.")
    s["dob"] = None
    # Deliberately vague: never reveal which detail was wrong.
    return ask(s, "ask_dob",
               "I'm sorry, I couldn't match those details. Let's try again. Please say your date of birth.",
               DOB_REPROMPT)


def verified(session_id, s, patient):
    patient_id, first_name = patient
    s.update(verified=True, patient_id=patient_id, first_name=first_name, dob=None, verify_failures=0)
    data.audit(session_id, "verify_ok", patient_id)
    thanks = f"Thank you, {first_name}."
    if s["pending"]:
        request, said = s["pending"]
        s["pending"] = None
        return thanks + " " + run_request(session_id, s, request, said)
    return ask(s, "menu", thanks + " " + MENU_PROMPT, MENU_PROMPT)


def run_request(session_id, s, request, text):
    if request == "list":
        return list_appointments(session_id, s)
    if request == "book":
        return start_booking(session_id, s, text)
    s["action"] = request
    return choose_appointment(s, text)


def department_name(departments, spoken):
    # The department's name as stored in the database
    return next((d for d in departments if d.lower() == spoken), None)


def start_booking(session_id, s, text):
    # A new appointment.. department first then times.
    s["action"] = "book"
    departments = data.departments()
    if not departments:
        reset_flow(s)
        return ask(s, "more", "I'm sorry, I can't book appointments right now. " + MORE_PROMPT, MORE_PROMPT)
    department = department_name(departments, nlu.parse_department(text, departments))
    if department:
        return offer_booking_slots(s, department)
    return ask(s, "pick_department", f"Which department would you like? You can say {join_names(departments)}.",
               f"Which department? You can say {join_names(departments)}.")


def offer_booking_slots(s, department):
    s["booking_department"] = department
    slots = data.open_slots(department)
    if not slots:
        reset_flow(s)
        return ask(s, "more", f"I'm sorry, there are no open {department.lower()} times right now. " + MORE_PROMPT,
                   MORE_PROMPT)
    s["offered_slots"] = [r[0] for r in slots]
    return ask(s, "pick_slot",
               f"For {department.lower()}, I can offer these times. {read_out(slots, describe_slot)} Which would you like?",
               "Which time would you like? You can say first, second or third.")


def handle_pick_department(session_id, s, text):
    departments = data.departments()
    department = department_name(departments, nlu.parse_department(text, departments))
    if department:
        return offer_booking_slots(s, department)
    if nlu.yes_no(text) == "no":                                 # "no", "never mind": back out
        reset_flow(s)
        return ask(s, "more", "No problem. " + MORE_PROMPT, MORE_PROMPT)
    return None


def list_appointments(session_id, s):
    rows = data.upcoming_appointments(s["patient_id"])[:MAX_APPOINTMENTS_READ]
    data.audit(session_id, "list_appointments", f"{s['patient_id']}: {len(rows)} found")
    if not rows:
        return ask(s, "more", "You don't have any upcoming appointments. " + MORE_PROMPT, MORE_PROMPT)
    s["listed"] = [r[0] for r in rows]
    if len(rows) == 1:
        text = f"You have one upcoming appointment: {describe_appointment(rows[0])}."
    else:
        text = f"You have {len(rows)} upcoming appointments. {read_out(rows, describe_appointment)}"
    return ask(s, "more", text + " I can also book, reschedule, or cancel. " + MORE_PROMPT, MORE_PROMPT)


def choose_appointment(s, text):
    # Work out which appointment the caller means.
    upcoming = data.upcoming_appointments(s["patient_id"])
    if not upcoming:
        reset_flow(s)
        return ask(s, "more", "You don't have any upcoming appointments. " + MORE_PROMPT, MORE_PROMPT)

    # Choose from the ones we last read out, in that order. Otherwise from all of them.
    rows = data.appointment_rows(s["patient_id"], s["listed"]) if s["listed"] else upcoming[:MAX_APPOINTMENTS_READ]
    matches, had_hint = nlu.choose_row(rows, text, data.departments())

    if had_hint and len(matches) == 1:
        return start_action(s, matches[0])
    if not had_hint and len(rows) == 1:
        return start_action(s, rows[0])

    shown = matches if (had_hint and matches) else rows
    s["listed"] = [r[0] for r in shown]
    lead = "I couldn't find an appointment matching that. " if (had_hint and not matches) else ""
    return ask(s, "pick_appointment",
               f"{lead}You have {len(shown)} appointments. {read_out(shown, describe_appointment)} "
               f"Which one would you like to {s['action']}?",
               f"Which appointment would you like to {s['action']}? You can say first, second, or name the department.")


def handle_pick_appointment(session_id, s, text):
    request = nlu.parse_request(text)
    if request in ("cancel", "reschedule"):
        s["action"] = request                       # "actually, cancel the second one"
    rows = data.appointment_rows(s["patient_id"], s["listed"])
    matches, had_hint = nlu.choose_row(rows, text, data.departments())
    if not had_hint and nlu.yes_no(text) == "no":          # "no", "never mind": back out
        reset_flow(s)
        return ask(s, "more", "No problem. " + MORE_PROMPT, MORE_PROMPT)
    if not had_hint or not matches:
        return None
    if len(matches) == 1:
        return start_action(s, matches[0])
    s["listed"] = [r[0] for r in matches]
    return ask(s, "pick_appointment", f"Which of these? {read_out(matches, describe_appointment)}",
               "Which one? You can say first or second.")


def start_action(s, appt):
    s["target_appt"] = appt[0]
    if s["action"] == "cancel":
        return ask(s, "confirm", f"You'd like to cancel your {describe_appointment(appt)}. Is that right?",
                   "Please say yes or no.")

    slots = data.open_slots(appt[1])
    if not slots:
        reset_flow(s)
        return ask(s, "more", f"I'm sorry, there are no open {appt[1].lower()} times right now. " + MORE_PROMPT,
                   MORE_PROMPT)
    s["offered_slots"] = [r[0] for r in slots]
    return ask(s, "pick_slot",
               f"For your {describe_appointment(appt)}, I can offer these times. "
               f"{read_out(slots, describe_slot)} Which would you like?",
               "Which time would you like? You can say first, second or third.")


def handle_pick_slot(session_id, s, text):
    rows = data.slot_rows(s["offered_slots"])
    matches, had_hint = nlu.choose_row(rows, text, data.departments())
    if not had_hint and nlu.yes_no(text) == "no":          # "no", "never mind": back out
        reset_flow(s)
        return ask(s, "more", "No problem. I haven't changed anything. " + MORE_PROMPT, MORE_PROMPT)
    if not had_hint or not matches:
        return None
    if len(matches) > 1:
        s["offered_slots"] = [r[0] for r in matches]
        return ask(s, "pick_slot", f"Which of these? {read_out(matches, describe_slot)}",
                   "Which time? You can say first or second.")
    chosen = matches[0]
    ignoring = s["target_appt"] if s["action"] == "reschedule" else None
    if data.patient_busy_at(s["patient_id"], chosen[3], ignoring):
        return ask(s, "pick_slot",
                   f"You already have an appointment at that time. Please choose another. {read_out(rows, describe_slot)}",
                   "Which other time would you like? You can say first, second or third.")
    s["chosen_slot"] = chosen[0]
    if s["action"] == "book":
        return ask(s, "confirm",
                   f"To confirm, I'll book a {chosen[1].lower()} appointment with {describe_slot(chosen)}. Is that right?",
                   "Please say yes or no.")
    appt = data.get_appointment(s["patient_id"], s["target_appt"])
    return ask(s, "confirm",
               f"To confirm, I'll move your {describe_appointment(appt)} to {describe_slot(chosen)}. Is that right?",
               "Please say yes or no.")


def handle_confirm(session_id, s, text):
    answer = nlu.yes_no(text)
    if answer == "yes":
        return carry_out(session_id, s)
    if answer == "no":
        reset_flow(s)
        return ask(s, "more", "Okay, I haven't changed anything. " + MORE_PROMPT, MORE_PROMPT)
    return None


def carry_out_booking(session_id, s):
    patient_id, slot_id, department = s["patient_id"], s["chosen_slot"], s["booking_department"]
    appt_id = data.book_appointment(patient_id, slot_id)
    data.audit(session_id, "book" if appt_id else "book_failed", f"{patient_id}: slot {slot_id}")
    if appt_id:
        booked = data.get_appointment(patient_id, appt_id)
        reset_flow(s)
        return ask(s, "more", f"Done. Your {describe_appointment(booked)} is booked. " + MORE_PROMPT, MORE_PROMPT)
    s["chosen_slot"] = None                                    # someone else took it; offer fresh times
    return "I'm sorry, that time is no longer available. " + offer_booking_slots(s, department)


def carry_out(session_id, s):
    if s["action"] == "book":
        return carry_out_booking(session_id, s)
    patient_id, appt_id = s["patient_id"], s["target_appt"]

    if s["action"] == "cancel":
        ok = data.cancel_appointment(patient_id, appt_id)
        data.audit(session_id, "cancel" if ok else "cancel_failed", f"{patient_id}: appt {appt_id}")
        reset_flow(s)
        if ok:
            return ask(s, "more", "Your appointment has been cancelled. " + MORE_PROMPT, MORE_PROMPT)
        return end_call(s, "transfer", "I'm sorry, I couldn't cancel that appointment. "
                                       "I'll transfer you to a team member.")

    ok = data.reschedule_appointment(patient_id, appt_id, s["chosen_slot"])
    data.audit(session_id, "reschedule" if ok else "reschedule_failed",
               f"{patient_id}: appt {appt_id}, slot {s['chosen_slot']}")
    if ok:
        moved = data.get_appointment(patient_id, appt_id)
        reset_flow(s)
        return ask(s, "more", f"Done. Your {describe_appointment(moved)} is booked. " + MORE_PROMPT, MORE_PROMPT)

    appt = data.get_appointment(patient_id, appt_id)       # someone else took that time.. offer fresh ones
    s["chosen_slot"] = None
    if appt is None:
        return end_call(s, "transfer", "I'm sorry, I couldn't change that appointment. "
                                       "I'll transfer you to a team member.")
    return "I'm sorry, that time was just taken. " + start_action(s, appt)


def handle_more(session_id, s, text):
    reply = route(session_id, s, nlu.parse_request(text), text)
    if reply:
        return reply
    if nlu.says_done(text):
        return end_call(s, "goodbye", "Thank you for calling. Goodbye!")
    if nlu.yes_no(text) == "yes":
        return ask(s, "menu", "What would you like to do? " + MENU_PROMPT, MENU_PROMPT)
    return None


HANDLERS = {
    "menu": handle_menu,
    "appt_menu": handle_appt_menu,
    "pick_department": handle_pick_department,
    "ask_dob": handle_ask_dob,
    "ask_name": handle_ask_name,
    "pick_appointment": handle_pick_appointment,
    "pick_slot": handle_pick_slot,
    "confirm": handle_confirm,
    "more": handle_more,
}
