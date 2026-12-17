"""Applink API calls (https://dev.applink.com.bd/docs), with a simulator behind the same functions.

Live: POST https://api.applink.com.bd/<api> with applicationId and password in the JSON body; read
`statusCode` (S1000 success, P1003 "OTP sent" for a CaaS debit), never the HTTP status.
Simulator: nothing leaves the server; the message is written to applink_outbox for the /phone demo page.
The invented demo household is ALWAYS simulated, so a demo can never text a real number.

Every call is logged in applink_outbox (api, kind, masked number, status). In live mode the message body is
not kept; in the simulator it is, because showing it is the simulator's whole job.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
from datetime import datetime, timedelta, timezone

import httpx

from ..store import Store, now
from . import config, phonebook

log = logging.getLogger("oushodh.applink")

SUCCESS = "S1000"
OTP_SENT = "P1003"
ALREADY_SUBSCRIBED = "E1351"
NETWORK = "E_NETWORK"  # no answer from Applink: the outcome is unknown, never "failed"

# What an Applink error means for the person in front of the screen (English / Bangla).
HINTS = {
    "E1343": "This number is not on Applink's test list yet / এই নম্বর এখনো অ্যাপলিংকের টেস্ট তালিকায় নেই",
    "E1326": "Not enough mobile balance / মোবাইলে যথেষ্ট ব্যালান্স নেই",
    "E1351": "This number already has the Family Plan / এই নম্বরে ফ্যামিলি প্ল্যান আগেই চালু",
    "E1850": "The code is not right / কোডটি ঠিক নয়",
    "E1851": "The code expired / কোডের মেয়াদ শেষ",
    "E1318": "Banglalink is busy; try again in a minute / একটু পরে আবার চেষ্টা করুন",
    "E1319": "Today's message limit is reached / আজকের সীমা শেষ",
    "E1603": "Banglalink had a temporary problem; try again / একটু পরে আবার চেষ্টা করুন",
    NETWORK: "Banglalink did not answer; try again / একটু পরে আবার চেষ্টা করুন",
}
# Errors in our own setup, for the admin smoke check. A family never sees these words.
SETUP_HINTS = {
    "E1301": "The app is not allowed for this operator",
    "E1303": "This server's IP is not the host address registered on Applink",
    "E1309": "This API is not provisioned for the app",
    "E1313": "Wrong APPLINK_APP_ID or APPLINK_PASSWORD",
    "E1315": "Wrong URL (check APPLINK_BASE_URL)",
    "E1328": "The app is not active yet (waiting for approval)",
    "E1331": "The app is not active yet (waiting for approval)",
}


def hint(code: str) -> str | None:
    return HINTS.get(code) or SETUP_HINTS.get(code)


class ApplinkError(RuntimeError):
    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code, self.detail = code, detail


def provider(sim: bool | None = None, api: str | None = None) -> str:
    """"applink" for a real call; "simulator" for the demo household, without credentials, or for an API
    our Applink app is not provisioned for (see config.live_apis)."""
    if sim or not config.live() or (api and not config.api_live(api)):
        return "simulator"
    return "applink"


def otp_provider() -> str:
    """How a login code would go out right now (also the answer for numbers we do not know)."""
    if provider(False, "otp") == "applink":
        return "applink"
    return "applink-sms" if provider(False, "sms") == "applink" else "simulator"


def _post(path: str, body: dict) -> dict:
    payload = {"applicationId": config.env("APPLINK_APP_ID"), "password": config.env("APPLINK_PASSWORD"), **body}
    try:
        r = httpx.post(f"{config.base_url()}{path}", json=payload, timeout=15,
                       headers={"Content-Type": "application/json;charset=utf-8", "Accept": "application/json"})
        data = r.json()
    except (httpx.HTTPError, ValueError) as e:
        log.warning("applink %s failed: %s", path, type(e).__name__)  # never the number or the body
        raise ApplinkError(NETWORK, "Applink could not be reached") from None
    return data if isinstance(data, dict) else {"statusCode": "E_BAD_REPLY", "statusDetail": "Unexpected reply"}


def _ok(data: dict, *accept: str) -> dict:
    code = str(data.get("statusCode") or "")
    if code not in (accept or (SUCCESS,)):
        raise ApplinkError(code or "E_UNKNOWN", str(data.get("statusDetail") or "Applink refused the request"))
    return data


def _log(store: Store, api: str, kind: str, prov: str, phone: str | None, body: str | None, status: str,
         code: str | None = None, pid: int | None = None) -> int:
    return store._insert(
        "INSERT INTO applink_outbox (api, kind, provider, phone_hash, phone_masked, patient_id, body, status, status_code, "
        "created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (api, kind, prov, phonebook.phone_hash(phone) if phone else None, phonebook.masked(phone) if phone else None,
         pid, body if prov == "simulator" else None, status, code, now()))


# ---- SMS ------------------------------------------------------------------------------------------

def send_sms(store: Store, phone: str, message: str, kind: str, pid: int | None = None, sim: bool = False) -> dict:
    prov = provider(sim, "sms")
    if prov == "simulator":
        _log(store, "sms/send", kind, prov, phone, message, "sent", SUCCESS, pid)
        return {"provider": prov, "statusCode": SUCCESS}
    try:
        data = _ok(_post("/sms/send", {"version": "1.0", "message": message, "destinationAddresses": [phonebook.tel(phone)],
                                       "deliveryStatusRequest": "1"}))
        _log(store, "sms/send", kind, prov, phone, None, "sent", data.get("statusCode"), pid)
        return {"provider": prov, "statusCode": data.get("statusCode"), "requestId": data.get("requestId")}
    except ApplinkError as e:
        _log(store, "sms/send", kind, prov, phone, None, "failed", e.code, pid)
        return {"provider": prov, "statusCode": e.code, "error": e.detail}


# ---- USSD -----------------------------------------------------------------------------------------

def ussd_send(store: Store, phone: str, session_id: str, message: str, final: bool, pid: int | None = None,
              sim: bool = False) -> dict:
    """The reply to a subscriber's USSD step: mt-cont keeps the menu open, mt-fin closes it."""
    prov = provider(sim, "ussd")
    op = "mt-fin" if final else "mt-cont"
    if prov == "simulator":
        _log(store, "ussd/send", op, prov, phone, message, "sent", SUCCESS, pid)
        return {"provider": prov, "statusCode": SUCCESS}
    try:
        data = _ok(_post("/ussd/send", {"version": "1.0", "message": message, "sessionId": session_id,
                                        "ussdOperation": op, "destinationAddress": phonebook.tel(phone), "encoding": "440"}))
        _log(store, "ussd/send", op, prov, phone, None, "sent", data.get("statusCode"), pid)
        return {"provider": prov, "statusCode": data.get("statusCode")}
    except ApplinkError as e:
        _log(store, "ussd/send", op, prov, phone, None, "failed", e.code, pid)
        return {"provider": prov, "statusCode": e.code, "error": e.detail}


# ---- OTP ------------------------------------------------------------------------------------------

def _code_hash(reference: str, code: str) -> str:
    return hmac.new(reference.encode(), code.strip().encode(), hashlib.sha256).hexdigest()


def otp_request(store: Store, phone: str, purpose: str, pid: int | None = None, payload: dict | None = None,
                sim: bool = False) -> dict:
    """Sends a one-time code to `phone`. Returns our own reference (never Applink's, never the code).

    Three ways, same result: the Applink OTP API when it is provisioned; otherwise, with live SMS, our own code
    in a plain SMS (provider "applink-sms"); otherwise the simulator. Our own codes are kept only as a hash."""
    prov = provider(sim, "otp")
    reference = secrets.token_urlsafe(12)
    data = dict(payload or {})
    code_hash = None
    if prov == "simulator":
        code = f"{secrets.randbelow(1_000_000):06d}"
        code_hash = _code_hash(reference, code)
        text = f"OushodhSathi code: {code}. Kauke ei code diben na. 5 minute er moddhe likhun."
        if not sim and provider(False, "sms") == "applink":
            sent = send_sms(store, phone, text, f"otp:{purpose}", pid)
            if sent.get("error"):
                raise ApplinkError(str(sent["statusCode"]), str(sent["error"]))
            prov = "applink-sms"
        else:
            _log(store, "otp/request", purpose, prov, phone, text, "sent", SUCCESS, pid)
    else:
        try:
            res = _ok(_post("/otp/request", {"subscriberId": phonebook.tel(phone), "applicationHash": "OushodhSathi",
                                             "applicationMetaData": {"client": "WEBAPP", "device": "web", "os": "web",
                                                                     "appCode": "https://oushodhsathi"}}))
        except ApplinkError as e:
            _log(store, "otp/request", purpose, prov, phone, None, "failed", e.code, pid)
            raise
        data["provider_ref"] = res.get("referenceNo")
        _log(store, "otp/request", purpose, prov, phone, None, "sent", res.get("statusCode"), pid)
    expires = (datetime.now(timezone.utc) + timedelta(minutes=config.OTP_TTL_MINUTES)).isoformat(timespec="seconds")
    store._exec(
        "INSERT INTO applink_otps (reference, provider, purpose, phone_hash, phone_enc, patient_id, payload, code_hash, "
        "expires_at, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (reference, prov, purpose, phonebook.phone_hash(phone), phonebook.encrypt(phone), pid,
         json.dumps(data, ensure_ascii=False), code_hash, expires, now()))
    return {"reference": reference, "provider": prov, "phone": phonebook.masked(phone), "expires_at": expires,
            "simulated": prov == "simulator"}


class OtpFailed(ValueError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason  # wrong | expired | used | too_many | unknown


def otp_verify(store: Store, reference: str, code: str, purpose: str | None = None) -> dict:
    """Checks a code once. Returns the OTP row (with `phone` decrypted and `payload` parsed) on success."""
    rows = store._all("SELECT * FROM applink_otps WHERE reference = ?", (reference,))
    if not rows or (purpose and rows[0]["purpose"] != purpose):
        raise OtpFailed("unknown")
    row = rows[0]
    if row["used_at"]:
        raise OtpFailed("used")
    if datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc):
        raise OtpFailed("expired")
    if row["attempts"] >= config.OTP_MAX_ATTEMPTS:
        raise OtpFailed("too_many")
    store._exec("UPDATE applink_otps SET attempts = attempts + 1 WHERE id = ?", (row["id"],))
    payload = json.loads(row["payload"] or "{}")
    if row["code_hash"]:  # our own code (simulator, or sent as a plain SMS)
        ok = hmac.compare_digest(row["code_hash"], _code_hash(reference, code))
    else:
        try:
            _ok(_post("/otp/verify", {"referenceNo": payload.get("provider_ref"), "otp": code.strip()}))
            ok = True
        except ApplinkError as e:
            if e.code == "E1851":
                raise OtpFailed("expired") from None
            ok = False
    if not ok:
        raise OtpFailed("wrong")
    store._exec("UPDATE applink_otps SET used_at = ? WHERE id = ?", (now(), row["id"]))
    return {**row, "payload": payload, "phone": phonebook.decrypt(row["phone_enc"])}


# ---- Subscription (the Family Plan) ------------------------------------------------------------------

def _set_subscription(store: Store, phone: str, pid: int | None, status: str, prov: str, frequency: str | None) -> None:
    store._exec(
        "INSERT INTO applink_subscriptions (phone_hash, patient_id, status, frequency, provider, updated_at) "
        "VALUES (?,?,?,?,?,?) ON CONFLICT (phone_hash) DO UPDATE SET patient_id = COALESCE(excluded.patient_id, "
        "applink_subscriptions.patient_id), status = excluded.status, frequency = COALESCE(excluded.frequency, "
        "applink_subscriptions.frequency), provider = excluded.provider, updated_at = excluded.updated_at",
        (phonebook.phone_hash(phone), pid, status, frequency, prov, now()))


def subscribe(store: Store, phone: str, pid: int, on: bool, sim: bool = False) -> dict:
    """Applink asks the subscriber to confirm and charges through the operator; its notification
    (POST /applink/subscription/notify) then sets REGISTERED. The simulator registers at once."""
    prov = provider(sim, "subscription")
    if prov == "simulator":
        status = "REGISTERED" if on else "UNREGISTERED"
        _set_subscription(store, phone, pid, status, prov, "daily")
        _log(store, "subscription/send", "subscribe" if on else "unsubscribe", prov, phone, None, "sent", SUCCESS, pid)
        return {"status": status, "provider": prov}
    try:
        data = _ok(_post("/subscription/send", {"subscriberId": phonebook.tel(phone), "action": "1" if on else "0"}))
    except ApplinkError as e:
        if on and e.code == ALREADY_SUBSCRIBED:  # already on the plan: that is what was asked for
            _set_subscription(store, phone, pid, "REGISTERED", prov, None)
            _log(store, "subscription/send", "subscribe", prov, phone, None, "sent", e.code, pid)
            return {"status": "REGISTERED", "provider": prov}
        _log(store, "subscription/send", "subscribe" if on else "unsubscribe", prov, phone, None, "failed", e.code, pid)
        raise
    status = str(data.get("subscriptionStatus") or ("REG_PENDING" if on else "UNREGISTERED"))
    _set_subscription(store, phone, pid, status, prov, None)
    _log(store, "subscription/send", "subscribe" if on else "unsubscribe", prov, phone, None, "sent", data.get("statusCode"), pid)
    return {"status": status, "provider": prov}


def subscription_notified(store: Store, phone: str, status: str, frequency: str | None) -> None:
    _set_subscription(store, phone, None, status.upper(), "applink", frequency)


def subscription_lookup(store: Store, phone: str, pid: int) -> str | None:
    """Asks Applink for one number's plan status (getSubscriberChargingInfo) and stores it, in case a
    notification was missed. Returns the status, or None when Applink did not say."""
    data = _ok(_post("/subscription/getSubscriberChargingInfo", {"subscriberIds": [phonebook.tel(phone)]}))
    # Live Applink answers "subscriberInfo"; the published spec says "destinationResponses".
    rows = data.get("subscriberInfo") or data.get("destinationResponses") or data.get("subscriberChargingInfo") or []
    for r in rows if isinstance(rows, list) else []:
        status = str((r or {}).get("subscriptionStatus") or "").upper()
        if status:
            _set_subscription(store, phone, pid, status, "applink", None)
            return status
    return None


def smoke() -> dict:
    """The admin's first check once credentials are set: subscription/query-base needs no number and charges
    nothing. E1313 = wrong id or password, E1303 = this server's IP is not the registered host address."""
    if not config.live():
        return {"ok": False, "statusCode": None, "hint": "No APPLINK_APP_ID / APPLINK_PASSWORD (simulator)"}
    try:
        data = _ok(_post("/subscription/query-base", {}))
    except ApplinkError as e:
        return {"ok": False, "statusCode": e.code, "hint": hint(e.code) or e.detail}
    return {"ok": True, "statusCode": data.get("statusCode"), "base_size": data.get("baseSize")}


def subscription_rows(store: Store, pid: int) -> list[dict]:
    return store._all("SELECT * FROM applink_subscriptions WHERE patient_id = ?", (pid,))


def plan_active(store: Store, pid: int) -> bool:
    return any(r["status"] == "REGISTERED" for r in subscription_rows(store, pid))


# ---- CaaS (charging as a service) -------------------------------------------------------------------

def caas_debit(store: Store, pid: int, phone: str, purpose: str, amount: str, sim: bool = False) -> dict:
    """Starts an OTP-authorised charge to the subscriber's mobile balance."""
    prov = provider(sim, "caas")
    ext = f"OS{pid}-{secrets.token_hex(6)}"
    ts = now()
    ref = None
    status = "otp_sent"
    if prov == "simulator":
        ref = secrets.token_urlsafe(10)
        code = f"{secrets.randbelow(1_000_000):06d}"
        store._exec("INSERT INTO cache (key, value, created_at) VALUES (?,?,?)",
                    (f"caas-sim:{ref}", _code_hash(ref, code), ts))
        _log(store, "caas/direct/debit", purpose, prov, phone,
             f"OushodhSathi: {amount} taka katar jonno code: {code}. Rajji na hole kauke diben na.", "otp_sent", OTP_SENT, pid)
    else:
        try:
            data = _ok(_post("/caas/direct/debit", {"externalTrxId": ext, "amount": amount, "paymentInstrumentName": "Mobile Account",
                                                    "subscriberId": phonebook.tel(phone), "Currency": "BDT"}), OTP_SENT, SUCCESS)
        except ApplinkError as e:
            _log(store, "caas/direct/debit", purpose, prov, phone, None, "failed", e.code, pid)
            raise
        ref = data.get("requestCorrelator")
        if data.get("statusCode") == SUCCESS:
            status = "paid"
        _log(store, "caas/direct/debit", purpose, prov, phone, None, status, data.get("statusCode"), pid)
    pay_id = store._insert(
        "INSERT INTO applink_payments (patient_id, purpose, amount, external_trx_id, reference_no, provider, phone_hash, "
        "phone_enc, status, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (pid, purpose, amount, ext, ref, prov, phonebook.phone_hash(phone), phonebook.encrypt(phone), status, ts, ts))
    return get_payment(store, pay_id)  # type: ignore[return-value]


def caas_verify(store: Store, payment: dict, code: str) -> dict:
    if payment["status"] != "otp_sent":
        return payment
    phone = phonebook.decrypt(payment["phone_enc"])
    if payment["provider"] == "simulator":
        expected = store.cache_get(f"caas-sim:{payment['reference_no']}")
        ok = bool(expected) and hmac.compare_digest(expected, _code_hash(payment["reference_no"], code.strip()))
        if not ok:
            raise OtpFailed("wrong")
        _log(store, "caas/otp/verify", payment["purpose"], "simulator", phone, None, "paid", SUCCESS, payment["patient_id"])
    else:
        try:
            data = _ok(_post("/caas/otp/verify", {"referenceNo": payment["reference_no"], "otp": code.strip(),
                                                  "sourceAddress": phonebook.tel(phone or "")}))
        except ApplinkError as e:
            if e.code == NETWORK:  # the charge may have gone through: wait for Applink's notification, never re-ask
                store._exec("UPDATE applink_payments SET status = 'checking', updated_at = ? WHERE id = ?", (now(), payment["id"]))
                _log(store, "caas/otp/verify", payment["purpose"], "applink", phone, None, "checking", e.code, payment["patient_id"])
                return get_payment(store, payment["id"])  # type: ignore[return-value]
            _log(store, "caas/otp/verify", payment["purpose"], "applink", phone, None, "failed", e.code, payment["patient_id"])
            raise OtpFailed("expired" if e.code == "E1851" else "wrong") from None
        store._exec("UPDATE applink_payments SET internal_trx_id = ? WHERE id = ?", (data.get("internalTrxId"), payment["id"]))
        _log(store, "caas/otp/verify", payment["purpose"], "applink", phone, None, "paid", data.get("statusCode"), payment["patient_id"])
    store._exec("UPDATE applink_payments SET status = 'paid', updated_at = ? WHERE id = ?", (now(), payment["id"]))
    return get_payment(store, payment["id"])  # type: ignore[return-value]


def caas_notified(store: Store, external_trx_id: str, status_code: str, internal_trx_id: str | None) -> bool:
    status = "paid" if status_code == SUCCESS else "failed"
    return store._exec("UPDATE applink_payments SET status = ?, internal_trx_id = COALESCE(?, internal_trx_id), updated_at = ? "
                       "WHERE external_trx_id = ?", (status, internal_trx_id, now(), external_trx_id)) > 0


def get_payment(store: Store, pay_id: int) -> dict | None:
    rows = store._all("SELECT * FROM applink_payments WHERE id = ?", (pay_id,))
    return rows[0] if rows else None


def payments(store: Store, pid: int) -> list[dict]:
    return store._all("SELECT * FROM applink_payments WHERE patient_id = ? ORDER BY id DESC", (pid,))


def public_payment(p: dict) -> dict:
    return {k: p[k] for k in ("id", "purpose", "amount", "status", "provider", "external_trx_id", "created_at", "updated_at")}


# ---- the simulator's view ------------------------------------------------------------------------

def outbox(store: Store, phone: str | None = None, pid: int | None = None, limit: int = 40) -> list[dict]:
    sql, args = "SELECT id, api, kind, provider, phone_masked, body, status, status_code, created_at FROM applink_outbox WHERE 1=1", []
    if phone:
        sql += " AND phone_hash = ?"
        args.append(phonebook.phone_hash(phone))
    if pid is not None:
        sql += " AND patient_id = ?"
        args.append(pid)
    rows = store._all(sql + " ORDER BY id DESC LIMIT ?", (*args, limit))
    return list(reversed(rows))
