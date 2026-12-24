"""Sathi: the next step, the app guide, voice input and questions to the pharmacist."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from .. import asr, sathi
from ..alerts import _notify_emergency
from ..deps import _patient_or_404, current_reviewer, family_access, get_store, require_reviewer, who
from ..household import step_context
from ..llm_router import Router
from ..models import ReviewerAccount
from ..next_step import next_step
from ..ratelimit import limit_sathi, limit_writes
from ..store import now, Store

router = APIRouter()


@router.get("/patients/{pid}/next-step", dependencies=[Depends(family_access)])
def get_next_step(pid: int, lang: Literal["bn", "en"] = "bn", phrase: bool = False,
                  store: Store = Depends(get_store)) -> dict:
    """The one thing to do next. Chosen by a state machine; with phrase=true the AI may
    reword the sentence (numbers and names are checked against the state)."""
    step = next_step(step_context(store, pid), pid)
    text, how = (sathi.phrase_next_step(step, lang, Router(store=store)) if phrase
                 else (step.text_bn if lang == "bn" else step.text_en, "fixed"))
    return {**step.to_dict(), "text": text, "button": step.button_bn if lang == "bn" else step.button_en,
            "phrased_by": how}


class AskIn(BaseModel):
    patient_id: int | None = None  # None: a visitor on a public page (landing, docs), no household yet
    question: str = Field(min_length=1, max_length=500)
    lang: Literal["bn", "en"] = "bn"


@router.post("/assistant/ask", dependencies=[Depends(limit_sathi)])
def assistant_ask(body: AskIn, x_family_key: str | None = Header(default=None),
                  x_reviewer_token: str | None = Header(default=None), store: Store = Depends(get_store)) -> dict:
    if body.patient_id is None:
        # Same guard and guide, no household state; links into a household go to /start instead.
        reply, ms = sathi.timed(sathi.ask, body.question, body.lang, 0, Router(store=store))
        for a in reply.actions:
            if a.route and a.route.startswith("/p/0"):
                a.route = "/start"
        store.log_sathi_event(None, reply.kind, body.lang, reply.guide_ids, ms)
        return reply.model_dump()
    family_access(body.patient_id, x_family_key, x_reviewer_token, store)
    patient = _patient_or_404(store, body.patient_id)
    state = next_step(step_context(store, body.patient_id), body.patient_id).code
    reply, ms = sathi.timed(sathi.ask, body.question, body.lang, body.patient_id, Router(store=store),
                            state=state, redact=[patient.name, patient.name_bn or ""])
    # AGENTS.md: every refusal and redirect is logged, anonymised (no text)
    store.log_sathi_event(body.patient_id, reply.kind, body.lang, reply.guide_ids, ms)
    if reply.kind == "emergency":
        _notify_emergency(body.patient_id)
    return reply.model_dump()


class QuestionIn(BaseModel):
    text: str = Field(min_length=2, max_length=1000)


@router.post("/patients/{pid}/questions", status_code=201,
          dependencies=[Depends(family_access), Depends(limit_writes)])
def ask_pharmacist(pid: int, body: QuestionIn, store: Store = Depends(get_store)) -> dict:
    """A family question for the reviewing pharmacist. Answered by a person, never by AI."""
    _patient_or_404(store, pid)
    return store.add_question(pid, body.text.strip())


@router.get("/patients/{pid}/questions", dependencies=[Depends(family_access)])
def family_questions(pid: int, store: Store = Depends(get_store)) -> list[dict]:
    return store.list_questions(pid)


@router.post("/patients/{pid}/questions/seen", status_code=204, dependencies=[Depends(family_access)])
def questions_seen(pid: int, store: Store = Depends(get_store)) -> None:
    store.mark_replies_seen(pid)


class SeenIn(BaseModel):
    what: Literal["results", "passport"]


@router.post("/patients/{pid}/seen", status_code=204, dependencies=[Depends(family_access)])
def mark_seen(pid: int, body: SeenIn, store: Store = Depends(get_store)) -> None:
    """The family opened results or the passport; moves the next step along."""
    store.update_patient(pid, **{f"{body.what}_seen_at": now()})


@router.get("/questions", dependencies=[Depends(require_reviewer)])
def reviewer_questions(status: Literal["open", "all"] = "open", store: Store = Depends(get_store)) -> dict:
    qs = store.list_questions(open_only=status == "open")
    patients = {p.id: p for p in store.list_patients()}
    rows = []
    for q in qs:
        p = patients.get(q["patient_id"])
        rows.append({**q, "patient": {"id": p.id, "name": p.name, "name_bn": p.name_bn, "age": p.age,
                                      "is_demo": p.is_demo} if p else None})
    rows.sort(key=lambda q: q["created_at"])  # oldest first: the 1-2 day target
    return {"questions": rows, "open": len(store.list_questions(open_only=True))}


class ReplyIn(BaseModel):
    reply: str = Field(min_length=2, max_length=2000)
    reviewer: str | None = None  # ignored for personal logins


@router.post("/questions/{qid}/reply")
def reply_question(qid: int, body: ReplyIn, rev: ReviewerAccount = Depends(current_reviewer),
                   store: Store = Depends(get_store)) -> dict:
    if store.get_question(qid) is None:
        raise HTTPException(404, "Question not found")
    q = store.reply_question(qid, body.reply.strip(), who(rev, body.reviewer))
    store.log_activity(q["patient_id"], "pharmacist_replied", 1)
    return q


@router.post("/sathi/transcribe", dependencies=[Depends(limit_sathi)])
async def transcribe(
    audio: UploadFile = File(...),
    lang: Literal["bn", "en"] = Form("bn"),
    patient_id: int | None = Form(None),
    x_family_key: str | None = Header(default=None),
    x_reviewer_token: str | None = Header(default=None),
    store: Store = Depends(get_store),
) -> dict:
    """Speech to text for Sathi's text box. The audio is processed in memory and never stored
    or logged. The family reads (and can edit) the text before sending it; it then goes through
    the normal Sathi path, so guard.py runs before any model sees it. 503 means "use the
    browser's own speech recognition"."""
    if patient_id is not None:
        family_access(patient_id, x_family_key, x_reviewer_token, store)
    if not asr.configured():
        raise HTTPException(503, "Speech recognition is not configured on this server")
    data = await audio.read(asr.MAX_BYTES + 1)
    try:
        parsed = asr.parse_audio(data, audio.content_type or "")
    except asr.AudioRejected as e:
        raise HTTPException(413 if str(e) in ("too_large", "too_long") else 415, str(e)) from None
    finally:
        del data
    try:
        text = await run_in_threadpool(asr.transcribe, parsed, lang)
    except asr.AsrUnavailable:
        raise HTTPException(503, "Speech recognition is not available right now") from None
    finally:
        del parsed
    return {"text": text}
