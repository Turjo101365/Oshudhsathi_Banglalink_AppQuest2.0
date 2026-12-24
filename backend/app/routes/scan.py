"""Reading photos with AI, and the choice of the AI models."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel

from .. import clinical, llm_router
from ..agent import read_shelf, resolve_brand
from ..demo import DEMO_ITEMS
from ..deps import _patient_or_404, demo_mode, family_access, get_store, require_reviewer
from ..llm_router import configured_providers, NoProviderAvailable, Router
from ..ratelimit import limit_scan
from ..store import Store

router = APIRouter()


MAX_PHOTOS = 12


MAX_PHOTO_BYTES = 12 * 1024 * 1024


@router.post("/patients/{pid}/scan", dependencies=[Depends(family_access), Depends(limit_scan)])
async def scan(pid: int, photos: list[UploadFile] = File(...), store: Store = Depends(get_store)) -> dict:
    """Photos -> shelf agent -> unconfirmed items. Photos stay in memory and are discarded
    after this request; thumbnails come back once as base64 and are never stored."""
    patient = _patient_or_404(store, pid)
    if not photos:
        raise HTTPException(422, "Add at least one photo")
    if len(photos) > MAX_PHOTOS:
        raise HTTPException(422, f"At most {MAX_PHOTOS} photos per scan")
    data = []
    for ph in photos:
        b = await ph.read()
        if len(b) > MAX_PHOTO_BYTES:
            raise HTTPException(413, "A photo is too large (12 MB max)")
        data.append(b)

    if not configured_providers("vision"):
        if not (demo_mode() and patient.is_demo):
            # a real household never gets the invented demo medicines, even on the demo server
            raise HTTPException(503, "No vision model is configured")
        # DEMO_MODE without keys: the demo household's list is replaced so the UI always works.
        store.clear_items(pid)
        saved = [store.add_item(pid, it, **resolve_brand(it.brand, it.strength, store),
                                prompt_version="demo", model_id="demo (no model called)")
                 for it in DEMO_ITEMS]
        del data
        return {"items": [{**s.model_dump(), "thumbnail": None} for s in saved], "mode": "demo",
                "model_id": None, "warnings": ["Demo mode: no vision model configured, showing the demo household."]}

    try:
        outcome = await read_shelf(data, store=store, age=patient.age)
    except NoProviderAvailable as e:
        raise HTTPException(503, f"Could not read the photos right now ({e})") from e
    finally:
        del data  # AGENTS.md rule 6: never keep photos
    saved = []
    for s in outcome.items:
        item = store.add_item(pid, s.item, **s.match)
        saved.append({**item.model_dump(), "thumbnail": s.thumbnail})
    store.log_activity(pid, "scanned", len(saved))
    return {"items": saved, "mode": "live", "model_id": outcome.model_id,
            "needs_review": outcome.needs_review, "warnings": outcome.warnings}


class ModelPreference(BaseModel):
    kind: Literal["vision", "text"]
    provider: str | None = None  # None/None = back to automatic
    model: str | None = None


@router.get("/models")
def models() -> dict:
    """The model chain per task (first answers, the rest are fallbacks), the user's choice,
    and what actually answered last. Names only; never keys."""
    out = {}
    for task in ("vision", "text", "explain_bn", "sathi"):
        kind = "vision" if task == "vision" else "text"
        pref = llm_router.preferred(kind)
        local_first = task in llm_router.LOCAL_FIRST
        out[task] = {
            "chain": [{"provider": p.name, "model": p.model} for p in configured_providers(task)],
            "preferred": {"provider": pref[0], "model": pref[1]} if pref and not local_first else None,
            "last_used": llm_router.last_used.get(task),
            "choosable": not local_first,
        }
    return {"tasks": out, "demo_mode": demo_mode()}


@router.put("/models/preference", dependencies=[Depends(require_reviewer)])
def set_model_preference(body: ModelPreference, store: Store = Depends(get_store)) -> dict:
    import json

    if body.provider and body.model:
        available = {(p.name, p.model) for p in configured_providers(body.kind)}
        if (body.provider, body.model) not in available:
            raise HTTPException(422, "That model is not available on this server")
        store.cache_set(f"pref:model:{body.kind}", json.dumps({"provider": body.provider, "model": body.model}))
    else:
        store.cache_set(f"pref:model:{body.kind}", "{}")
    llm_router.set_preferred(body.kind, body.provider, body.model)
    return models()


@router.post("/patients/{pid}/bp/read", dependencies=[Depends(family_access), Depends(limit_scan)])
async def read_bp(pid: int, photo: UploadFile = File(...), store: Store = Depends(get_store)) -> dict:
    """A photo of the BP monitor -> numbers for the family to check and save. Not stored."""
    _patient_or_404(store, pid)
    data = await photo.read()
    if len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(413, "The photo is too large (12 MB max)")
    if not configured_providers("vision"):
        raise HTTPException(503, "No vision model is configured")
    try:
        return clinical.read_bp_photo(data, Router(store=store))
    except NoProviderAvailable as e:
        raise HTTPException(503, f"Could not read the photo right now ({e})") from e
    finally:
        del data
