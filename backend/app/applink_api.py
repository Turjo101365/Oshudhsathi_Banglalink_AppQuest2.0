"""HTTP routes of the Applink layer (Banglalink AppQuest 2.0). Mounted by main.py.

  Applink -> us     /applink/ussd/receive, /applink/sms/receive, /applink/sms/report,
                    /applink/subscription/notify, /applink/caas/notify
  schedule          /applink/run-due (cron token or admin token)
  simulator         /applink/sim/* (the /phone page; the demo household, or a household you can open)
  family app        /patients/{pid}/applink/* (numbers, Family Plan, payments)
  logins            /auth/otp/* (phone-number login and link recovery), /reviewer/otp/* (pharmacist 2-step)
  setup             /applink/outbound-ip (admin): the server's outgoing IPs, for Applink's host address field
                    /applink/smoke (admin): a read-only call that checks the credentials and host address
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .applink import client, config, phonebook, service, texts
from .applink.client import ApplinkError, OtpFailed
from .alerts import _notify_emergency
from .deps import _patient_or_404, _reviewer_from_token, _same, family_access, get_store, require_admin
from .ratelimit import limit_writes
from .store import Store, now

router = APIRouter(tags=["applink"])

OK = {"statusCode": "S1000", "statusDetail": "Success"}
OTP_ERRORS = {"wrong": "The code is not right / কোডটি ঠিক নয়", "expired": "The code expired / কোডের মেয়াদ শেষ",
              "used": "The code was already used / কোডটি আগেই ব্যবহার হয়েছে",
              "too_many": "Too many tries; ask for a new code / নতুন কোড চান", "unknown": "Ask for a new code / নতুন কোড চান"}


def _otp_error(e: OtpFailed) -> HTTPException:
    return HTTPException(422, OTP_ERRORS.get(e.reason, OTP_ERRORS["unknown"]))


def _applink_error(e: ApplinkError) -> HTTPException:
    return HTTPException(502, f"{client.HINTS.get(e.code) or 'Applink: ' + e.detail} ({e.code})")


def _phone(raw: str) -> str:
    p = phonebook.normalise(raw)
    if not p:
        raise HTTPException(422, "A Bangladeshi mobile number is needed (01XXXXXXXXX) / বাংলাদেশি মোবাইল নম্বর দিন")
    return p


def _emergency(pid: int) -> None:
    _notify_emergency(pid, "applink_emergency")


# ---- status ---------------------------------------------------------------------------------------

@router.get("/applink/status")
def applink_status(store: Store = Depends(get_store)) -> dict:
    """Which mode the layer runs in. Never the credentials."""
    from .demo_seed import demo_patient_id
    return {"demo_patient_id": demo_patient_id(store),"mode": "live" if config.live() else "simulator", "ussd_code": config.ussd_code(),
            "sms_keyword": config.sms_keyword(), "sms_short_code": config.sms_short_code(), "family_plan": config.FAMILY_PLAN_TEXT,
            "prices": {k: config.price(k, v) for k, v in config.PRICES.items()},
            "reminder_times": config.REMINDER_TIMES, "missed_in_a_row": config.MISSED_IN_A_ROW,
            "apis": list(config.ALL_APIS),
            "api_modes": {a: client.provider(False, a) for a in config.ALL_APIS},
            "otp_via": client.otp_provider(), "ussd_enabled": config.ussd_enabled()}


# ---- Applink -> us ---------------------------------------------------------------------------------

def _from_applink(body: dict, token: str | None) -> None:
    """Applink does not sign its calls: check our application id and, when set, a secret in the URL."""
    app_id = config.env("APPLINK_APP_ID")
    if app_id and body.get("applicationId") != app_id:
        raise HTTPException(403, "Unknown application")
    expected = config.env("APPLINK_WEBHOOK_TOKEN")
    if expected and not _same(token, expected):
        raise HTTPException(403, "Bad token")


@router.post("/applink/ussd/receive", dependencies=[Depends(limit_writes)])
def ussd_receive(body: dict = Body(...), token: str | None = Query(None), store: Store = Depends(get_store)) -> dict:
    _from_applink(body, token)
    phone = phonebook.from_tel(body.get("sourceAddress"))
    session_id = str(body.get("sessionId") or "")
    if not phone or not session_id:
        return {"statusCode": "E1312", "statusDetail": "Invalid request"}
    turn = service.ussd(store, phone, session_id, str(body.get("ussdOperation") or ""), str(body.get("message") or ""),
                        _emergency)
    client.ussd_send(store, phone, session_id, turn["text"], turn["final"], turn["patient_id"],
                     sim=service.simulated(store, turn["patient_id"]))
    return OK


@router.post("/applink/sms/receive", dependencies=[Depends(limit_writes)])
def sms_receive(body: dict = Body(...), token: str | None = Query(None), store: Store = Depends(get_store)) -> dict:
    _from_applink(body, token)
    phone = phonebook.from_tel(body.get("sourceAddress"))
    if not phone:
        return {"statusCode": "E1312", "statusDetail": "Invalid request"}
    service.sms(store, phone, str(body.get("message") or ""), _emergency)
    return OK


@router.post("/applink/sms/report")
def sms_report(body: dict = Body(...), token: str | None = Query(None), store: Store = Depends(get_store)) -> dict:
    _from_applink(body, token)
    phone = phonebook.from_tel(body.get("destinationAddress"))
    store._exec("INSERT INTO applink_outbox (api, kind, provider, phone_hash, phone_masked, status, status_code, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)", ("sms/report", "delivery", "applink", phonebook.phone_hash(phone) if phone else None,
                                             phonebook.masked(phone), str(body.get("deliveryStatus") or "UNKNOWN"), None, now()))
    return OK


@router.post("/applink/subscription/notify")
def subscription_notify(body: dict = Body(...), token: str | None = Query(None), store: Store = Depends(get_store)) -> dict:
    _from_applink(body, token)
    phone = phonebook.from_tel(body.get("subscriberId"))
    if phone and body.get("status"):
        client.subscription_notified(store, phone, str(body["status"]), body.get("frequency"))
    return OK


@router.post("/applink/caas/notify")
def caas_notify(body: dict = Body(...), token: str | None = Query(None), store: Store = Depends(get_store)) -> dict:
    _from_applink(body, token)
    if body.get("externalTrxId"):
        client.caas_notified(store, str(body["externalTrxId"]), str(body.get("statusCode") or ""), body.get("internalTrxId"))
    return OK


@router.post("/applink/run-due")
def run_due(x_cron_token: str | None = Header(default=None), x_admin_token: str | None = Header(default=None),
            store: Store = Depends(get_store)) -> dict:
    cron = config.env("APPLINK_CRON_TOKEN")
    if not ((cron and _same(x_cron_token, cron)) or _same(x_admin_token, config.env("ADMIN_TOKEN") or None)):
        raise HTTPException(401, "Cron or admin token required")
    return service.run_due(store)


# ---- simulator ------------------------------------------------------------------------------------

class SimUssdIn(BaseModel):
    phone: str = Field(max_length=20)
    session_id: str = Field(min_length=4, max_length=64)
    operation: Literal["mo-init", "mo-cont"] = "mo-cont"
    message: str = Field(default="", max_length=160)


class SimSmsIn(BaseModel):
    phone: str = Field(max_length=20)
    message: str = Field(min_length=1, max_length=160)


def _sim_phone(store: Store, raw: str, key: str | None, rtoken: str | None) -> str:
    """A simulated phone may act only for the demo household, or for a household the caller can open."""
    phone = _phone(raw)
    for link in phonebook.households_for(store, phone):
        p = store.get_patient(link["patient_id"])
        if p and p.is_demo:
            continue
        try:
            family_access(link["patient_id"], key, rtoken, store)
        except HTTPException:
            raise HTTPException(404, "This number is not a simulator number") from None
    return phone


def _sim_pid(store: Store, pid: int, key: str | None, rtoken: str | None) -> int:
    family_access(pid, key, rtoken, store)
    if not service.simulated(store, pid):
        raise HTTPException(409, "This household uses live Applink")
    return pid


@router.post("/applink/sim/ussd", dependencies=[Depends(limit_writes)])
def sim_ussd(body: SimUssdIn, x_family_key: str | None = Header(default=None), x_reviewer_token: str | None = Header(default=None),
             store: Store = Depends(get_store)) -> dict:
    phone = _sim_phone(store, body.phone, x_family_key, x_reviewer_token)
    turn = service.ussd(store, phone, body.session_id, body.operation, body.message, _emergency)
    client.ussd_send(store, phone, body.session_id, turn["text"], turn["final"], turn["patient_id"], sim=True)
    return {"text": turn["text"], "final": turn["final"]}


@router.post("/applink/sim/sms", dependencies=[Depends(limit_writes)])
def sim_sms(body: SimSmsIn, x_family_key: str | None = Header(default=None), x_reviewer_token: str | None = Header(default=None),
            store: Store = Depends(get_store)) -> dict:
    phone = _sim_phone(store, body.phone, x_family_key, x_reviewer_token)
    out = service.sms(store, phone, body.message, _emergency)
    return {"reply": out["reply"], "action": out["action"]}


@router.get("/applink/sim/inbox")
def sim_inbox(phone: str = Query(max_length=20), x_family_key: str | None = Header(default=None),
              x_reviewer_token: str | None = Header(default=None), store: Store = Depends(get_store)) -> list[dict]:
    """What this simulated handset received: SMS and one-time codes (USSD screens come back in-line)."""
    p = _sim_phone(store, phone, x_family_key, x_reviewer_token)
    return [m for m in client.outbox(store, phone=p, limit=60) if m["api"] in ("sms/send", "otp/request", "caas/direct/debit")
            and m["body"]]


@router.get("/applink/sim/log")
def sim_log(pid: int, x_family_key: str | None = Header(default=None), x_reviewer_token: str | None = Header(default=None),
            store: Store = Depends(get_store)) -> list[dict]:
    """The Applink API calls made for this household (no message bodies): what a judge wants to see."""
    family_access(pid, x_family_key, x_reviewer_token, store)
    return [{k: v for k, v in m.items() if k != "body"} for m in client.outbox(store, pid=pid, limit=40)]


class SimRemindIn(BaseModel):
    pid: int
    slot: Literal["morning", "noon", "night"]


@router.post("/applink/sim/remind", dependencies=[Depends(limit_writes)])
def sim_remind(body: SimRemindIn, x_family_key: str | None = Header(default=None),
               x_reviewer_token: str | None = Header(default=None), store: Store = Depends(get_store)) -> dict:
    """'It is now 8 a.m.': sends today's reminder for that time (the clock is simulated, nothing else is)."""
    pid = _sim_pid(store, body.pid, x_family_key, x_reviewer_token)
    day = service.checks.dhaka_now().date().isoformat()
    store._exec("DELETE FROM applink_reminders WHERE patient_id = ? AND day = ? AND slot = ?", (pid, day, body.slot))
    return {"sent": service.send_reminder(store, pid, body.slot, day)}


@router.post("/applink/sim/later", dependencies=[Depends(limit_writes)])
def sim_later(pid: int = Body(embed=True), x_family_key: str | None = Header(default=None),
              x_reviewer_token: str | None = Header(default=None), store: Store = Depends(get_store)) -> dict:
    """'Three hours later': open reminders count as no reply, then the missed-dose check runs."""
    _sim_pid(store, pid, x_family_key, x_reviewer_token)
    n = service.mark_no_reply(store, pid, service.checks.dhaka_now() + timedelta(days=1))
    return {"no_reply": n, "caregiver_alerted": service.check_missed(store, pid)}


@router.post("/applink/sim/reset", dependencies=[Depends(limit_writes)])
def sim_reset(pid: int = Body(embed=True), store: Store = Depends(get_store)) -> dict:
    p = _patient_or_404(store, pid)
    if not p.is_demo:
        raise HTTPException(403, "Only the demo household can be reset")
    for sql in ("DELETE FROM applink_reminders WHERE patient_id = ?", "DELETE FROM dose_events WHERE patient_id = ?",
                "DELETE FROM applink_ussd_sessions WHERE patient_id = ?"):
        store._exec(sql, (pid,))
    service.seed_demo_links(store, pid)
    return {"ok": True}


# ---- family app: numbers, Family Plan, payments ------------------------------------------------------

def _view(store: Store, pid: int) -> dict:
    subs = client.subscription_rows(store, pid)
    phones = phonebook.phones(store, pid, include_pending=True)
    by_hash = {s["phone_hash"]: s["status"] for s in subs}
    return {
        "mode": "simulator" if service.simulated(store, pid) else "live",
        "ussd_code": config.ussd_code(), "ussd_enabled": config.ussd_enabled(), "sms_keyword": config.sms_keyword(),
        "sms_short_code": config.sms_short_code(),
        "phones": [{**phonebook.public(p), "plan": by_hash.get(p["phone_hash"])} for p in phones],
        "plan_active": client.plan_active(store, pid),
        "family_plan": config.FAMILY_PLAN_TEXT,
        "prices": {k: config.price(k, v) for k, v in config.PRICES.items()},
        "payments": [client.public_payment(p) for p in client.payments(store, pid)],
    }


@router.get("/patients/{pid}/applink", dependencies=[Depends(family_access)])
def family_applink(pid: int, store: Store = Depends(get_store)) -> dict:
    _patient_or_404(store, pid)
    return _view(store, pid)


class PhoneStartIn(BaseModel):
    phone: str = Field(max_length=20)
    role: Literal["elder", "caregiver"]
    label: str | None = Field(default=None, max_length=60)
    consent: Literal[True]  # the person adding the number confirms the number's owner agreed


@router.post("/patients/{pid}/applink/phones/start", dependencies=[Depends(family_access), Depends(limit_writes)])
def phone_start(pid: int, body: PhoneStartIn, store: Store = Depends(get_store)) -> dict:
    """Step 1: a one-time code to the number being added (proves it is that person's phone)."""
    _patient_or_404(store, pid)
    phone = _phone(body.phone)
    if len(phonebook.phones(store, pid, include_pending=True)) >= 6:
        raise HTTPException(422, "At most 6 numbers per household")
    try:
        otp = client.otp_request(store, phone, "link", pid, {"role": body.role, "label": (body.label or "").strip() or None},
                                 sim=service.simulated(store, pid))
    except ApplinkError as e:
        raise _applink_error(e) from None
    return {**otp, "step": "verify_number"}


class OtpIn(BaseModel):
    reference: str = Field(min_length=8, max_length=64)
    otp: str = Field(min_length=4, max_length=8)


@router.post("/patients/{pid}/applink/phones/verify", dependencies=[Depends(family_access), Depends(limit_writes)])
def phone_verify(pid: int, body: OtpIn, store: Store = Depends(get_store)) -> dict:
    """Step 2. An older person's number is linked. A caregiver's number then needs the older person's consent:
    a second code goes to the older person's phone (step 3, same endpoint)."""
    _patient_or_404(store, pid)
    rows = store._all("SELECT purpose, patient_id FROM applink_otps WHERE reference = ?", (body.reference,))
    if not rows or rows[0]["patient_id"] != pid or rows[0]["purpose"] not in ("link", "consent"):
        raise _otp_error(OtpFailed("unknown"))
    try:
        row = client.otp_verify(store, body.reference, body.otp)
    except OtpFailed as e:
        raise _otp_error(e) from None
    data = row["payload"]
    sim = service.simulated(store, pid)
    if row["purpose"] == "consent":
        cg = phonebook.decrypt(data["caregiver_enc"])
        phonebook.link(store, pid, cg, "caregiver", data.get("label"), "elder OTP consent")  # type: ignore[arg-type]
        store.log_activity(pid, "caregiver_linked", 1)
        return {"step": "done", **_view(store, pid)}
    phone = row["phone"]
    elders = phonebook.phones(store, pid, role="elder")
    if data["role"] == "caregiver" and elders:
        elder_phone = phonebook.decrypt(elders[0]["phone_enc"])
        phonebook.link(store, pid, phone, "caregiver", data.get("label"), "number verified; waiting for elder consent",
                       status="pending_consent")
        client.send_sms(store, elder_phone, texts.caregiver_consent(data.get("label")), "consent", pid=pid, sim=sim)  # type: ignore[arg-type]
        try:
            otp = client.otp_request(store, elder_phone, "consent", pid,  # type: ignore[arg-type]
                                     {"caregiver_enc": phonebook.encrypt(phone), "label": data.get("label")}, sim=sim)
        except ApplinkError as e:
            raise _applink_error(e) from None
        return {**otp, "step": "elder_consent"}
    phonebook.link(store, pid, phone, data["role"], data.get("label"),
                   "number verified by OTP" if data["role"] == "elder" else "number verified; family recorded consent")
    store.log_activity(pid, f"{data['role']}_linked", 1)
    return {"step": "done", **_view(store, pid)}


class PhonePrefsIn(BaseModel):
    sms_reminders: bool | None = None


@router.patch("/patients/{pid}/applink/phones/{phone_id}", dependencies=[Depends(family_access), Depends(limit_writes)])
def phone_prefs(pid: int, phone_id: int, body: PhonePrefsIn, store: Store = Depends(get_store)) -> dict:
    if phonebook.set_prefs(store, pid, phone_id, sms_reminders=body.sms_reminders) is None:
        raise HTTPException(404, "Number not found")
    return _view(store, pid)


class DetailIn(BaseModel):
    on: bool
    reference: str | None = Field(default=None, max_length=64)
    otp: str | None = Field(default=None, max_length=8)


@router.post("/patients/{pid}/applink/phones/{phone_id}/detail", dependencies=[Depends(family_access), Depends(limit_writes)])
def phone_detail(pid: int, phone_id: int, body: DetailIn, store: Store = Depends(get_store)) -> dict:
    """Medicine names in reminders, only on the older person's own number and only with a code from that phone."""
    p = phonebook.get_phone(store, phone_id)
    if not p or p["patient_id"] != pid:
        raise HTTPException(404, "Number not found")
    if not body.on:
        phonebook.set_prefs(store, pid, phone_id, sms_detail=False)
        return {"step": "done", **_view(store, pid)}
    if p["role"] != "elder":
        raise HTTPException(422, "Medicine names go only to the older person's own number")
    if not body.reference:
        phone = phonebook.decrypt(p["phone_enc"])
        try:
            return {**client.otp_request(store, phone, "detail", pid, {"phone_id": phone_id},  # type: ignore[arg-type]
                                         sim=service.simulated(store, pid)), "step": "verify_number"}
        except ApplinkError as e:
            raise _applink_error(e) from None
    try:
        row = client.otp_verify(store, body.reference, body.otp or "", purpose="detail")
    except OtpFailed as e:
        raise _otp_error(e) from None
    if row["patient_id"] != pid or row["payload"].get("phone_id") != phone_id:
        raise _otp_error(OtpFailed("unknown"))
    phonebook.set_prefs(store, pid, phone_id, sms_detail=True)
    return {"step": "done", **_view(store, pid)}


@router.delete("/patients/{pid}/applink/phones/{phone_id}", status_code=204,
               dependencies=[Depends(family_access), Depends(limit_writes)])
def phone_delete(pid: int, phone_id: int, store: Store = Depends(get_store)) -> None:
    if not phonebook.unlink(store, pid, phone_id):
        raise HTTPException(404, "Number not found")


class PlanIn(BaseModel):
    phone_id: int
    on: bool


@router.post("/patients/{pid}/applink/plan", dependencies=[Depends(family_access), Depends(limit_writes)])
def family_plan(pid: int, body: PlanIn, store: Store = Depends(get_store)) -> dict:
    """The Family Plan is an Applink subscription on one linked number (usually the caregiver who pays)."""
    p = phonebook.get_phone(store, body.phone_id)
    if not p or p["patient_id"] != pid or p["status"] != "active":
        raise HTTPException(404, "Number not found")
    try:
        client.subscribe(store, phonebook.decrypt(p["phone_enc"]), pid, body.on, sim=service.simulated(store, pid))  # type: ignore[arg-type]
    except ApplinkError as e:
        raise _applink_error(e) from None
    store.log_activity(pid, "plan_on" if body.on else "plan_off", 1)
    return _view(store, pid)


@router.post("/patients/{pid}/applink/plan/refresh", dependencies=[Depends(family_access), Depends(limit_writes)])
def family_plan_refresh(pid: int, store: Store = Depends(get_store)) -> dict:
    """Asks Applink again for each number's plan status, in case its notification never reached us."""
    if not service.simulated(store, pid) and client.provider(False, "subscription") == "applink":
        known = {r["phone_hash"] for r in client.subscription_rows(store, pid)}
        for p in (p for p in phonebook.phones(store, pid) if p["phone_hash"] in known):
            try:
                client.subscription_lookup(store, phonebook.decrypt(p["phone_enc"]), pid)  # type: ignore[arg-type]
            except ApplinkError as e:
                raise _applink_error(e) from None
    return _view(store, pid)


class PaymentIn(BaseModel):
    purpose: Literal["review", "passport_card"]
    phone_id: int


@router.post("/patients/{pid}/applink/payments", status_code=201, dependencies=[Depends(family_access), Depends(limit_writes)])
def payment_start(pid: int, body: PaymentIn, store: Store = Depends(get_store)) -> dict:
    """CaaS: a pharmacist review of a new prescription, or a printed passport card, charged to mobile balance."""
    p = phonebook.get_phone(store, body.phone_id)
    if not p or p["patient_id"] != pid or p["status"] != "active":
        raise HTTPException(404, "Number not found")
    amount = config.price(body.purpose, config.PRICES[body.purpose])
    try:
        pay = client.caas_debit(store, pid, phonebook.decrypt(p["phone_enc"]), body.purpose, amount,  # type: ignore[arg-type]
                                sim=service.simulated(store, pid))
    except ApplinkError as e:
        raise _applink_error(e) from None
    return client.public_payment(pay)


class PayVerifyIn(BaseModel):
    otp: str = Field(min_length=4, max_length=8)


@router.post("/patients/{pid}/applink/payments/{pay_id}/verify", dependencies=[Depends(family_access), Depends(limit_writes)])
def payment_verify(pid: int, pay_id: int, body: PayVerifyIn, store: Store = Depends(get_store)) -> dict:
    pay = client.get_payment(store, pay_id)
    if not pay or pay["patient_id"] != pid:
        raise HTTPException(404, "Payment not found")
    try:
        pay = client.caas_verify(store, pay, body.otp)
    except OtpFailed as e:
        raise _otp_error(e) from None
    if pay["status"] == "paid":
        store.log_activity(pid, f"paid_{pay['purpose']}", 1)
    return client.public_payment(pay)


# ---- phone-number login and link recovery ----------------------------------------------------------

class LoginStartIn(BaseModel):
    phone: str = Field(max_length=20)


@router.post("/auth/otp/request", dependencies=[Depends(limit_writes)])
def login_request(body: LoginStartIn, store: Store = Depends(get_store)) -> dict:
    """The same answer for every number, so this cannot be used to learn which numbers use the service."""
    phone = _phone(body.phone)
    links = phonebook.households_for(store, phone)
    if not links:
        return {"reference": secrets.token_urlsafe(12), "phone": phonebook.masked(phone),
                "simulated": client.otp_provider() == "simulator", "provider": client.otp_provider()}
    pid = links[0]["patient_id"]
    try:
        return client.otp_request(store, phone, "login", pid, sim=service.simulated(store, pid))
    except ApplinkError as e:
        raise _applink_error(e) from None


@router.post("/auth/otp/verify", dependencies=[Depends(limit_writes)])
def login_verify(body: OtpIn, store: Store = Depends(get_store)) -> dict:
    """A verified number opens every household it is linked to (a caregiver may care for two parents)."""
    try:
        row = client.otp_verify(store, body.reference, body.otp, purpose="login")
    except OtpFailed as e:
        raise _otp_error(e) from None
    out = []
    for link in phonebook.households_for(store, row["phone"]):
        p = store.get_patient(link["patient_id"])
        if p:
            out.append({"patient_id": p.id, "name": p.name, "name_bn": p.name_bn, "role": link["role"],
                        "family_key": store.family_key(p.id), "is_demo": p.is_demo})
            store.log_activity(p.id, "otp_login", 1)
    return {"households": out}


# ---- pharmacist 2-step login --------------------------------------------------------------------

SESSION_HOURS = 12


def reviewer_phone(store: Store, rid: int) -> dict | None:
    rows = store._all("SELECT * FROM applink_reviewer_phones WHERE reviewer_id = ?", (rid,))
    return rows[0] if rows else None


def otp_required(store: Store, rid: int) -> bool:
    """With REVIEWER_OTP=1 a personal login that has a phone on file needs a code each session."""
    return config.env("REVIEWER_OTP").lower() in ("1", "true", "yes") and reviewer_phone(store, rid) is not None


def session_reviewer(store: Store, token: str):
    h = hashlib.sha256(token.encode()).hexdigest()
    rows = store._all("SELECT reviewer_id, expires_at FROM applink_reviewer_sessions WHERE token_hash = ?", (h,))
    if not rows or datetime.fromisoformat(rows[0]["expires_at"]) < datetime.now(timezone.utc):
        return None
    rev = store.get_reviewer(rows[0]["reviewer_id"])
    return rev if rev and not rev.revoked_at else None


class ReviewerPhoneIn(BaseModel):
    phone: str | None = Field(default=None, max_length=20)


@router.put("/admin/reviewers/{rid}/phone", dependencies=[Depends(require_admin)])
def set_reviewer_phone(rid: int, body: ReviewerPhoneIn, store: Store = Depends(get_store)) -> dict:
    if store.get_reviewer(rid) is None:
        raise HTTPException(404, "Reviewer not found")
    if not body.phone:
        store._exec("DELETE FROM applink_reviewer_phones WHERE reviewer_id = ?", (rid,))
        return {"phone": None}
    phone = _phone(body.phone)
    store._exec("INSERT INTO applink_reviewer_phones (reviewer_id, phone_hash, phone_enc, phone_masked, updated_at) "
                "VALUES (?,?,?,?,?) ON CONFLICT (reviewer_id) DO UPDATE SET phone_hash = excluded.phone_hash, "
                "phone_enc = excluded.phone_enc, phone_masked = excluded.phone_masked, updated_at = excluded.updated_at",
                (rid, phonebook.phone_hash(phone), phonebook.encrypt(phone), phonebook.masked(phone), now()))
    return {"phone": phonebook.masked(phone)}


@router.post("/reviewer/otp/request", dependencies=[Depends(limit_writes)])
def reviewer_otp_request(x_reviewer_token: str | None = Header(default=None), store: Store = Depends(get_store)) -> dict:
    rev = store.reviewer_by_token(x_reviewer_token) if x_reviewer_token else None
    if rev is None:
        raise HTTPException(401, "Reviewer login required")
    ph = reviewer_phone(store, rev.id)
    if ph is None:
        return {"required": False}
    try:
        otp = client.otp_request(store, phonebook.decrypt(ph["phone_enc"]), "reviewer", None, {"rid": rev.id})  # type: ignore[arg-type]
    except ApplinkError as e:
        raise _applink_error(e) from None
    return {"required": True, **otp}


@router.post("/reviewer/otp/verify", dependencies=[Depends(limit_writes)])
def reviewer_otp_verify(body: OtpIn, x_reviewer_token: str | None = Header(default=None),
                        store: Store = Depends(get_store)) -> dict:
    """Returns a session token valid for 12 hours; the frontend uses it in place of the personal token."""
    rev = store.reviewer_by_token(x_reviewer_token) if x_reviewer_token else None
    if rev is None:
        raise HTTPException(401, "Reviewer login required")
    try:
        row = client.otp_verify(store, body.reference, body.otp, purpose="reviewer")
    except OtpFailed as e:
        raise _otp_error(e) from None
    if row["payload"].get("rid") != rev.id:
        raise _otp_error(OtpFailed("unknown"))
    token = "rs_" + secrets.token_urlsafe(24)
    expires = (datetime.now(timezone.utc) + timedelta(hours=SESSION_HOURS)).isoformat(timespec="seconds")
    store._exec("INSERT INTO applink_reviewer_sessions (token_hash, reviewer_id, expires_at, created_at) VALUES (?,?,?,?)",
                (hashlib.sha256(token.encode()).hexdigest(), rev.id, expires, now()))
    return {"session_token": token, "expires_at": expires}


__all__ = ["router", "otp_required", "session_reviewer", "_reviewer_from_token", "Request"]


IP_ECHO = "https://api.ipify.org"


@router.get("/applink/outbound-ip", dependencies=[Depends(require_admin)])
def outbound_ip(tries: int = Query(default=12, ge=1, le=30)) -> dict:
    """The public IPs this server's outgoing requests come from, for the host address Applink asks for when
    the app is created. A host can use a few outgoing IPs, so ask several times and list each one seen."""
    import httpx

    seen: set[str] = set()
    for _ in range(tries):
        try:
            r = httpx.get(IP_ECHO, timeout=5)
            if r.status_code == 200 and r.text.strip():
                seen.add(r.text.strip())
        except httpx.HTTPError:
            continue
    if not seen:
        raise HTTPException(502, "Could not reach the IP echo service")
    return {"ips": sorted(seen), "tries": tries}


@router.get("/applink/smoke", dependencies=[Depends(require_admin)])
def smoke() -> dict:
    """First check once Applink credentials are set: a read-only call that sends and charges nothing.
    ok=false with E1313 means a wrong id or password; E1303 means the host address on Applink is not this server."""
    return {**client.smoke(), "live_apis": sorted(config.live_apis())}
