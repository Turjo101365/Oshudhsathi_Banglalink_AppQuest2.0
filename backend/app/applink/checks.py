"""Deterministic checks used by USSD and SMS. No model anywhere.

before_buying(): runs the SAME rules engine (rules.run_rules) on the household's confirmed list plus the
brand typed at the shop, and reports only what involves the new brand. It does not create findings or
store anything; it tells the person to show the pharmacist. Duplicates and same-class pairs are stated as
facts (both are paracetamol); any other rule just says the pharmacist should look.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from ..brands import match_brand
from ..kidney import context_from
from ..models import MedicineItem, RuleItem
from ..refills import counts
from ..rules import run_rules
from ..store import Store
from ..tables import load_rule_tables
from ..voice_calls.service import DHAKA, approved_slots
from . import config, texts

SLOTS = ("morning", "noon", "night")


def _rule_items(store: Store, pid: int) -> list:
    return [it for it in store.list_items(pid, confirmed_only=True) if counts(it)]


def before_buying(store: Store, pid: int, query: str) -> dict:
    q = " ".join(query.split())[:60]
    m = match_brand(q)
    if m.row is None or not m.generic:
        return {"result": "not_found", "query": q, "text": texts.buy_not_found(q)}
    generic = m.generic.lower()
    patient = store.get_patient(pid)
    items = _rule_items(store, pid)
    rule_items = [RuleItem(**it.model_dump(include=set(RuleItem.model_fields))) for it in items]
    new_id = -1
    rule_items.append(RuleItem(id=new_id, brand=m.row.brand, generic=m.generic, drug_class=m.drug_class,
                               prescriber="Drug shop (before buying)", prescriber_kind="drug_shop"))
    kidney = context_from(store.latest_kidney_test(pid), patient.age, patient.sex) if patient else None
    flags = [f for f in run_rules(rule_items, patient.age if patient else None, load_rule_tables(), date.today(), kidney,
                                  conditions=patient.conditions if patient else [])
             if new_id in f.item_ids]
    by_id = {it.id: it for it in items}
    out = {"query": q, "brand": m.row.brand, "generic": generic, "drug_class": m.drug_class,
           "match": m.match_method, "rules": sorted({f.code for f in flags})}
    for code in ("DUPLICATE_GENERIC", "THERAPEUTIC_DUPLICATION"):
        hit = next((f for f in flags if f.code == code), None)
        if hit:
            have = [by_id[i].brand for i in hit.item_ids if i in by_id]
            shared = str(hit.meta.get("generic") or generic)
            text = (texts.buy_duplicate(shared, have) if code == "DUPLICATE_GENERIC"
                    else texts.buy_same_class(generic, (m.drug_class or "").lower(), have))
            return {**out, "result": code.lower(), "have": have, "text": text}
    if any(f.code == "ANTIBIOTIC_NO_PRESCRIPTION" for f in flags):
        return {**out, "result": "antibiotic", "text": texts.buy_antibiotic(generic)}
    if flags:
        return {**out, "result": "pharmacist_check", "text": texts.buy_other_rule(generic)}
    return {**out, "result": "clear", "text": texts.buy_clear(generic)}


# ---- doses ------------------------------------------------------------------------------------------

def dhaka_now() -> datetime:
    return datetime.now(DHAKA)


def slot_time(slot: str):
    from datetime import time
    return time.fromisoformat(config.REMINDER_TIMES[slot])


def record_slot(store: Store, pid: int, day: str, slot: str, status: str, source: str) -> int:
    """Writes the answer for every pharmacist-approved medicine in that slot; returns how many."""
    n = 0
    for it in store.list_items(pid, confirmed_only=True):
        if counts(it) and it.schedule_approved_at and slot in it.schedule:
            store.record_dose(pid, it.id, day, slot, status, source=source)
            n += 1
    store._exec("UPDATE applink_reminders SET answer = ?, answered_at = ? WHERE patient_id = ? AND day = ? AND slot = ? "
                "AND answer IS NULL", (status, dhaka_now().isoformat(timespec="seconds"), pid, day, slot))
    return n


def approved_time(item: MedicineItem) -> datetime | None:
    """When the pharmacist approved this medicine's times, in Bangladesh time (stored in UTC)."""
    ts = item.schedule_approved_at
    if ts is None:
        return None
    return (ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)).astimezone(DHAKA)


def _last_night(store: Store, pid: int, at: datetime) -> tuple[str, str] | None:
    """Yesterday's last approved time, if the plan already existed then and nothing is written for it yet."""
    yesterday = at.date() - timedelta(days=1)
    planned = [(slot, it) for it in _rule_items(store, pid) for slot in it.schedule
               if (ok := approved_time(it)) and ok <= datetime.combine(yesterday, slot_time(slot), DHAKA)]
    if not planned:
        return None
    last = max((slot for slot, _ in planned), key=slot_time)
    day = yesterday.isoformat()
    if any(d["day"] == day and d["slot"] == last for d in store.list_doses(pid, since=day)):
        return None
    return day, last


def current_slot(store: Store, pid: int, at: datetime | None = None) -> tuple[str, str] | None:
    """The approved time the person most likely means by '1' or '2': the latest reminder still open
    today, else the latest approved slot whose time has passed today. Before the first time of the day it
    is last night's dose if that is still unanswered; a dose whose time has not come is never answered."""
    at = (at or dhaka_now()).astimezone(DHAKA)
    day = at.date().isoformat()
    open_rows = store._all("SELECT slot FROM applink_reminders WHERE patient_id = ? AND day = ? AND answer IS NULL "
                           "ORDER BY sent_at DESC", (pid, day))
    if open_rows:
        return day, open_rows[0]["slot"]
    past = [s for s in approved_slots(store, pid) if slot_time(s) <= at.time()]
    if past:
        return day, past[-1]
    return _last_night(store, pid, at)


def due_slots(store: Store, pid: int, at: datetime | None = None) -> list[str]:
    """Approved slots of today whose time has come, for the USSD check-in (earliest first)."""
    at = (at or dhaka_now()).astimezone(DHAKA)
    slots = approved_slots(store, pid)
    past = [s for s in slots if slot_time(s) <= at.time()]
    return past or slots[:1]


def recent_outcomes(store: Store, pid: int, at: datetime | None = None, days: int = 3) -> list[tuple[str, str, str]]:
    """(day, slot, taken|missed|no_reply) for each approved slot occurrence with an answer, oldest first."""
    at = (at or dhaka_now()).astimezone(DHAKA)
    since = (at.date() - timedelta(days=days - 1)).isoformat()
    doses = store.list_doses(pid, since=since)
    occ: dict[tuple[str, str], str] = {}
    for e in doses:
        key = (e["day"], e["slot"])
        if e["status"] == "missed" or key not in occ:
            occ[key] = e["status"]
    for r in store._all("SELECT day, slot, answer FROM applink_reminders WHERE patient_id = ? AND day >= ?", (pid, since)):
        if r["answer"] == "no_reply" and (r["day"], r["slot"]) not in occ:
            occ[(r["day"], r["slot"])] = "no_reply"
    order = {s: i for i, s in enumerate(SLOTS)}
    return [(d, s, v) for (d, s), v in sorted(occ.items(), key=lambda kv: (kv[0][0], order.get(kv[0][1], 9)))]


def missed_streak(store: Store, pid: int, at: datetime | None = None) -> tuple[int, tuple[str, str] | None]:
    """How many of the latest answered occurrences in a row were missed or unanswered, and the last one."""
    outs = recent_outcomes(store, pid, at)
    n = 0
    for _d, _s, v in reversed(outs):
        if v in ("missed", "no_reply"):
            n += 1
        else:
            break
    return n, ((outs[-1][0], outs[-1][1]) if outs else None)


def today_names(store: Store, pid: int) -> tuple[dict[str, list[str]], int]:
    """Today's approved plan as short labels (brand + strength), and how many wait for approval."""
    items = [it for it in store.list_items(pid, confirmed_only=True) if counts(it)]
    slots = {s: [f"{it.brand} {(it.strength or '').replace(' ', '')}".strip() + (f" x{it.per_dose}" if it.per_dose > 1 else "")
                 for it in items if it.schedule_approved_at and s in it.schedule] for s in SLOTS}
    waiting = sum(1 for it in items if it.schedule and not it.schedule_approved_at)
    return slots, waiting
