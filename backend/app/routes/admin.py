"""Reviewer accounts, admin tasks and the demo reset."""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException

from .. import notify
from ..demo_seed import seed_demo
from ..deps import _patient_or_404, current_reviewer, demo_mode, get_store, require_admin
from ..household import build_weekly_report
from ..models import ReviewerAccount, ReviewerCreate
from ..ratelimit import limit_writes
from ..store import Store

router = APIRouter()


@router.post("/demo/reset", dependencies=[Depends(limit_writes)])
def demo_reset(store: Store = Depends(get_store)) -> dict:
    """Fresh demo household for the next judge: some findings confirmed for the family view,
    some pending for the reviewer queue. Touches only the invented demo household.
    Exists only on the demo instance (DEMO_MODE)."""
    import time

    if not demo_mode():
        raise HTTPException(404, "Not found")
    started = time.perf_counter()
    result = seed_demo(store, "judge")
    return {**result, "ms": round((time.perf_counter() - started) * 1000)}


@router.get("/reviewer/me")
def reviewer_me(rev: ReviewerAccount = Depends(current_reviewer)) -> dict:
    """Who is signed in: shown in the dashboard and recorded on every decision."""
    return rev.model_dump(mode="json")


def _invite(token: str) -> str:
    return f"{notify.app_url()}/review?invite={token}"


@router.post("/admin/reviewers", status_code=201, dependencies=[Depends(require_admin)])
def create_reviewer(body: ReviewerCreate, store: Store = Depends(get_store)) -> dict:
    """A personal login for one pharmacist or doctor. The invite link is shown ONCE: send it privately."""
    rev, token = store.create_reviewer(body.name, body.role, body.reg_no)
    return {**rev.model_dump(mode="json"), "token": token, "invite_url": _invite(token)}


@router.get("/admin/reviewers", dependencies=[Depends(require_admin)])
def list_reviewers(store: Store = Depends(get_store)) -> list[dict]:
    return [r.model_dump(mode="json") for r in store.list_reviewers()]


@router.post("/admin/reviewers/{rid}/revoke", dependencies=[Depends(require_admin)])
def revoke_reviewer(rid: int, store: Store = Depends(get_store)) -> dict:
    rev = store.revoke_reviewer(rid)
    if rev is None:
        raise HTTPException(404, "Reviewer not found")
    return rev.model_dump(mode="json")


@router.post("/admin/reviewers/{rid}/reissue", dependencies=[Depends(require_admin)])
def reissue_reviewer(rid: int, store: Store = Depends(get_store)) -> dict:
    """A new invite link for the same person; the old one stops working."""
    if store.get_reviewer(rid) is None:
        raise HTTPException(404, "Reviewer not found")
    token = store.reissue_reviewer(rid)
    return {**store.get_reviewer(rid).model_dump(mode="json"), "token": token, "invite_url": _invite(token)}  # type: ignore[union-attr]


@router.post("/admin/patients/{pid}/family-key", dependencies=[Depends(require_admin)])
def admin_family_key(pid: int, store: Store = Depends(get_store)) -> dict:
    """A family lost its link (new phone, cleared browser): a fresh link replaces the old one."""
    p = _patient_or_404(store, pid)
    if p.is_demo:
        raise HTTPException(403, "The demo household's link cannot be changed")
    key = store.rotate_family_key(pid)
    return {"family_key": key, "family_url": f"{notify.app_url()}/p/{pid}?key={key}"}


@router.post("/admin/notify/weekly", dependencies=[Depends(require_admin)])
def notify_weekly(store: Store = Depends(get_store)) -> dict:
    """The weekly report email for every household that opted in; at most once per ISO week.
    Called by a scheduled job (GitHub Actions) with the admin token."""
    y, w, _ = date.today().isocalendar()
    period, sent = f"{y}-W{w:02d}", 0
    if not notify.configured():
        return {"period": period, "sent": 0, "email": False}
    for p in store.list_patients():
        if p.is_demo or not (p.family_email and p.email_opt_in):
            continue
        if not store.notification_once(p.id, "weekly", period):
            continue
        subject, text = notify.weekly(p.id, build_weekly_report(store, p.id))
        notify.send(notify.Email(p.family_email, subject, text))
        sent += 1
    return {"period": period, "sent": sent, "email": True}
