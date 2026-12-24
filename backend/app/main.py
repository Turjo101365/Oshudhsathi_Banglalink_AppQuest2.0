"""OushodhSathi API. OpenAPI docs at /docs."""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path

import httpx
from dotenv import load_dotenv
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from . import asr, notify, prompts, research  # noqa: E402  (after load_dotenv: they read the environment)
from .deps import demo_mode, get_store  # noqa: E402
from .llm_router import _env, provider_names  # noqa: E402
from .routes.admin import router as admin_router  # noqa: E402
from .routes.calls import router as calls_router  # noqa: E402
from .routes.evaluation import router as evaluation_router  # noqa: E402
from .routes.family import router as family_router  # noqa: E402
from .routes.patients import router as patients_router  # noqa: E402
from .routes.review import router as review_router  # noqa: E402
from .routes.sathi import router as sathi_router  # noqa: E402
from .routes.scan import router as scan_router  # noqa: E402
from .routes.whatsapp import router as whatsapp_router  # noqa: E402
from .store import Store  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


class _RedactTokens(logging.Filter):
    """The emergency page token is a secret in the URL path: keep it out of access logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) >= 3:
            args = list(record.args)
            args[2] = re.sub(r"/emergency/[^/?\s]+", "/emergency/[redacted]", str(args[2]))
            record.args = tuple(args)
        return True


logging.getLogger("uvicorn.access").addFilter(_RedactTokens())

app = FastAPI(
    title="OushodhSathi API",
    description="Medicine-safety review for elderly Bangladeshis. AI for perception, rules and humans for judgement.",
    version="0.1.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in (os.getenv("CORS_ORIGINS") or "http://localhost:3000,http://127.0.0.1:3000").split(",")],
    allow_origin_regex=os.getenv("CORS_ORIGIN_REGEX") or None,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---- health ---------------------------------------------------------------------------

@app.get("/health")
def health(store: Store = Depends(get_store)) -> dict:
    """Configured providers are reported by NAME only, never keys."""
    ollama_up = False
    if base := _env("OLLAMA_BASE_URL"):
        try:
            ollama_up = httpx.get(base.rstrip("/").removesuffix("/v1") + "/api/tags", timeout=1.5).status_code == 200
        except httpx.HTTPError:
            ollama_up = False
    tests_dir = Path(__file__).resolve().parent.parent / "tests"
    test_count = sum(
        line.lstrip().startswith("def test_")
        for f in tests_dir.glob("test_*.py") for line in f.read_text(encoding="utf-8").splitlines()
    )
    return {
        "status": "ok",
        "demo_mode": demo_mode(),
        "providers": {t: provider_names(t) for t in ("vision", "text", "explain_bn")},
        "models": {
            "vision": _env("OPENROUTER_VISION_MODEL") or "auto (free OpenRouter image model)",
            "text": _env("OPENROUTER_TEXT_MODEL") or "auto (free OpenRouter text model)",
            "explain_bn_local": _env("OLLAMA_MODEL") or None,
        },
        "ollama_reachable": ollama_up,
        "web_lookup": {p: p in research.lookup_providers() for p in ("tavily", "perplexity")},
        "prompts": {name: prompts.version(name) for name in prompts.ACTIVE},
        "reviewer_login": "demo token" if demo_mode() else "personal accounts",
        "email": notify.configured(),
        "voice": asr.configured(),  # server speech to text (Whisper large-v3 via NVIDIA); else the browser's
        "test_count": test_count,
        "patients": len(store.list_patients()),
    }


app.include_router(patients_router)
app.include_router(review_router)
app.include_router(family_router)
app.include_router(scan_router)
app.include_router(evaluation_router)
app.include_router(sathi_router)
app.include_router(admin_router)
app.include_router(calls_router)
app.include_router(whatsapp_router)

# ---- Banglalink Applink layer (AppQuest 2.0): USSD, SMS, OTP, Subscription, CaaS ------------------------
from .applink_api import router as applink_router  # noqa: E402

app.include_router(applink_router)

if _env("APPLINK_SCHEDULER").lower() in ("1", "true", "yes"):
    from .applink import service as _applink_service  # noqa: E402

    _applink_service.start_scheduler(get_store)
