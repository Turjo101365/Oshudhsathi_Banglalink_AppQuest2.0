"""USSD menu, SMS commands, notifications and the reminder schedule. Fixed templates only; no model.

The same functions serve live Applink webhooks and the /phone simulator. Which one actually sends is
decided per household: the invented demo household is always simulated.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Callable
from datetime import datetime, timedelta

from ..refills import counts, refills_due
from ..rules import _expiry_end
from ..store import Store
from ..voice_calls.service import DHAKA, approved_slots
from . import checks, client, config, phonebook, texts

log = logging.getLogger("oushodh.applink")

OnEmergency = Callable[[int], None]
_BP = re.compile(r"(\d{2,3})\s*[/\s,-]\s*(\d{2,3})")


def simulated(store: Store, pid: int | None) -> bool:
    if pid is None:
        return not config.live()
    p = store.get_patient(pid)
    return bool(p and p.is_demo) or not config.live()


def _household(store: Store, phone: str) -> tuple[int | None, str | None]:
    links = phonebook.households_for(store, phone)
    return (links[0]["patient_id"], links[0]["role"]) if links else (None, None)


def send(store: Store, pid: int, phone: str, text: str, kind: str) -> dict:
    return client.send_sms(store, phone, text, kind, pid=pid, sim=simulated(store, pid))


def _to_caregivers(store: Store, pid: int, text: str, kind: str, fallback_elder: bool = False) -> int:
    targets = phonebook.phones(store, pid, role="caregiver")
    if not targets and fallback_elder:
        targets = phonebook.phones(store, pid, role="elder")
    for p in targets:
        if phone := phonebook.decrypt(p["phone_enc"]):
            send(store, pid, phone, text, kind)
    return len(targets)


def _to_all(store: Store, pid: int, text: str, kind: str) -> int:
    n = 0
    for p in phonebook.phones(store, pid):
        if phone := phonebook.decrypt(p["phone_enc"]):
            send(store, pid, phone, text, kind)
            n += 1
    return n


# ---- notifications the service starts -------------------------------------------------------------

def check_missed(store: Store, pid: int, at: datetime | None = None) -> bool:
    """Two missed or unanswered doses in a row: one SMS to each caregiver (Family Plan), once per streak."""
    if not client.plan_active(store, pid):
        return False
    n, last = checks.missed_streak(store, pid, at)
    if n < config.MISSED_IN_A_ROW or last is None:
        return False
    if not store.notification_once(pid, "sms_missed", f"{last[0]}:{last[1]}"):
        return False
    return _to_caregivers(store, pid, texts.missed_alert(n), "missed_alert") > 0


def finding_confirmed(store: Store, pid: int) -> int:
    """A pharmacist confirmed a finding: one privacy-safe SMS per household per day (free, not plan-gated)."""
    if not phonebook.phones(store, pid):
        return 0
    if not store.notification_once(pid, "sms_finding", checks.dhaka_now().date().isoformat()):
        return 0
    return _to_all(store, pid, texts.new_finding(), "finding_confirmed")


def emergency(store: Store, pid: int, on_emergency: OnEmergency | None) -> None:
    _to_caregivers(store, pid, texts.emergency_alert(), "emergency_alert")
    if on_emergency:
        on_emergency(pid)


# ---- USSD -----------------------------------------------------------------------------------------

def _session(store: Store, session_id: str) -> dict | None:
    rows = store._all("SELECT * FROM applink_ussd_sessions WHERE session_id = ?", (session_id,))
    if not rows:
        return None
    return {**rows[0], "data": json.loads(rows[0]["data"] or "{}")}


def _save(store: Store, session_id: str, phone: str, pid: int | None, state: str, data: dict | None = None) -> None:
    store._exec("INSERT INTO applink_ussd_sessions (session_id, phone_hash, patient_id, state, data, updated_at) "
                "VALUES (?,?,?,?,?,?) ON CONFLICT (session_id) DO UPDATE SET state = excluded.state, data = excluded.data, "
                "updated_at = excluded.updated_at",
                (session_id, phonebook.phone_hash(phone), pid, state, json.dumps(data or {}),
                 checks.dhaka_now().isoformat(timespec="seconds")))


def _end(store: Store, session_id: str) -> None:
    store._exec("DELETE FROM applink_ussd_sessions WHERE session_id = ?", (session_id,))


def ussd(store: Store, phone: str, session_id: str, operation: str, message: str,
         on_emergency: OnEmergency | None = None) -> dict:
    """One USSD step -> {"text", "final", "patient_id"}. mo-init opens the main menu."""
    pid, _role = _household(store, phone)
    if pid is None:
        return {"text": texts.unknown_number(), "final": True, "patient_id": None}
    s = _session(store, session_id)
    msg = (message or "").strip()
    if operation == "mo-init" or s is None:
        _save(store, session_id, phone, pid, "main")
        return {"text": texts.menu_main(), "final": False, "patient_id": pid}

    def reply(text: str, final: bool, state: str = "main", data: dict | None = None) -> dict:
        if final:
            _end(store, session_id)
        else:
            _save(store, session_id, phone, pid, state, data)
        return {"text": text, "final": final, "patient_id": pid}

    state, data = s["state"], s["data"]
    if state == "main":
        if msg == "1":
            slots, waiting = checks.today_names(store, pid)
            pages = [s for s in checks.SLOTS if slots.get(s)]
            if not pages:
                return reply(texts.today_none(waiting), False, "back")
            return reply(texts.today_page(pages[0], slots[pages[0]], 1, len(pages)), False, "today", {"i": 0})
        if msg == "2":
            slots = checks.due_slots(store, pid)
            if not slots:
                return reply(texts.checkin_nothing(), True)
            return reply(texts.checkin_ask(slots[0]), False, "checkin", {"slots": slots, "i": 0, "taken": 0, "missed": 0})
        if msg == "3":
            return reply(texts.brand_ask(), False, "buy")
        if msg == "4":
            confirmed = len(store.list_flags(pid, statuses=("confirmed",)))
            pending = len(store.list_flags(pid, statuses=("pending_review",)))
            return reply(texts.findings(confirmed, pending), True)
        if msg == "5":
            return reply(texts.bp_ask(), False, "bp")
        if msg == "6":
            return reply(texts.plan_status(_phone_subscribed(store, phone), config.FAMILY_PLAN_TEXT["en"]), False, "plan")
        if msg == "9":
            emergency(store, pid, on_emergency)
            return reply(texts.emergency(), True)
        return reply(texts.bad_choice(), False)
    if state == "today" and msg == "1":
        slots, _ = checks.today_names(store, pid)
        pages = [s for s in checks.SLOTS if slots.get(s)]
        i = data.get("i", 0) + 1
        if i < len(pages):
            return reply(texts.today_page(pages[i], slots[pages[i]], i + 1, len(pages)), False, "today", {"i": i})
    if state in ("back", "today"):
        return reply(texts.menu_main(), False)
    if state == "checkin":
        slot = data["slots"][data["i"]]
        if msg == "9":
            emergency(store, pid, on_emergency)
            return reply(texts.emergency(), True)
        if msg not in ("1", "2"):
            return reply(texts.checkin_ask(slot), False, "checkin", data)
        status = "taken" if msg == "1" else "missed"
        checks.record_slot(store, pid, checks.dhaka_now().date().isoformat(), slot, status, "ussd")
        data["taken" if status == "taken" else "missed"] += 1
        data["i"] += 1
        if data["i"] < len(data["slots"]):
            return reply(texts.checkin_ask(data["slots"][data["i"]]), False, "checkin", data)
        check_missed(store, pid)
        return reply(texts.checkin_done(data["taken"], data["missed"]), True)
    if state == "buy":
        if not msg:
            return reply(texts.brand_ask(), False, "buy")
        return reply(checks.before_buying(store, pid, msg)["text"], True)
    if state == "bp":
        return reply(_log_bp(store, pid, msg), True)
    if state == "plan":
        if msg == "1":
            client.subscribe(store, phone, pid, True, sim=simulated(store, pid))
            return reply(texts.plan_on(), True)
        if msg == "2":
            client.subscribe(store, phone, pid, False, sim=simulated(store, pid))
            return reply(texts.plan_off(), True)
        return reply(texts.menu_main(), False)
    return reply(texts.menu_main(), False)


def _phone_subscribed(store: Store, phone: str) -> bool:
    rows = store._all("SELECT status FROM applink_subscriptions WHERE phone_hash = ?", (phonebook.phone_hash(phone),))
    return bool(rows and rows[0]["status"] == "REGISTERED")


def _log_bp(store: Store, pid: int, text: str) -> str:
    m = _BP.search(text or "")
    if not m:
        return texts.bp_bad()
    sys_, dia = int(m.group(1)), int(m.group(2))
    if not (60 <= sys_ <= 260 and 30 <= dia <= 160 and sys_ > dia):
        return texts.bp_bad()
    store.add_bp(pid, checks.dhaka_now().date().isoformat(), sys_, dia, source="sms")
    store.log_activity(pid, "bp_logged", 1)
    return texts.bp_saved(sys_, dia)


# ---- SMS --------------------------------------------------------------------------------------------

def sms(store: Store, phone: str, message: str, on_emergency: OnEmergency | None = None) -> dict:
    """An SMS from a subscriber. Returns {"reply", "patient_id", "action"} and sends the reply."""
    pid, _role = _household(store, phone)
    text = " ".join((message or "").split())
    kw = config.sms_keyword().upper()
    if text.upper().startswith(kw + " "):
        text = text[len(kw) + 1:]
    up = text.upper()
    if pid is None:
        client.send_sms(store, phone, texts.not_linked_sms(), "reply", sim=not config.live())
        return {"reply": texts.not_linked_sms(), "patient_id": None, "action": "not_linked"}
    action, reply = "help", texts.help_text()
    if up in ("1", "2", "YES", "NO", "HA", "NA"):
        slot = checks.current_slot(store, pid)
        status = "taken" if up in ("1", "YES", "HA") else "missed"
        if slot:
            checks.record_slot(store, pid, slot[0], slot[1], status, "sms")
            action, reply = f"dose_{status}", texts.reply_recorded(status)
            check_missed(store, pid)
        else:
            action, reply = "no_slot", texts.checkin_nothing()
    elif up in ("9", "JORURI", "EMERGENCY"):
        emergency(store, pid, on_emergency)
        action, reply = "emergency", texts.emergency()
    elif up.startswith("BP"):
        action, reply = "bp", _log_bp(store, pid, text[2:])
    elif up in ("STOP", "BONDHO", "UNREG", "UNSUB", "UNSUBSCRIBE"):
        client.subscribe(store, phone, pid, False, sim=simulated(store, pid))
        action, reply = "unsubscribe", texts.plan_off()
    elif up in ("START", "REG", "CHALU"):
        client.subscribe(store, phone, pid, True, sim=simulated(store, pid))
        action, reply = "subscribe", texts.plan_on()
    elif up in ("HELP", "?", "MENU"):
        pass
    elif re.search(r"[A-Za-zঀ-৿]", text):
        q = re.sub(r"^(CHECK|KINBO|BUY)\s+", "", text, flags=re.I)
        res = checks.before_buying(store, pid, q)
        action, reply = f"buy_{res['result']}", res["text"]
    send(store, pid, phone, reply, "reply")
    return {"reply": reply, "patient_id": pid, "action": action}


# ---- the schedule ---------------------------------------------------------------------------------

def send_reminder(store: Store, pid: int, slot: str, day: str) -> int:
    """One reminder per (household, day, slot). To the older person's numbers; else to caregivers."""
    n = store._exec("INSERT INTO applink_reminders (patient_id, day, slot, sent_at) VALUES (?,?,?,?) "
                    "ON CONFLICT (patient_id, day, slot) DO NOTHING",
                    (pid, day, slot, checks.dhaka_now().isoformat(timespec="seconds")))
    if not n:
        return 0
    targets = [p for p in phonebook.phones(store, pid, role="elder") if p["sms_reminders"]]
    if not targets:
        targets = [p for p in phonebook.phones(store, pid, role="caregiver") if p["sms_reminders"]]
    names = checks.today_names(store, pid)[0].get(slot, [])
    for p in targets:
        if phone := phonebook.decrypt(p["phone_enc"]):
            send(store, pid, phone, texts.reminder(slot, names if p["sms_detail"] else None), "reminder")
    return len(targets)


def mark_no_reply(store: Store, pid: int, older_than: datetime) -> int:
    rows = store._all("SELECT id, sent_at FROM applink_reminders WHERE patient_id = ? AND answer IS NULL", (pid,))
    stale = [r["id"] for r in rows if datetime.fromisoformat(r["sent_at"]) <= older_than]
    for rid in stale:
        store._exec("UPDATE applink_reminders SET answer = 'no_reply', answered_at = ? WHERE id = ?",
                    (checks.dhaka_now().isoformat(timespec="seconds"), rid))
    return len(stale)


def weekly_numbers(store: Store, pid: int, at: datetime) -> tuple[int, int, int]:
    """(doses taken, doses due, BP readings) of the last seven days, for the medicines taken now. A dose is due
    once its time has come after the pharmacist approved it, so a new plan is not reported as a missed week."""
    days = [at.date() - timedelta(days=n) for n in range(7)]
    since = days[-1].isoformat()
    due: set[tuple[int, str, str]] = set()
    current: set[int] = set()
    for it in store.list_items(pid, confirmed_only=True):
        approved = checks.approved_time(it)
        if not counts(it) or approved is None:
            continue
        current.add(it.id)
        due |= {(it.id, day.isoformat(), slot) for day in days for slot in it.schedule
                if approved <= datetime.combine(day, checks.slot_time(slot), DHAKA) <= at}
    answered = {(d["item_id"], d["day"], d["slot"]): d["status"] for d in store.list_doses(pid, since=since)
                if d["item_id"] in current}
    taken = sum(1 for status in answered.values() if status == "taken")
    bp = len(store.list_bp(pid, limit=50, since=since))
    return taken, len(due | set(answered)), bp


def run_due(store: Store, at: datetime | None = None) -> dict:
    """Called every few minutes (background thread or POST /applink/run-due). Idempotent."""
    at = (at or checks.dhaka_now()).astimezone(DHAKA)
    day = at.date().isoformat()
    week = f"{at.isocalendar().year}-W{at.isocalendar().week:02d}"
    out = {"reminders": 0, "no_reply": 0, "missed_alerts": 0, "refill": 0, "expiry": 0, "weekly": 0}
    pids = [r["patient_id"] for r in store._all("SELECT DISTINCT patient_id FROM applink_phones WHERE status = 'active'")]
    for pid in pids:
        if store.get_patient(pid) is None or not client.plan_active(store, pid):
            continue
        for slot in approved_slots(store, pid):
            start = datetime.combine(at.date(), checks.slot_time(slot), DHAKA)
            if start <= at < start + timedelta(hours=1):
                out["reminders"] += bool(send_reminder(store, pid, slot, day))
        out["no_reply"] += mark_no_reply(store, pid, at - timedelta(minutes=config.NO_REPLY_AFTER_MINUTES))
        out["missed_alerts"] += check_missed(store, pid, at)
        items = [it for it in store.list_items(pid, confirmed_only=True) if counts(it)]
        if at.hour >= 10:
            due = refills_due(items)
            if due and store.notification_once(pid, "sms_refill", day):
                out["refill"] += _to_caregivers(store, pid, texts.refill(due[0][1]), "refill", fallback_elder=True)
            soon = [it for it in items if it.expiry and (end := _expiry_end(it.expiry))
                    and at.date() <= end <= at.date() + timedelta(days=30)]
            if soon and store.notification_once(pid, "sms_expiry", week):
                out["expiry"] += _to_caregivers(store, pid, texts.expiry(len(soon)), "expiry", fallback_elder=True)
        if at.weekday() == 4 and at.hour >= 18 and store.notification_once(pid, "sms_weekly", week):
            out["weekly"] += _to_caregivers(store, pid, texts.weekly(*weekly_numbers(store, pid, at)), "weekly",
                                            fallback_elder=True)
    return out


_started = False


def start_scheduler(get_store: Callable[[], Store], every_seconds: int = 300) -> None:
    """In-process ticker (APPLINK_SCHEDULER=1). A free host that sleeps also needs an outside ping of
    POST /applink/run-due; both are safe to run because every send is recorded once."""
    global _started
    if _started:
        return
    _started = True
    stop = threading.Event()

    def loop() -> None:
        while not stop.wait(every_seconds):
            try:
                run_due(get_store())
            except Exception:  # noqa: BLE001 - one bad tick must never stop the schedule
                log.exception("applink run_due failed")

    threading.Thread(target=loop, name="applink-scheduler", daemon=True).start()


# ---- the demo household ---------------------------------------------------------------------------

# Invented numbers for the simulator only (the demo household is never sent to live Applink).
DEMO_ELDER = "+8801900000068"
DEMO_CAREGIVER = "+8801900000099"


def seed_demo_links(store: Store, pid: int) -> None:
    store._exec("DELETE FROM applink_outbox WHERE patient_id = ?", (pid,))
    store._exec("DELETE FROM applink_payments WHERE patient_id = ?", (pid,))
    store._exec("DELETE FROM notifications WHERE patient_id = ? AND kind LIKE 'sms_%'", (pid,))
    phonebook.link(store, pid, DEMO_ELDER, "elder", "Rahima Begum (demo)", "demo seed")
    phonebook.link(store, pid, DEMO_CAREGIVER, "caregiver", "Nusrat, daughter (demo)", "demo seed: elder consent recorded")
    client.subscribe(store, DEMO_CAREGIVER, pid, True, sim=True)
    store._exec("DELETE FROM applink_outbox WHERE patient_id = ?", (pid,))
