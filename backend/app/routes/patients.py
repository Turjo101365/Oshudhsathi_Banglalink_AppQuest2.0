"""Households and their medicines: create, change, export, delete, and the rules check."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from ..agent import resolve_brand
from ..alerts import _notify_red_flags
from ..demo import DEMO_LABEL
from ..deps import _item_or_404, _patient_or_404, _with_items, family_access, get_store, item_access, require_reviewer
from ..household import _review_state, _sync_rules, is_expired
from ..models import MedicineItem, MedicineItemIn, MedicineItemPatch, PatientCreate, PatientPatch
from ..ratelimit import limit_new_patient, limit_writes
from ..store import now, Store
from ..voice_calls import phone as phones

router = APIRouter()


@router.get("/patients", dependencies=[Depends(require_reviewer)])
def list_patients(store: Store = Depends(get_store)) -> list[dict]:
    """Reviewer only. Never includes family keys: a lost link is re-issued by an admin."""
    return [p.model_dump(mode="json", exclude={"family_email"}) for p in store.list_patients()]


@router.post("/patients", status_code=201, dependencies=[Depends(limit_new_patient)])
def create_patient(body: PatientCreate, store: Store = Depends(get_store)) -> dict:
    """Creates a household after the family accepts the privacy notice. The response carries
    its private family key: keep it, it opens the household."""
    if body.is_demo:
        raise HTTPException(422, "Demo households are created by the seed script only")
    p = store.create_patient(body, family_email=body.family_email, email_opt_in=body.email_opt_in, consent=True)
    return {**p.model_dump(mode="json"), "family_key": store.family_key(p.id)}


class DeleteIn(BaseModel):
    confirm: Literal["DELETE"]


@router.post("/patients/{pid}/family-key/rotate", dependencies=[Depends(family_access), Depends(limit_writes)])
def rotate_family_key(pid: int, store: Store = Depends(get_store)) -> dict:
    """A new private link for the household. The old link stops working immediately."""
    p = _patient_or_404(store, pid)
    if p.is_demo:
        raise HTTPException(403, "The demo household's link cannot be changed")
    return {"family_key": store.rotate_family_key(pid)}


@router.get("/patients/{pid}/export", dependencies=[Depends(family_access)])
def export_household(pid: int, store: Store = Depends(get_store)) -> dict:
    """Everything the family can see, as one JSON file. Findings: confirmed only (AGENTS.md rule 2)."""
    p = _patient_or_404(store, pid)
    return {
        "exported_at": now(),
        "household": p.model_dump(mode="json"),
        "medicines": [it.model_dump(mode="json") for it in store.list_items(pid)],
        "confirmed_findings": [
            {k: f[k] for k in ("code", "severity", "note", "explanation_bn", "reviewer", "reviewed_at")}
            | {"medicines": [i["brand"] for i in f["items"]]}
            for f in _with_items(store, store.list_flags(pid, statuses=("confirmed",), active_only=False))
        ],
        "blood_pressure": store.list_bp(pid, limit=10_000),
        "questions": [{k: q[k] for k in ("text", "created_at", "reply", "replied_by", "replied_at")}
                      for q in store.list_questions(pid)],
        "activity": store.list_activity(pid, limit=10_000),
        "kidney_tests": [{k: t[k] for k in ("taken_on", "creatinine_mg_dl", "source", "entered_by")}
                         for t in store.list_kidney_tests(pid)],
        "dose_ticks": store.list_doses(pid, since="0000-00-00"),
        "check_in_calls": _calls_export(store, pid),
    }


def _calls_export(store: Store, pid: int) -> dict:
    sch = store.get_call_schedule(pid)
    return {
        "schedule": None if sch is None else {
            "active": bool(sch["active"]), "local_time": sch["local_time"], "consent_at": sch["consent_at"],
            "consent_by": sch["consent_by"], "phone": phones.masked(phones.decrypt(sch["phone_enc"])),
            "channel": sch.get("channel", "call")},
        "calls": [{k: a[k] for k in ("day", "attempt_no", "status", "provider", "answers", "created_at")}
                  for a in store.list_call_attempts(pid)],
        "whatsapp_checkins": [{k: c[k] for k in ("day", "status", "provider", "answers", "created_at")}
                              for c in store.list_checkins(pid)],
    }


@router.delete("/patients/{pid}", status_code=204, dependencies=[Depends(family_access), Depends(limit_writes)])
def delete_household(pid: int, body: DeleteIn, store: Store = Depends(get_store)) -> None:
    """The family deletes the household and everything about it. Cannot be undone."""
    p = _patient_or_404(store, pid)
    if p.is_demo:
        raise HTTPException(403, "The demo household cannot be deleted")
    store.delete_household(pid)


@router.get("/patients/{pid}", dependencies=[Depends(family_access)])
def get_patient(pid: int, store: Store = Depends(get_store)) -> dict:
    p = _patient_or_404(store, pid)
    return {**p.model_dump(), "demo_label": DEMO_LABEL if p.is_demo else None}


@router.get("/patients/{pid}/items", response_model=list[MedicineItem], dependencies=[Depends(family_access)])
def list_items(pid: int, store: Store = Depends(get_store)):
    _patient_or_404(store, pid)
    return store.list_items(pid)


@router.post("/patients/{pid}/items", response_model=MedicineItem, status_code=201,
          dependencies=[Depends(family_access), Depends(limit_writes)])
def add_item(pid: int, body: MedicineItemIn, confirmed: bool = False, store: Store = Depends(get_store)):
    _patient_or_404(store, pid)
    match = resolve_brand(body.brand, body.strength, store)
    item = store.add_item(pid, body, **match, confirmed=False)
    if confirmed:
        item = _confirm_allowed(store, item)
    return item


def _confirm_allowed(store: Store, item: MedicineItem) -> MedicineItem:
    """A human confirms an item. Unknown brands can be confirmed (they are then simply
    not checked by the rules) but stay marked needs_review in every view."""
    return store.update_item(item.id, confirmed=True)  # type: ignore[return-value]


@router.patch("/items/{item_id}", response_model=MedicineItem,
           dependencies=[Depends(item_access), Depends(limit_writes)])
def patch_item(item_id: int, body: MedicineItemPatch, store: Store = Depends(get_store)):
    item = _item_or_404(store, item_id)
    fields = body.model_dump(exclude_unset=True)
    if fields.get("set_aside") and not (item.stopped or is_expired(item)):
        # the family puts away only expired strips or what the reviewer stopped; nothing else
        raise HTTPException(422, "Only expired medicines or ones the pharmacist stopped can be set aside")
    if any(k in fields and fields[k] != getattr(item, k) for k in ("schedule", "per_dose")):
        fields.update(schedule_approved_by=None, schedule_approved_at=None)
        if item.confirmed:
            store.log_activity(item.patient_id, "schedule_updated", 1)
    if fields.get("set_aside") and not item.set_aside:
        store.log_activity(item.patient_id, "set_aside", 1)
    if "brand" in fields or "strength" in fields:
        brand = fields.get("brand", item.brand)
        strength = fields.get("strength", item.strength)
        fields.update(resolve_brand(brand, strength, store))
        # a human typed or corrected it: it is no longer a low-confidence machine reading
        fields["confidence"] = 1.0
        fields["source"] = item.source if "brand" not in fields else "manual"
    if any(k in fields for k in ("brand", "strength", "expiry")):
        fields["second_read"] = None  # the OCR check was about the old reading, not this one
    updated = store.update_item(item_id, **fields)
    if updated is None:
        # removed while the brand lookup above was running (e.g. the family tapped "remove")
        raise HTTPException(404, "This medicine was removed from the list")
    return updated


@router.get("/brands/suggest", dependencies=[Depends(limit_writes)])
def brands_suggest(q: str = Query(min_length=1, max_length=80)) -> list[dict]:
    """"Did you mean?" for a brand the app did not recognise: up to three table brands, for the family
    to tap if one is what is printed. Public brand-table data only; nothing about a household."""
    from .. import brand_suggest
    return brand_suggest.suggest(q)


@router.delete("/items/{item_id}", status_code=204, dependencies=[Depends(item_access), Depends(limit_writes)])
def delete_item(item_id: int, store: Store = Depends(get_store)) -> None:
    _item_or_404(store, item_id)
    store.delete_item(item_id)


@router.post("/patients/{pid}/check", dependencies=[Depends(family_access), Depends(limit_writes)])
def run_check(pid: int, store: Store = Depends(get_store)) -> dict:
    """Runs the deterministic rules on CONFIRMED items. New flags start as pending_review."""
    patient = _patient_or_404(store, pid)
    before = {f.key for f in store.list_flags(pid, active_only=False)}
    confirmed = store.list_items(pid, confirmed_only=True)
    stored = _sync_rules(store, patient, confirmed)
    store.mark_checked(pid)
    store.log_activity(pid, "sent_for_review", len(confirmed))
    new = [f for f in stored if f.key not in before]
    _notify_red_flags(pid, [f for f in new if f.severity == "red"])
    return {
        "checked_items": len(confirmed),
        "unchecked_items": sum(1 for it in confirmed if not it.generic),
        "flags_total": len(stored),
        "flags_new": len(new),
        "review_state": _review_state(store, pid),
    }


@router.get("/patients/{pid}/status", dependencies=[Depends(family_access)])
def family_status(pid: int, store: Store = Depends(get_store)) -> dict:
    """Family-safe status: says whether a review is in progress, never what is pending."""
    p = _patient_or_404(store, pid)
    return {
        "review_state": _review_state(store, pid),
        "last_checked_at": p.last_checked_at,
        "confirmed_flags": len(store.list_flags(pid, statuses=("confirmed",))),
        "items_confirmed": len(store.list_items(pid, confirmed_only=True)),
    }


@router.patch("/patients/{pid}", dependencies=[Depends(family_access), Depends(limit_writes)])
def patch_patient(pid: int, body: PatientPatch, store: Store = Depends(get_store)) -> dict:
    """Allergies, emergency contact and visit questions, entered by the family."""
    p = _patient_or_404(store, pid)
    fields = body.model_dump(exclude_unset=True)
    if "allergies" in fields:
        fields["allergies"] = [a.strip() for a in fields["allergies"] or [] if a.strip()]
        if fields["allergies"] != p.allergies:  # a changed list needs the pharmacist again
            fields.update(allergies_confirmed_by=None, allergies_confirmed_at=None)
    if "visit_questions" in fields:
        fields["visit_questions"] = [q.strip() for q in fields["visit_questions"] or [] if q.strip()]
    updated = store.update_patient(pid, **fields)
    return {**updated.model_dump(), "demo_label": DEMO_LABEL if updated.is_demo else None}  # type: ignore[union-attr]


@router.get("/patients/{pid}/activity", dependencies=[Depends(family_access)])
def activity(pid: int, limit: int = Query(20, ge=1, le=100), store: Store = Depends(get_store)) -> list[dict]:
    """What happened in this household, for siblings far away: kinds and counts only."""
    _patient_or_404(store, pid)
    return store.list_activity(pid, limit)
