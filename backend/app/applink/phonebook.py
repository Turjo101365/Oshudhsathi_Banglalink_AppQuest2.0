"""Phone numbers for the Applink layer: Bangladeshi mobiles only, encrypted at rest, looked up by a keyed hash.

The number itself never reaches a model, a log line or an export. The lookup hash is an HMAC, so a leaked
database does not reveal numbers by brute-forcing the 10^8 possible mobiles without the server secret.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json

from cryptography.fernet import Fernet, InvalidToken

from ..store import Store, now
from ..voice_calls.phone import masked, normalise
from .config import env

__all__ = ["normalise", "masked", "phone_hash", "encrypt", "decrypt", "tel", "from_tel"]

_DEMO_SECRET = "oushodhsathi-demo-only-not-for-real-numbers"


def _secret() -> str:
    """APPLINK_PHONE_SECRET (any long random string) or the older PHONE_ENCRYPTION_KEY. The demo
    secret only works for the invented demo numbers' simulator, never with live Applink."""
    return env("APPLINK_PHONE_SECRET") or env("PHONE_ENCRYPTION_KEY") or _DEMO_SECRET


def _fernet() -> Fernet:
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(("enc:" + _secret()).encode()).digest()))


def phone_hash(phone_e164: str) -> str:
    return hmac.new(("id:" + _secret()).encode(), phone_e164.encode(), hashlib.sha256).hexdigest()


def encrypt(phone_e164: str) -> str:
    return _fernet().encrypt(phone_e164.encode()).decode()


def decrypt(token: str | None) -> str | None:
    if not token:
        return None
    try:
        return _fernet().decrypt(token.encode()).decode()
    except (InvalidToken, ValueError):
        return None


def tel(phone_e164: str) -> str:
    """Applink addresses subscribers as tel:8801XXXXXXXXX."""
    return "tel:" + phone_e164.lstrip("+")


def from_tel(address: str | None) -> str | None:
    return normalise((address or "").removeprefix("tel:").strip())


# ---- linked numbers ---------------------------------------------------------------------------------

def link(store: Store, pid: int, phone_e164: str, role: str, label: str | None, consent_by: str,
         status: str = "active") -> dict:
    h = phone_hash(phone_e164)
    ts = now()
    store._exec(
        "INSERT INTO applink_phones (patient_id, role, label, phone_hash, phone_enc, phone_masked, status, consent_at, "
        "consent_by, created_at, verified_at) VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT (patient_id, phone_hash) DO UPDATE "
        "SET role = excluded.role, label = excluded.label, status = excluded.status, consent_at = excluded.consent_at, "
        "consent_by = excluded.consent_by, verified_at = excluded.verified_at",
        (pid, role, label, h, encrypt(phone_e164), masked(phone_e164), status, ts, consent_by, ts, ts))
    return next(p for p in phones(store, pid, include_pending=True) if p["phone_hash"] == h)


def phones(store: Store, pid: int, role: str | None = None, include_pending: bool = False) -> list[dict]:
    sql, args = "SELECT * FROM applink_phones WHERE patient_id = ?", [pid]
    if role:
        sql += " AND role = ?"
        args.append(role)
    if not include_pending:
        sql += " AND status = 'active'"
    return store._all(sql + " ORDER BY id", tuple(args))


def get_phone(store: Store, phone_id: int) -> dict | None:
    rows = store._all("SELECT * FROM applink_phones WHERE id = ?", (phone_id,))
    return rows[0] if rows else None


def households_for(store: Store, phone_e164: str) -> list[dict]:
    """Every active link for this number (one number can care for two parents)."""
    return store._all("SELECT * FROM applink_phones WHERE phone_hash = ? AND status = 'active' ORDER BY id",
                      (phone_hash(phone_e164),))


def unlink(store: Store, pid: int, phone_id: int) -> bool:
    return store._exec("DELETE FROM applink_phones WHERE id = ? AND patient_id = ?", (phone_id, pid)) > 0


def set_prefs(store: Store, pid: int, phone_id: int, **prefs) -> dict | None:
    allowed = {k: int(bool(v)) for k, v in prefs.items() if k in ("sms_reminders", "sms_detail") and v is not None}
    if allowed:
        sets = ", ".join(f"{k} = ?" for k in allowed)
        store._exec(f"UPDATE applink_phones SET {sets} WHERE id = ? AND patient_id = ?", (*allowed.values(), phone_id, pid))
    p = get_phone(store, phone_id)
    return p if p and p["patient_id"] == pid else None


def public(p: dict) -> dict:
    """What the family app sees: never the full number."""
    return {"id": p["id"], "role": p["role"], "label": p["label"], "phone": p["phone_masked"], "status": p["status"],
            "sms_reminders": bool(p["sms_reminders"]), "sms_detail": bool(p["sms_detail"]),
            "consent_by": p["consent_by"], "verified_at": p["verified_at"]}


def dumps(d: dict) -> str:
    return json.dumps(d, ensure_ascii=False)
