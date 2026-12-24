"""Daily WhatsApp check-in (app/whatsapp_checkin): test message, simulator and webhook."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from ..alerts import _notify_emergency
from ..deps import _patient_or_404, family_access, get_store
from ..ratelimit import limit_writes
from ..store import Store
from ..voice_calls import service as calls
from ..whatsapp_checkin import cloud as wa_cloud, service as wa

router = APIRouter()


class WaReplyIn(BaseModel):
    button: str = Field(min_length=1, max_length=80)


class WaTextIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)


def _wa_view(c: dict) -> dict:
    return {k: c[k] for k in ("id", "status", "state", "provider", "answers", "transcript")}


@router.post("/patients/{pid}/whatsapp/test", status_code=201, dependencies=[Depends(family_access), Depends(limit_writes)])
def whatsapp_test(pid: int, store: Store = Depends(get_store)) -> dict:
    """"Send now (test)". The simulator has no limits; a real message respects quiet hours and two a day."""
    _patient_or_404(store, pid)
    sch = store.get_call_schedule(pid)
    if not (sch and sch["active"] and sch.get("channel") == "whatsapp"):
        raise HTTPException(409, "Turn on the daily WhatsApp message first / আগে দৈনিক হোয়াটসঅ্যাপ মেসেজ চালু করুন")
    if not calls.approved_slots(store, pid):
        raise HTTPException(409, "The pharmacist has not approved medicine times yet / ফার্মাসিস্ট এখনো সময় ঠিক করেননি")
    now_ = calls.dhaka_now()
    if wa.real():
        if calls.quiet(now_):
            raise HTTPException(409, "No messages between 21:00 and 08:00 / রাত ৯টা থেকে সকাল ৮টা পর্যন্ত মেসেজ নয়")
        if len(store.list_checkins(pid, day=now_.date().isoformat())) >= 2:
            raise HTTPException(429, "Daily limit reached / আজকের সীমা শেষ")
    for c in store.list_checkins(pid, day=now_.date().isoformat()):  # one conversation at a time
        if c["status"] in wa.OPEN:
            store.update_checkin(c["id"], status="no_reply")
    try:
        return _wa_view(wa.start(store, pid, now_))
    except ValueError:
        raise HTTPException(422, "A WhatsApp number is needed / হোয়াটসঅ্যাপ নম্বর দরকার") from None


@router.get("/patients/{pid}/whatsapp/current", dependencies=[Depends(family_access)])
def whatsapp_current(pid: int, store: Store = Depends(get_store)) -> dict | None:
    _patient_or_404(store, pid)
    today = store.list_checkins(pid, day=calls.dhaka_now().date().isoformat())
    return _wa_view(today[-1]) if today else None


def _sim_checkin(cid: int, store: Store, x_family_key: str | None, x_reviewer_token: str | None) -> dict:
    c = store.get_checkin(cid)
    if c is None or c["provider"] != "simulator":
        raise HTTPException(404, "Check-in not found")
    try:
        family_access(c["patient_id"], x_family_key, x_reviewer_token, store)
    except HTTPException:
        raise HTTPException(404, "Check-in not found") from None
    return c


@router.post("/whatsapp/sim/{cid}/reply", dependencies=[Depends(limit_writes)])
def whatsapp_sim_reply(cid: int, body: WaReplyIn, x_family_key: str | None = Header(default=None),
                       x_reviewer_token: str | None = Header(default=None), store: Store = Depends(get_store)) -> dict:
    c = _sim_checkin(cid, store, x_family_key, x_reviewer_token)
    return _wa_view(wa.reply(store, c, body.button, lambda p: _notify_emergency(p, "whatsapp_emergency")))


@router.post("/whatsapp/sim/{cid}/text", dependencies=[Depends(limit_writes)])
def whatsapp_sim_text(cid: int, body: WaTextIn, x_family_key: str | None = Header(default=None),
                      x_reviewer_token: str | None = Header(default=None), store: Store = Depends(get_store)) -> dict:
    c = _sim_checkin(cid, store, x_family_key, x_reviewer_token)
    return _wa_view(wa.typed(store, c, body.text, lambda p: _notify_emergency(p, "whatsapp_emergency")))


@router.get("/whatsapp/webhook")
def whatsapp_verify(request: Request):
    """Meta's subscription check: echo hub.challenge when hub.verify_token matches WHATSAPP_VERIFY_TOKEN."""
    from fastapi.responses import PlainTextResponse

    q = request.query_params
    if not wa_cloud.verify_subscription(q.get("hub.mode"), q.get("hub.verify_token")):
        raise HTTPException(403, "Verification failed")
    return PlainTextResponse(q.get("hub.challenge", ""))


@router.post("/whatsapp/webhook", dependencies=[Depends(limit_writes)])
async def whatsapp_webhook(request: Request, store: Store = Depends(get_store)) -> dict:
    """Taps and messages from WhatsApp. The X-Hub-Signature-256 HMAC is checked over the raw body first."""
    import json

    raw = await request.body()
    if not wa_cloud.verify_signature(raw, request.headers.get("x-hub-signature-256")):
        raise HTTPException(403, "Bad signature")
    try:
        body = json.loads(raw)
    except ValueError:
        raise HTTPException(400, "Bad JSON") from None
    return {"handled": wa.handle_webhook(store, body, lambda p: _notify_emergency(p, "whatsapp_emergency"))}
