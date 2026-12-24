"""What the routes share: the store, who may open what, and the 404 helpers."""
from __future__ import annotations

import hmac
import logging
import threading
from datetime import datetime, timezone

from fastapi import Depends, Header, HTTPException

from . import llm_router
from .llm_router import _env
from .models import MedicineItem, Patient, ReviewerAccount, StoredFlag
from .store import Store


_store: Store | None = None


_store_lock = threading.Lock()


def get_store() -> Store:
    """The one Store for this process, built on first use.

    Built under a lock: when a sleeping free instance wakes, a burst of requests (the /phone demo polls
    several endpoints every few seconds) reaches FastAPI's thread pool at once. An unlocked cache let each
    of them build its own Store, vector index and knowledge-graph snapshot in parallel, which ran the
    512 MB instance out of memory (Render OOM kills on 17 Dec 2026) and logged "database is locked"."""
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = _open_store()
    return _store


def _open_store() -> Store:
    store = Store()
    _load_model_preferences(store)  # the user's chosen AI models survive restarts
    from . import help_vectors
    help_vectors.attach(store)  # Sathi's vector index (optional; keyword search works without it)
    try:
        from . import medgraph
        medgraph.persist(store)  # snapshot of the medicine knowledge graph (kg_nodes / kg_edges)
    except Exception:  # noqa: BLE001 - the graph explains; the app works without the snapshot
        logging.getLogger("oushodh").exception("knowledge graph snapshot failed")
    return store


def demo_mode() -> bool:
    return _env("DEMO_MODE").lower() in ("1", "true", "yes")


def reviewer_token() -> str | None:
    """The shared demo reviewer token. It works ONLY in DEMO_MODE (the judge instance); a pilot
    instance accepts personal reviewer tokens only, so every decision belongs to a real person."""
    if not demo_mode():
        return None
    return _env("REVIEWER_TOKEN") or "demo-reviewer"


def _same(given: str | None, expected: str | None) -> bool:
    return bool(given and expected) and hmac.compare_digest(given.encode(), expected.encode())  # type: ignore[union-attr]


DEMO_REVIEWER_NAME = "Demo reviewer"


def _reviewer_from_token(token: str | None, store: Store) -> ReviewerAccount | None:
    if not token:
        return None
    if _same(token, reviewer_token()):
        return ReviewerAccount(id=0, name=DEMO_REVIEWER_NAME, role="pharmacist", created_at=datetime.now(timezone.utc),
                               is_demo=True)
    from . import applink_api  # the Applink layer's 2-step login (pharmacist OTP)
    if token.startswith("rs_"):
        return applink_api.session_reviewer(store, token)
    rev = store.reviewer_by_token(token)
    if rev is not None and applink_api.otp_required(store, rev.id):
        return None  # this login needs the one-time code first (/reviewer/otp/*)
    return rev


def current_reviewer(x_reviewer_token: str | None = Header(default=None),
                     store: Store = Depends(get_store)) -> ReviewerAccount:
    rev = _reviewer_from_token(x_reviewer_token, store)
    if rev is None:
        raise HTTPException(401, "Reviewer login required")
    return rev


def require_reviewer(rev: ReviewerAccount = Depends(current_reviewer)) -> None:
    """For routes that only need to know a reviewer is signed in."""


def who(rev: ReviewerAccount, typed: str | None = None) -> str:
    """The name recorded on a decision. A personal login is always its own stored name; only the
    shared demo token may carry a typed name (the judge demo)."""
    if rev.is_demo:
        return (typed or "").strip() or rev.name
    return rev.name


def _rid(rev: ReviewerAccount) -> int | None:
    return None if rev.is_demo else rev.id


def require_admin(x_admin_token: str | None = Header(default=None)) -> None:
    expected = _env("ADMIN_TOKEN")
    if not expected:
        raise HTTPException(503, "ADMIN_TOKEN is not configured on the server")
    if not _same(x_admin_token, expected):
        raise HTTPException(401, "Admin token required")


def family_access(
    pid: int,
    x_family_key: str | None = Header(default=None),
    x_reviewer_token: str | None = Header(default=None),
    store: Store = Depends(get_store),
) -> None:
    """A household opens with its private family link (X-Family-Key) or a reviewer token.
    The invented demo household stays open. Anything else is 'not found', so ids cannot be probed."""
    p = store.get_patient(pid)
    if p is None or not (p.is_demo or _same(x_family_key, store.family_key(pid))
                         or _reviewer_from_token(x_reviewer_token, store) is not None):
        raise HTTPException(404, "Patient not found")


def item_access(
    item_id: int,
    x_family_key: str | None = Header(default=None),
    x_reviewer_token: str | None = Header(default=None),
    store: Store = Depends(get_store),
) -> None:
    item = store.get_item(item_id)
    if item is None:
        raise HTTPException(404, "Item not found")
    try:
        family_access(item.patient_id, x_family_key, x_reviewer_token, store)
    except HTTPException:
        raise HTTPException(404, "Item not found") from None


def _patient_or_404(store: Store, pid: int) -> Patient:
    p = store.get_patient(pid)
    if p is None:
        raise HTTPException(404, "Patient not found")
    return p


def _item_or_404(store: Store, item_id: int) -> MedicineItem:
    it = store.get_item(item_id)
    if it is None:
        raise HTTPException(404, "Item not found")
    return it


def _with_items(store: Store, flags: list[StoredFlag]) -> list[dict]:
    cache: dict[int, MedicineItem | None] = {}
    out = []
    for f in flags:
        items = []
        for i in f.item_ids:
            if i not in cache:
                cache[i] = store.get_item(i)
            if cache[i] is not None:
                items.append(cache[i].model_dump())
        out.append({**f.model_dump(), "items": items})
    return out


MODEL_KINDS = ("vision", "text")


def _load_model_preferences(store: Store) -> None:
    import json

    for kind in MODEL_KINDS:
        raw = store.cache_get(f"pref:model:{kind}")
        pref = json.loads(raw) if raw else {}
        llm_router.set_preferred(kind, pref.get("provider"), pref.get("model"))
