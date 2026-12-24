"""What the app works out about one household: review state, next step, adherence, weekly report."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from . import kidney as kidney_fn
from .applink import checks
from .applink.service import weekly_numbers
from .demo import DEMO_LABEL
from .deps import _patient_or_404
from .models import MedicineItem, Patient, RuleItem, StoredFlag
from .next_step import StepContext
from .refills import counts, refills_due
from .rules import run_rules
from .stats import proportion
from .store import Store
from .tables import load_rule_tables


def kidney_context(store: Store, patient: Patient) -> kidney_fn.KidneyContext:
    return kidney_fn.context_from(store.latest_kidney_test(patient.id), patient.age, patient.sex)


def _sync_rules(store: Store, patient: Patient, confirmed: list[MedicineItem] | None = None) -> list[StoredFlag]:
    """Runs the rules on the confirmed items with the household's kidney context and stores the result."""
    if confirmed is None:
        confirmed = store.list_items(patient.id, confirmed_only=True)
    rule_items = [RuleItem(**it.model_dump(include=set(RuleItem.model_fields))) for it in confirmed]
    flags = run_rules(rule_items, patient.age, load_rule_tables(), date.today(), kidney_context(store, patient),
                      conditions=patient.conditions)
    return store.sync_flags(patient.id, flags)


def _review_state(store: Store, pid: int) -> str:
    patient = store.get_patient(pid)
    if patient is None or patient.last_checked_at is None:
        return "not_checked"
    return "in_review" if store.list_flags(pid, statuses=("pending_review",)) else "reviewed"


def build_weekly_report(store: Store, pid: int) -> dict:
    p = _patient_or_404(store, pid)
    items = store.list_items(pid, confirmed_only=True)
    all_flags = store.list_flags(pid, active_only=False)
    refills = [{"brand": it.brand, "generic": it.generic, "pills_left": it.pills_left, "days_left": days}
               for it, days in refills_due(items, within=7)]
    taken, due, bp_week = weekly_numbers(store, pid, checks.dhaka_now())
    return {
        "patient": {"id": p.id, "name": p.name, "name_bn": p.name_bn, "age": p.age},
        # the chart shows the latest readings, however old they are; `this_week` counts the last seven days
        "bp": {"readings": store.list_bp(pid), "this_week": bp_week, "target": {"systolic": 140, "diastolic": 90}},
        # the numbers of the weekly SMS; None until a pharmacist-approved dose has come due
        "doses": {"scheduled": due, "taken": taken} if due else None,
        "flags": {
            "confirmed_open": sum(f.status == "confirmed" and f.active for f in all_flags),
            "resolved": sum(f.status == "confirmed" and not f.active for f in all_flags),
            "reviewed": sum(f.status in ("confirmed", "dismissed") for f in all_flags),
        },
        "refills_due": refills,
        "demo_label": DEMO_LABEL if p.is_demo else None,
    }


def _parse_ts(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(str(value))


def step_context(store: Store, pid: int) -> StepContext:
    p = _patient_or_404(store, pid)
    items = store.list_items(pid)
    unconfirmed = [i for i in items if not i.confirmed]
    confirmed = [i for i in items if i.confirmed]
    last_emergency = _parse_ts(store.last_sathi_event(pid, "emergency"))
    unread = sum(1 for q in store.list_questions(pid) if q["reply"] and not q["reply_seen_at"])
    state = _review_state(store, pid)
    seen = _parse_ts(p.results_seen_at)
    confirmed_flags = store.list_flags(pid, statuses=("confirmed",))
    unseen = [f for f in confirmed_flags if f.reviewed_at and (seen is None or _parse_ts(f.reviewed_at) > seen)]
    # when the review finished: the last decision, or the check itself when nothing was found
    decided = [_parse_ts(f.reviewed_at) for f in store.list_flags(pid, statuses=("confirmed", "dismissed"))
               if f.reviewed_at]
    done_at = max(decided) if decided else _parse_ts(p.last_checked_at)
    finished_unseen = state == "reviewed" and done_at is not None and (seen is None or done_at > seen)
    last_check = _parse_ts(p.last_checked_at)
    newest_confirmed = _parse_ts(store.newest_item_at(pid, confirmed_only=True))
    return StepContext(
        emergency_recent=bool(last_emergency and last_emergency > datetime.now(timezone.utc) - timedelta(hours=24)),
        unread_replies=unread,
        unseen_results=len(unseen),
        results_ready=bool(unseen) or finished_unseen,
        unconfirmed=len(unconfirmed),
        unconfirmed_need_check=sum(1 for i in unconfirmed if i.needs_review),
        any_items=bool(items),
        ready_to_send=bool(confirmed) and (last_check is None
                                           or (newest_confirmed is not None and newest_confirmed > last_check)),
        in_review=state == "in_review",
        reviewed=state == "reviewed",
        passport_seen=p.passport_seen_at is not None,
        refills=[(it.brand, days) for it, days in refills_due(confirmed)],
        doses_unticked_today=_unticked_today(store, pid, confirmed),
    )


def is_expired(item: MedicineItem, today: date | None = None) -> bool:
    """Expiry is printed as a month (YYYY-MM): usable to the end of that month."""
    if not item.expiry:
        return False
    try:
        y, m = (int(x) for x in item.expiry.split("-")[:2])
    except ValueError:
        return False
    t = today or date.today()
    return (y, m) < (t.year, t.month)


ADHERENCE_DAYS = 14     # the reviewer's adherence window


def _tickable(it: MedicineItem) -> bool:
    """Only medicines on the pharmacist-approved schedule can be ticked."""
    return counts(it) and bool(it.schedule) and it.schedule_approved_at is not None


def _unticked_today(store: Store, pid: int, confirmed: list[MedicineItem]) -> int:
    approved = [it for it in confirmed if _tickable(it)]
    if not approved:
        return 0
    day = date.today().isoformat()
    ticked = {(d["item_id"], d["slot"]) for d in store.list_doses(pid, since=day) if d["day"] == day}
    return sum(1 for it in approved for slot in it.schedule if (it.id, slot) not in ticked)


def adherence_summary(store: Store, pid: int, days: int = ADHERENCE_DAYS) -> dict:
    """Per medicine over the last `days`: taken / (taken + missed) with a 95% Wilson interval,
    and how many of the expected doses were recorded at all, so missing data is visible."""
    start = date.today() - timedelta(days=days - 1)
    events = store.list_doses(pid, since=start.isoformat())
    meds, all_taken, all_missed, all_expected = [], 0, 0, 0
    for it in store.list_items(pid, confirmed_only=True):
        if not _tickable(it):
            continue
        approved_on = _parse_ts(it.schedule_approved_at).date()  # type: ignore[union-attr]
        first = max(start, approved_on)
        expected = max((date.today() - first).days + 1, 0) * len(it.schedule)
        mine = [e for e in events if e["item_id"] == it.id]
        taken = sum(e["status"] == "taken" for e in mine)
        missed = sum(e["status"] == "missed" for e in mine)
        recorded = taken + missed
        meds.append({
            "item_id": it.id, "brand": it.brand, "generic": it.generic,
            "taken": taken, "missed": missed, "recorded": recorded, "expected": expected,
            "adherence": proportion(it.brand, taken, recorded) if recorded else None,
        })
        all_taken, all_missed, all_expected = all_taken + taken, all_missed + missed, all_expected + expected
    recorded = all_taken + all_missed
    return {
        "days": days,
        "medicines": meds,
        "household": {"taken": all_taken, "missed": all_missed, "recorded": recorded, "expected": all_expected,
                      "adherence": proportion("household", all_taken, recorded) if recorded else None},
    }
