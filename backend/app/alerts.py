"""Messages to people outside the app: new red flags, emergencies, results by email."""
from __future__ import annotations

import httpx
import logging
import threading

from . import notify
from .deps import _with_items
from .household import _review_state
from .llm_router import _env
from .models import StoredFlag
from .store import Store


log = logging.getLogger("oushodh.api")


def _notify_red_flags(pid: int, new_red: list[StoredFlag]) -> None:
    """n8n doctor_alert webhook: ids and codes only, no patient names or medicine details."""
    url = _env("N8N_ALERT_WEBHOOK")
    if not url or not new_red:
        return

    def send() -> None:
        try:
            httpx.post(url, timeout=5, json={
                "patient_id": pid,
                "flags": [{"id": f.id, "code": f.code, "severity": f.severity, "routed_to": f.routed_to}
                          for f in new_red],
            })
        except httpx.HTTPError as e:
            log.warning("n8n alert failed: %s", type(e).__name__)

    threading.Thread(target=send, daemon=True).start()


def _maybe_results_email(store: Store, pid: int) -> None:
    """Once a person has decided the last pending finding: one email per batch of decisions,
    only with the family's opt-in. Counts and brand names only; never notes or explanations."""
    if not notify.configured():
        return
    p = store.get_patient(pid)
    if p is None or p.is_demo or not (p.family_email and p.email_opt_in) or _review_state(store, pid) != "reviewed":
        return
    decided = [f.reviewed_at for f in store.list_flags(pid, statuses=("confirmed", "dismissed")) if f.reviewed_at]
    if not decided or not store.notification_once(pid, "results_ready", str(max(decided))):
        return
    findings = [{"code": f["code"], "brands": [i["brand"] for i in f["items"]]}
                for f in _with_items(store, store.list_flags(pid, statuses=("confirmed",)))]
    subject, text = notify.results_ready(pid, findings)
    notify.send(notify.Email(p.family_email, subject, text))


def _notify_emergency(pid: int, event: str = "sathi_emergency") -> None:
    """n8n alert so the family contact and a reviewer hear about it. Ids only."""
    url = _env("N8N_ALERT_WEBHOOK")
    if not url:
        return

    def send() -> None:
        try:
            httpx.post(url, timeout=5, json={"patient_id": pid, "event": event, "flags": []})
        except httpx.HTTPError as e:
            log.warning("n8n emergency alert failed: %s", type(e).__name__)

    threading.Thread(target=send, daemon=True).start()
