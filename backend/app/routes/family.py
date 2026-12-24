"""The family's pages: passport, blood pressure, report, today, doses, visit, emergency page, savings, Ramadan."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator, ValidationError

from .. import clinical
from ..demo import DEMO_LABEL
from ..deps import _patient_or_404, _with_items, current_reviewer, family_access, get_store, require_reviewer, who
from ..household import _parse_ts, _tickable, build_weekly_report, is_expired
from ..models import MedicineItem, ReviewerAccount
from ..ratelimit import limit_writes
from ..refills import counts
from ..savings import find_savings
from ..store import now, Store

router = APIRouter()


SLOTS = ("morning", "noon", "night")


@router.get("/patients/{pid}/passport", dependencies=[Depends(family_access)])
def passport(pid: int, store: Store = Depends(get_store)) -> dict:
    p = _patient_or_404(store, pid)
    items = [it for it in store.list_items(pid, confirmed_only=True) if counts(it)]

    def entry(it: MedicineItem) -> dict:
        return {"id": it.id, "generic": it.generic, "brand": it.brand, "strength": it.strength,
                "prescriber": it.prescriber, "needs_review": it.needs_review, "per_dose": it.per_dose,
                "purpose": it.purpose, "purpose_bn": it.purpose_bn, "schedule": it.schedule,
                "schedule_approved": it.schedule_approved_at is not None}

    groups = {slot: [entry(it) for it in items if slot in it.schedule] for slot in SLOTS}
    groups["as_needed"] = [entry(it) for it in items if not it.schedule]
    notes = [
        {"code": f.code, "severity": f.severity, "brands": [it["brand"] for it in f_items],
         "note": f.note, "explanation_bn": f.explanation_bn, "reviewer": f.reviewer,
         "reviewed_at": f.reviewed_at}
        for f, f_items in ((f, _with_items(store, [f])[0]["items"]) for f in store.list_flags(pid, statuses=("confirmed",)))
    ]
    prescribers: dict[str, list[str]] = {}
    for it in items:
        prescribers.setdefault(it.prescriber or "", []).append(it.brand)
    decided = [f for f in store.list_flags(pid, statuses=("confirmed", "dismissed"), active_only=False) if f.reviewed_at]
    last = max(decided, key=lambda f: _parse_ts(f.reviewed_at)) if decided else None
    return {
        "patient": {"id": p.id, "name": p.name, "name_bn": p.name_bn, "age": p.age,
                    "conditions": p.conditions, "district": p.district},
        "groups": groups,
        "confirmed_notes": notes,
        "medicine_count": len(items),
        "allergies": p.allergies,
        "allergies_confirmed_by": p.allergies_confirmed_by,
        "allergies_confirmed_at": p.allergies_confirmed_at,
        "prescribers": [{"name": k or None, "medicines": v} for k, v in prescribers.items()],
        "last_reviewed": {"by": last.reviewer, "role": last.routed_to, "at": last.reviewed_at} if last else None,
        "emergency_enabled": store.emergency_token(pid) is not None,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "demo_label": DEMO_LABEL if p.is_demo else None,
    }


class BPIn(BaseModel):
    systolic: int = Field(ge=60, le=260)
    diastolic: int = Field(ge=30, le=160)
    pulse: int | None = Field(default=None, ge=30, le=220)
    taken_on: date | None = None
    source: Literal["manual", "photo"] = "manual"  # photo = read from the monitor, then checked by the family

    @model_validator(mode="after")
    def _plausible(self) -> "BPIn":
        if self.systolic <= self.diastolic:
            raise ValueError("The top number (systolic) must be higher than the bottom number (diastolic)")
        # one day of slack: the server runs on UTC, families are up to 14 hours ahead of it
        if self.taken_on and self.taken_on > date.today() + timedelta(days=1):
            raise ValueError("The date cannot be in the future")
        return self


@router.post("/patients/{pid}/bp", status_code=201, dependencies=[Depends(family_access), Depends(limit_writes)])
def add_bp(pid: int, body: BPIn | None = Body(default=None), systolic: int | None = None,
           diastolic: int | None = None, taken_on: str | None = None,
           store: Store = Depends(get_store)) -> dict:
    """JSON body {systolic, diastolic, taken_on?}; query parameters still work for automations."""
    _patient_or_404(store, pid)
    if body is None:
        try:
            body = BPIn(systolic=systolic, diastolic=diastolic, taken_on=taken_on)  # type: ignore[arg-type]
        except ValidationError as e:
            raise HTTPException(422, e.errors(include_url=False, include_context=False)) from None
    store.add_bp(pid, (body.taken_on or date.today()).isoformat(), body.systolic, body.diastolic,
                 pulse=body.pulse, source=body.source)
    store.log_activity(pid, "bp_logged", 1)
    return {"ok": True, "readings": store.list_bp(pid)}


@router.get("/patients/{pid}/report", dependencies=[Depends(family_access)])
def weekly_report(pid: int, store: Store = Depends(get_store)) -> dict:
    return build_weekly_report(store, pid)


@router.post("/patients/{pid}/emergency", dependencies=[Depends(family_access), Depends(limit_writes)])
def enable_emergency(pid: int, store: Store = Depends(get_store)) -> dict:
    """Turns on (or renews) the emergency page behind the passport QR. A new link replaces the old."""
    import secrets

    _patient_or_404(store, pid)
    token = secrets.token_urlsafe(18)
    store.update_patient(pid, emergency_token=token)
    return {"token": token}


@router.get("/patients/{pid}/emergency", dependencies=[Depends(family_access)])
def emergency_status(pid: int, store: Store = Depends(get_store)) -> dict:
    return {"token": store.emergency_token(pid)}


@router.delete("/patients/{pid}/emergency", status_code=204, dependencies=[Depends(family_access)])
def revoke_emergency(pid: int, store: Store = Depends(get_store)) -> None:
    store.update_patient(pid, emergency_token=None)


@router.get("/emergency/{token}", dependencies=[Depends(limit_writes)])
def emergency_page(token: str, store: Store = Depends(get_store)) -> dict:
    """Read-only, no login: medicines, allergies and the emergency contact. First name only."""
    p = store.patient_by_emergency_token(token) if len(token) >= 16 else None
    if p is None:
        raise HTTPException(404, "This emergency link is not active")
    items = [it for it in store.list_items(p.id, confirmed_only=True) if counts(it)]
    first = (p.name_bn or p.name).split()[0] if (p.name_bn or p.name) else ""
    first_en = p.name.split()[0] if p.name else ""
    return {
        "first_name": first, "first_name_en": first_en, "age": p.age,
        "medicines": [{"generic": it.generic, "brand": it.brand, "strength": it.strength, "schedule": it.schedule,
                       "per_dose": it.per_dose, "purpose": it.purpose, "purpose_bn": it.purpose_bn} for it in items],
        "allergies": p.allergies, "allergies_confirmed": p.allergies_confirmed_at is not None,
        "emergency_contact": {"name": p.emergency_contact_name, "phone": p.emergency_contact_phone}
        if p.emergency_contact_phone else None,
        "is_demo": p.is_demo,
    }


@router.get("/patients/{pid}/fhir", dependencies=[Depends(family_access)])
def fhir(pid: int, store: Store = Depends(get_store)) -> dict:
    """FHIR R4 Bundle: Patient + one MedicationStatement per current medicine. Prepares
    integration with Bangladesh's Shared Health Record and health ID plans."""
    p = _patient_or_404(store, pid)
    items = [it for it in store.list_items(pid, confirmed_only=True) if counts(it)]
    return clinical.fhir_bundle(p, items)


@router.get("/patients/{pid}/today", dependencies=[Depends(family_access)])
def today(pid: int, store: Store = Depends(get_store)) -> dict:
    """Today's medicines from the APPROVED plan only. Items whose times the pharmacist has
    not checked yet are counted, not shown."""
    p = _patient_or_404(store, pid)
    items = [it for it in store.list_items(pid, confirmed_only=True) if counts(it)]
    approved = [it for it in items if it.schedule_approved_at and it.schedule]

    def entry(it: MedicineItem) -> dict:
        return {"id": it.id, "brand": it.brand, "generic": it.generic, "strength": it.strength,
                "per_dose": it.per_dose, "purpose": it.purpose, "purpose_bn": it.purpose_bn}

    # Only a reviewer-APPROVED Ramadan plan changes today's medicines; a request never does
    ramadan = None
    if p.ramadan_status == "approved":
        ramadan = {
            "sehri": [entry(it) for it in items if "sehri" in it.ramadan_slots],
            "iftar": [entry(it) for it in items if "iftar" in it.ramadan_slots],
            # nothing disappears silently: medicines the plan does not place are listed
            "not_in_plan": [entry(it) for it in items if it.schedule and not it.ramadan_slots],
            "note": p.ramadan_note, "approved_by": p.ramadan_approved_by, "approved_at": p.ramadan_approved_at,
        }
    return {
        "slots": {slot: [entry(it) for it in approved if slot in it.schedule] for slot in SLOTS},
        "waiting_approval": sum(1 for it in items if it.schedule and not it.schedule_approved_at),
        "as_needed": [entry(it) for it in items if not it.schedule],
        "ramadan_status": p.ramadan_status,
        "ramadan": ramadan,
        "patient": {"id": p.id, "name": p.name, "name_bn": p.name_bn},
        "demo_label": DEMO_LABEL if p.is_demo else None,
    }


@router.get("/patients/{pid}/visit", dependencies=[Depends(family_access)])
def visit_prep(pid: int, store: Store = Depends(get_store)) -> dict:
    """Before the doctor visit: medicines, what changed since the last visit and who changed
    it, confirmed findings and notes, recent blood pressure, and the family's questions."""
    p = _patient_or_404(store, pid)
    items = store.list_items(pid, confirmed_only=True)
    since = _parse_ts(p.last_visit_at)

    def after(ts) -> bool:
        return ts is not None and (since is None or _parse_ts(ts) > since)

    current = [it for it in items if counts(it)]
    changes = (
        [{"kind": "added", "brand": it.brand, "generic": it.generic, "at": it.created_at, "by": it.prescriber}
         for it in current if since is not None and after(it.created_at)]
        + [{"kind": "stopped", "brand": it.brand, "generic": it.generic, "at": it.stopped_at, "by": it.stopped_by}
           for it in items if it.stopped and after(it.stopped_at)]
    )
    four_weeks = (date.today() - timedelta(days=28)).isoformat()
    findings = [{**f, "items": [i["brand"] for i in f["items"]]}
                for f in _with_items(store, store.list_flags(pid, statuses=("confirmed",)))]
    return {
        "patient": {"id": p.id, "name": p.name, "name_bn": p.name_bn, "age": p.age, "conditions": p.conditions},
        "last_visit_at": p.last_visit_at,
        "medicines": [{"brand": it.brand, "generic": it.generic, "strength": it.strength, "schedule": it.schedule,
                       "per_dose": it.per_dose, "prescriber": it.prescriber, "purpose": it.purpose,
                       "purpose_bn": it.purpose_bn} for it in current],
        "changes": changes,
        "findings": [{"code": f["code"], "severity": f["severity"], "brands": f["items"], "note": f["note"],
                      "explanation_bn": f["explanation_bn"], "reviewer": f["reviewer"]} for f in findings],
        "bp": store.list_bp(pid, limit=60, since=four_weeks),
        "questions": p.visit_questions,
        "pharmacist_questions": [{"text": q["text"], "reply": q["reply"], "replied_by": q["replied_by"]}
                                 for q in store.list_questions(pid)],
        "allergies": p.allergies,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "demo_label": DEMO_LABEL if p.is_demo else None,
    }


@router.post("/patients/{pid}/visit/done", dependencies=[Depends(family_access), Depends(limit_writes)])
def visit_done(pid: int, store: Store = Depends(get_store)) -> dict:
    """After the visit: start counting changes from now; the family scans the new prescription next."""
    _patient_or_404(store, pid)
    store.update_patient(pid, last_visit_at=now(), visit_questions=[])
    store.log_activity(pid, "visit_done")
    return {"next": f"/p/{pid}/scan"}


@router.get("/patients/{pid}/cleanup", dependencies=[Depends(family_access)])
def cleanup(pid: int, store: Store = Depends(get_store)) -> dict:
    """Strips to set aside so nobody takes them by mistake: expired, or stopped by the reviewer."""
    _patient_or_404(store, pid)
    items = store.list_items(pid, confirmed_only=True)

    def entry(it: MedicineItem, reason: str) -> dict:
        return {"id": it.id, "brand": it.brand, "generic": it.generic, "strength": it.strength,
                "expiry": it.expiry, "reason": reason, "stopped_by": it.stopped_by}

    todo = [entry(it, "expired" if is_expired(it) else "stopped")
            for it in items if not it.set_aside and (is_expired(it) or it.stopped)]
    done = [entry(it, "expired" if is_expired(it) else "stopped" if it.stopped else "other")
            for it in items if it.set_aside]
    return {"to_set_aside": todo, "set_aside": done}


@router.get("/patients/{pid}/savings", dependencies=[Depends(family_access)])
def savings(pid: int, store: Store = Depends(get_store)) -> dict:
    """Same generic, same strength, same form, lower demo reference price. Never switches a brand."""
    _patient_or_404(store, pid)
    items = store.list_items(pid, confirmed_only=True)
    duplicate_ids = {i for f in store.list_flags(pid, statuses=("pending_review", "confirmed"))
                     if f.code in ("DUPLICATE_GENERIC", "THERAPEUTIC_DUPLICATION") for i in f.item_ids}
    return find_savings(items, duplicate_ids)


@router.post("/patients/{pid}/ramadan-request", dependencies=[Depends(family_access), Depends(limit_writes)])
def ramadan_request(pid: int, store: Store = Depends(get_store)) -> dict:
    """The family asks for a fasting review. Nothing changes until a reviewer approves a plan."""
    p = _patient_or_404(store, pid)
    if p.ramadan_status != "approved":
        store.update_patient(pid, ramadan_status="requested", ramadan_requested_at=now())
        store.log_activity(pid, "ramadan_requested")
    return {"ramadan_status": store.get_patient(pid).ramadan_status}  # type: ignore[union-attr]


@router.delete("/patients/{pid}/ramadan", status_code=204, dependencies=[Depends(family_access)])
def ramadan_end(pid: int, store: Store = Depends(get_store)) -> None:
    """End of Ramadan (or a withdrawn request): back to the usual approved times."""
    _patient_or_404(store, pid)
    for it in store.list_items(pid):
        if it.ramadan_slots:
            store.update_item(it.id, ramadan_slots=[])
    store.update_patient(pid, ramadan_status=None, ramadan_requested_at=None, ramadan_note=None,
                         ramadan_approved_by=None, ramadan_approved_at=None)
    store.log_activity(pid, "ramadan_ended")


@router.get("/ramadan/requests", dependencies=[Depends(require_reviewer)])
def ramadan_requests(store: Store = Depends(get_store)) -> list[dict]:
    """Fasting reviews waiting for a pharmacist or doctor, oldest first."""
    out = []
    for p in store.list_patients():
        if p.ramadan_status != "requested":
            continue
        items = [it for it in store.list_items(p.id, confirmed_only=True) if counts(it)]
        out.append({"patient": {"id": p.id, "name": p.name, "name_bn": p.name_bn, "age": p.age,
                                "conditions": p.conditions, "is_demo": p.is_demo},
                    "requested_at": p.ramadan_requested_at,
                    "items": [{"id": it.id, "brand": it.brand, "generic": it.generic, "strength": it.strength,
                               "schedule": it.schedule, "per_dose": it.per_dose} for it in items]})
    return sorted(out, key=lambda r: str(r["requested_at"]))


class RamadanItem(BaseModel):
    item_id: int
    slots: list[Literal["sehri", "iftar"]] = []


class RamadanApproval(BaseModel):
    reviewer: str | None = None  # ignored for personal logins
    note: str = Field(min_length=2, max_length=1000)
    items: list[RamadanItem]


@router.post("/patients/{pid}/ramadan-approve")
def ramadan_approve(pid: int, body: RamadanApproval, rev: ReviewerAccount = Depends(current_reviewer),
                    store: Store = Depends(get_store)) -> dict:
    """A pharmacist or doctor maps each medicine to sehri and/or iftar, with a note.
    Medicines left without a slot are shown to the family as "not in the Ramadan plan"."""
    _patient_or_404(store, pid)
    own = {it.id: it for it in store.list_items(pid, confirmed_only=True)}
    for entry in body.items:
        if entry.item_id not in own:
            raise HTTPException(422, f"Item {entry.item_id} is not a confirmed medicine of this household")
    chosen = {e.item_id: sorted(set(e.slots), key=["sehri", "iftar"].index) for e in body.items}
    for item_id, it in own.items():
        store.update_item(item_id, ramadan_slots=chosen.get(item_id, []))
    store.update_patient(pid, ramadan_status="approved", ramadan_note=body.note.strip(),
                         ramadan_approved_by=who(rev, body.reviewer), ramadan_approved_at=now())
    store.log_activity(pid, "ramadan_approved")
    return today(pid, store)


DOSE_DAYS_BACK = 7      # a family can tick today and the previous 7 days


class DoseIn(BaseModel):
    item_id: int
    day: date
    slot: Literal["morning", "noon", "night"]
    status: Literal["taken", "missed"]


@router.post("/patients/{pid}/doses", status_code=201, dependencies=[Depends(family_access), Depends(limit_writes)])
def record_dose(pid: int, body: DoseIn, store: Store = Depends(get_store)) -> dict:
    """The family ticks a dose as taken or not taken. A second tap on the same slot updates it."""
    _patient_or_404(store, pid)
    it = store.get_item(body.item_id)
    if it is None or it.patient_id != pid or not it.confirmed:
        raise HTTPException(404, "Item not found")
    if not _tickable(it) or body.slot not in it.schedule:
        raise HTTPException(422, "Only times the pharmacist approved can be ticked")
    # one day of slack: the server runs on UTC, families are up to 14 hours ahead of it
    if body.day > date.today() + timedelta(days=1):
        raise HTTPException(422, "The day cannot be in the future")
    if body.day < date.today() - timedelta(days=DOSE_DAYS_BACK):
        raise HTTPException(422, f"Only the last {DOSE_DAYS_BACK} days can be ticked")
    approved_on = _parse_ts(it.schedule_approved_at).date()  # type: ignore[union-attr]
    if body.day < approved_on - timedelta(days=1):
        raise HTTPException(422, "There was no approved plan on that day")
    return store.record_dose(pid, it.id, body.day.isoformat(), body.slot, body.status)


@router.get("/patients/{pid}/doses", dependencies=[Depends(family_access)])
def list_doses(pid: int, days: int = Query(7, ge=1, le=DOSE_DAYS_BACK + 1), store: Store = Depends(get_store)) -> list[dict]:
    """The family's own ticks. Never percentages: adherence numbers are for the pharmacist only."""
    _patient_or_404(store, pid)
    return store.list_doses(pid, since=(date.today() - timedelta(days=days - 1)).isoformat())
