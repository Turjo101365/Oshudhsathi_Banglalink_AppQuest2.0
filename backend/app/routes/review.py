"""The reviewer's side: flags and decisions, clinical fields, kidney tests, summaries and trends."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field, model_validator

from .. import adherence_risk, clinical, kidney as kidney_fn
from ..alerts import _maybe_results_email, log
from ..deps import (
    _item_or_404, _patient_or_404, _reviewer_from_token, _rid, _with_items, current_reviewer, family_access,
    get_store, require_reviewer, who,
)
from ..explain import explain_flag
from ..household import _parse_ts, _sync_rules, adherence_summary
from ..llm_router import Router
from ..models import ClinicalPatch, MedicineItem, Patient, ReviewerAccount, ReviewIn, RuleItem
from ..refills import counts
from ..rules import start_omissions
from ..stats import bp_trend
from ..store import now, Store
from ..tables import load_rule_tables
from ..triage import household_risk
from ..voice_calls import service as calls

router = APIRouter()


@router.get("/patients/{pid}/flags", dependencies=[Depends(family_access)])
def list_flags(
    pid: int,
    view: Literal["family", "reviewer"] = Query("family"),
    x_reviewer_token: str | None = Header(default=None),
    store: Store = Depends(get_store),
) -> list[dict]:
    """view=family returns ONLY confirmed flags (AGENTS.md rule 2). view=reviewer needs the token."""
    _patient_or_404(store, pid)
    if view == "reviewer":
        if _reviewer_from_token(x_reviewer_token, store) is None:
            raise HTTPException(401, "Reviewer login required")
        return _with_items(store, store.list_flags(pid))
    flags = store.list_flags(pid, statuses=("confirmed",))
    assert all(f.status == "confirmed" for f in flags)
    # the pharmacist's pack checklist is for the record, never shown to the family
    return [{k: v for k, v in f.items() if k != "checklist"} for f in _with_items(store, flags)]


@router.get("/flags", dependencies=[Depends(require_reviewer)])
def review_queue(
    status: Literal["pending_review", "confirmed", "dismissed", "all"] = "pending_review",
    store: Store = Depends(get_store),
) -> dict:
    """Reviewer queue across patients: red first, then the higher-risk household, then
    longest waiting. The risk score only orders the queue (app/triage.py); it never
    changes a flag."""
    flags = store.list_flags(statuses=None if status == "all" else (status,))
    patients = {p.id: p for p in store.list_patients()}
    pending = store.list_flags(statuses=("pending_review",))
    acb = load_rule_tables().acb
    risk: dict[int, dict] = {}
    for pid in {f.patient_id for f in flags}:
        if (p := patients.get(pid)) is not None:
            totals = adherence_summary(store, pid)["household"]
            risk[pid] = household_risk(p, store.list_items(pid, confirmed_only=True),
                                       [f for f in pending if f.patient_id == pid], acb,
                                       adherence=(totals["taken"], totals["missed"]),
                                       followup=adherence_risk.followup_suggested(store, p),
                                       calls_missed=calls.calls_missed(store, pid))
    rows = []
    for f in _with_items(store, flags):
        p = patients.get(f["patient_id"])
        rows.append({**f, "patient": {"id": p.id, "name": p.name, "name_bn": p.name_bn, "age": p.age,
                                      "is_demo": p.is_demo} if p else None,
                     "priority": risk.get(f["patient_id"], {"score": 0, "reasons": []})})
    rows.sort(key=lambda r: (0 if r["severity"] == "red" else 1, -r["priority"]["score"], r["created_at"]))
    return {
        "flags": rows,
        "counts": {
            "pending": len(pending),
            "red": sum(f.severity == "red" for f in pending),
            "amber": sum(f.severity == "amber" for f in pending),
            "doctor": sum(f.routed_to == "doctor" for f in pending),
            "pharmacist": sum(f.routed_to == "pharmacist" for f in pending),
        },
    }


@router.post("/flags/{flag_id}/review")
def review_flag(flag_id: int, body: ReviewIn, rev: ReviewerAccount = Depends(current_reviewer),
                store: Store = Depends(get_store)) -> dict:
    flag = store.get_flag(flag_id)
    if flag is None:
        raise HTTPException(404, "Flag not found")
    note = (body.note or "").strip() or None
    if body.status == "dismissed" and not note:
        raise HTTPException(422, "A short note is required to dismiss a flag")
    body = body.model_copy(update={"note": note, "reviewer": who(rev, body.reviewer)})
    explanation = None
    if body.status == "confirmed":
        items = [it for i in flag.item_ids if (it := store.get_item(i))]
        patient = store.get_patient(flag.patient_id)
        confirmed_flag = flag.model_copy(update={"status": "confirmed"})
        explanation, how = explain_flag(
            confirmed_flag, items, note, Router(store=store),
            redact=[patient.name, patient.name_bn or ""] if patient else [],
        )
        log.info("flag %s explanation via %s", flag_id, how)
    opened = _parse_ts(flag.opened_at) if flag.opened_at else None
    seconds = (datetime.now(timezone.utc) - opened).total_seconds() if opened else None
    updated = store.review_flag(flag_id, body, explanation, seconds=seconds, reviewer_id=_rid(rev))
    if body.status == "confirmed":
        store.log_activity(flag.patient_id, "finding_confirmed", 1)
        try:  # Applink: "a new confirmed finding is waiting" by SMS, no names (one per household per day)
            from ..applink import service as applink_service
            applink_service.finding_confirmed(store, flag.patient_id)
        except Exception:  # noqa: BLE001 - a failed SMS must never undo a clinician's decision
            log.exception("applink finding SMS failed")
    _maybe_results_email(store, flag.patient_id)
    return _with_items(store, [updated])[0]


@router.post("/flags/{flag_id}/undo")
def undo_review(flag_id: int, reviewer: str | None = Query(None), rev: ReviewerAccount = Depends(current_reviewer),
                store: Store = Depends(get_store)) -> dict:
    flag = store.get_flag(flag_id)
    if flag is None:
        raise HTTPException(404, "Flag not found")
    return _with_items(store, [store.undo_review(flag_id, who(rev, reviewer), reviewer_id=_rid(rev))])[0]


@router.get("/patients/{pid}/reviews", dependencies=[Depends(require_reviewer)])
def audit_trail(pid: int, store: Store = Depends(get_store)) -> list[dict]:
    _patient_or_404(store, pid)
    return store.list_reviews(pid)


class ReviewerIn(BaseModel):
    reviewer: str | None = None  # ignored for personal logins


@router.post("/patients/{pid}/allergies/confirm")
def confirm_allergies(pid: int, body: ReviewerIn | None = Body(default=None),
                      rev: ReviewerAccount = Depends(current_reviewer), store: Store = Depends(get_store)) -> dict:
    _patient_or_404(store, pid)
    name = who(rev, body.reviewer if body else None)
    return store.update_patient(pid, allergies_confirmed_by=name, allergies_confirmed_at=now()).model_dump()  # type: ignore[union-attr]


@router.patch("/items/{item_id}/clinical", response_model=MedicineItem)
def clinical_patch(item_id: int, body: ClinicalPatch, rev: ReviewerAccount = Depends(current_reviewer),
                   store: Store = Depends(get_store)):
    """What it is for, and stopped: written by the pharmacist or doctor, never by AI."""
    _item_or_404(store, item_id)
    fields = body.model_dump(exclude_unset=True, exclude={"reviewer"})
    if "stopped" in fields:
        fields.update(stopped_by=who(rev, body.reviewer) if fields["stopped"] else None,
                      stopped_at=now() if fields["stopped"] else None)
    return store.update_item(item_id, **fields)


@router.post("/patients/{pid}/schedule/approve")
def approve_schedule(pid: int, body: ReviewerIn | None = Body(default=None),
                     rev: ReviewerAccount = Depends(current_reviewer), store: Store = Depends(get_store)) -> dict:
    """The reviewer approves the times on the list. Only approved times reach Today's medicines."""
    _patient_or_404(store, pid)
    ts, n, name = now(), 0, who(rev, body.reviewer if body else None)
    for it in store.list_items(pid, confirmed_only=True):
        if counts(it):
            store.update_item(it.id, schedule_approved_by=name, schedule_approved_at=ts)
            n += 1
    store.log_activity(pid, "schedule_approved", n)
    return {"approved": n}


@router.get("/flags/{flag_id}/why", dependencies=[Depends(require_reviewer)])
def flag_why(flag_id: int, store: Store = Depends(get_store)) -> dict:
    """Reviewer only: the knowledge-graph path that explains a finding (brand -> generic -> class ->
    group / rule, each step with its source). It explains; rules.py alone created the finding."""
    from .. import medgraph

    f = store.get_flag(flag_id)
    if f is None:
        raise HTTPException(404, "Flag not found")
    items = {it.id: it for it in store.list_items(f.patient_id)}
    chosen = [items[i] for i in f.item_ids if i in items]
    generics = sorted({g.strip().lower() for it in chosen for g in (it.generic or "").split("+") if g.strip()})
    return {"code": f.code, "data_source": f.data_source,
            "paths": medgraph.path_for([it.brand for it in chosen], generics, f.code, f.meta)}


@router.post("/flags/{flag_id}/opened", status_code=204, dependencies=[Depends(require_reviewer)])
def flag_opened(flag_id: int, store: Store = Depends(get_store)) -> None:
    if store.get_flag(flag_id) is None:
        raise HTTPException(404, "Flag not found")
    store.mark_flag_opened(flag_id)


@router.get("/patients/{pid}/case-summary")
def get_case_summary(pid: int, reviewer: str | None = None, rev: ReviewerAccount = Depends(current_reviewer),
                     store: Store = Depends(get_store)) -> dict:
    """AI summary for the reviewer, facts only; names are checked against the record."""
    p = _patient_or_404(store, pid)
    items = [it for it in store.list_items(pid, confirmed_only=True) if counts(it)]
    flags = store.list_flags(pid, statuses=("pending_review", "confirmed"))
    router = Router(store=store)
    # Graph RAG (v2) first: knowledge-graph facts, every sentence cited; v1 is the fallback
    out = clinical.case_summary_graph(p, items, flags, router)
    if out["summary"] is None and not out["dropped"].startswith("no model answered"):
        out = clinical.case_summary(p, items, flags, router)  # a second slow call after a timeout would not help
    # automation bias: after a reviewer's first 10 reviews the panel starts collapsed
    name = who(rev, reviewer) if (reviewer or not rev.is_demo) else None
    return {**out, "collapsed": bool(name) and store.reviews_by(name) >= 10}


@router.get("/patients/{pid}/bp-trend", dependencies=[Depends(require_reviewer)])
def get_bp_trend(pid: int, days: int = 28, store: Store = Depends(get_store)) -> dict:
    """Reviewer only: straight-line trend of the last `days` of home readings with a 95% CI.
    Descriptive arithmetic (app/stats.py); never shown to the family as advice."""
    _patient_or_404(store, pid)
    since_day = (date.today() - timedelta(days=max(7, min(days, 180)))).isoformat()
    return bp_trend(store.list_bp(pid, limit=500, since=since_day))


class KidneyTestIn(BaseModel):
    creatinine: float = Field(gt=0, le=2000)
    unit: Literal["mg/dL", "umol/L"] = "mg/dL"
    taken_on: date
    source: Literal["reviewer", "lab_report"] = "lab_report"

    @model_validator(mode="after")
    def _plausible(self) -> "KidneyTestIn":
        mg = kidney_fn.to_mg_dl(self.creatinine, self.unit)
        if not kidney_fn.MIN_CREATININE_MG_DL <= mg <= kidney_fn.MAX_CREATININE_MG_DL:
            raise ValueError("Creatinine must be between 0.2 and 20 mg/dL (18 and 1768 umol/L): check the value and unit")
        if self.taken_on > date.today() + timedelta(days=1):
            raise ValueError("The test date cannot be in the future")
        return self


def _kidney_view(store: Store, p: Patient) -> dict:
    latest = store.latest_kidney_test(p.id)
    ctx = kidney_fn.context_from(latest, p.age, p.sex)
    return {
        "sex": p.sex, "age": p.age,
        "latest": None if latest is None else {
            "taken_on": latest["taken_on"], "creatinine_mg_dl": round(float(latest["creatinine_mg_dl"]), 2),
            "source": latest["source"], "entered_by": latest["entered_by"],
            "egfr": round(ctx.egfr, 1) if ctx.egfr is not None else None,
            "stage": kidney_fn.kdigo_stage(ctx.egfr) if ctx.egfr is not None else None,
        },
        "needs_sex": latest is not None and p.sex is None,
        "tests": len(store.list_kidney_tests(p.id)),
        "equation": "CKD-EPI 2021 (race-free)",
    }


@router.get("/patients/{pid}/kidney", dependencies=[Depends(require_reviewer)])
def get_kidney(pid: int, store: Store = Depends(get_store)) -> dict:
    """Reviewer only: the latest creatinine, its eGFR (CKD-EPI 2021) and KDIGO stage."""
    return _kidney_view(store, _patient_or_404(store, pid))


@router.post("/patients/{pid}/kidney-tests", status_code=201)
def add_kidney_test(pid: int, body: KidneyTestIn, rev: ReviewerAccount = Depends(current_reviewer),
                    store: Store = Depends(get_store)) -> dict:
    """Reviewer only: a creatinine result (mg/dL or umol/L). Only creatinine is stored; eGFR is
    computed on read. The rules re-run, so kidney findings appear in the queue as pending."""
    p = _patient_or_404(store, pid)
    mg = round(kidney_fn.to_mg_dl(body.creatinine, body.unit), 3)
    store.add_kidney_test(pid, body.taken_on.isoformat(), mg, who(rev), body.source)
    if p.last_checked_at is not None:
        _sync_rules(store, p)
    store.log_activity(pid, "kidney_test_added", 1)
    return _kidney_view(store, p)


@router.get("/patients/{pid}/adherence", dependencies=[Depends(require_reviewer)])
def get_adherence(pid: int, store: Store = Depends(get_store)) -> dict:
    """Reviewer only: 14-day adherence per medicine with 95% Wilson intervals."""
    _patient_or_404(store, pid)
    return adherence_summary(store, pid)


@router.get("/patients/{pid}/start-notes", dependencies=[Depends(require_reviewer)])
def get_start_notes(pid: int, store: Store = Depends(get_store)) -> list[dict]:
    """Possible omissions (START v3), for the doctor. Never a family finding: the family is
    never told to start a medicine. Empty until our pharmacist enters and verifies criteria."""
    p = _patient_or_404(store, pid)
    items = store.list_items(pid, confirmed_only=True)
    rule_items = [RuleItem(**it.model_dump(include=set(RuleItem.model_fields))) for it in items if counts(it)]
    return start_omissions(rule_items, p.conditions, load_rule_tables().stopp_start)
