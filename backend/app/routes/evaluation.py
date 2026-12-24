"""Evaluation results for the /docs page: extraction, Sathi, retrieval, models, pilot and review time."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends

from ..deps import get_store
from ..stats import pilot_stats, proportion
from ..store import Store

router = APIRouter()


EVAL_DIR = Path(__file__).resolve().parent.parent.parent.parent / "eval"


@router.get("/eval/results")
def eval_results() -> list[dict]:
    """Summaries of eval/results_*.json. Empty list means evaluation is in progress."""
    import json

    out = []
    for f in sorted(EVAL_DIR.glob("results_*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if data.get("kind") == "synthetic":
            continue  # never shown as real-photo accuracy (Prompt 14, rule 1)
        row = {k: data.get(k) for k in ("prompt_version", "model_id", "run_at", "images", "labelled_items",
                                         "brand_accuracy", "strength_accuracy", "avg_confidence")}
        # eval/run_eval.py sets brand/strength to None below its photo minimum; the status says why
        row["status"] = data.get("status", "measured")
        chain = (data.get("runs") or {}).get("chain")
        # where the photos came from (own photos, or a credited dataset such as mendeley:tg2hm7n2bs)
        row["sources"] = sorted(((chain or {}).get("by_source") or {}).keys())
        if chain:  # Wilson intervals computed by run_eval.py, shown only once there are enough photos
            measured = row["status"] == "measured"
            for key, name in (("brand", "brand_accuracy"), ("strength", "strength_accuracy"),
                              ("expiry", "expiry_accuracy"), ("needs_check", "needs_check_rate")):
                p = chain.get(key)
                row[name] = p["p"] if (p and measured) else None
                if p and measured:
                    row[f"{name}_ci"] = [p["ci_low"], p["ci_high"]]
        else:  # results written before the per-run format
            n = data.get("labelled_items") or 0
            for key in ("brand_accuracy", "strength_accuracy"):
                if n and data.get(key) is not None:
                    ci = proportion(key, round(data[key] * n), n)
                    row[f"{key}_ci"] = [ci["ci_low"], ci["ci_high"]]
        out.append(row)
    return out


SYNTHETIC_LABEL = {"en": "Synthetic benchmark (computer-drawn images) — not real-photo accuracy",
                   "bn": "কৃত্রিম বেঞ্চমার্ক (কম্পিউটারে আঁকা ছবি) — আসল ছবিতে নির্ভুলতা নয়"}


def _latest(paths: list[Path]) -> dict | None:
    """The newest synthetic results file among `paths` (by run_at), or None."""
    import json

    best = None
    for f in paths:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        if data.get("kind") != "synthetic":
            continue  # a real file never appears in the synthetic card either
        if best is None or (data.get("run_at") or "") > (best.get("run_at") or ""):
            best = data
    return best


@router.get("/eval/synthetic")
def eval_synthetic() -> dict:
    """The synthetic benchmark (eval/synthetic/), kept apart from real-photo accuracy and always labelled.
    Empty ({"strip": null, "bp": null}) when it has not been run: the card then shows nothing."""
    folder = EVAL_DIR / "synthetic"
    strip = _latest(sorted(folder.glob("results_*.json")))
    bp = _latest(sorted(folder.glob("bp_results_*.json")))
    out: dict = {"label": SYNTHETIC_LABEL, "readme": "eval/synthetic/README.md", "strip": None, "bp": None}
    if strip:
        chain = (strip.get("runs") or {}).get("chain") or {}
        sr = chain.get("second_read") or {}
        out["strip"] = {
            "run_at": strip.get("run_at"), "prompt_version": strip.get("prompt_version"),
            "model_id": strip.get("model_id"), "n_photos": strip.get("n_photos"),
            "labelled_items": strip.get("labelled_items"),
            **{k: chain.get(k) for k in ("brand", "strength", "expiry", "needs_check")},
            "by_condition": chain.get("by_condition") or {},
            "second_read": {"strength_catch": (sr.get("strength") or {}).get("catch"),
                            "expiry_catch": (sr.get("expiry") or {}).get("catch"),
                            "ran_on_items": sr.get("ran_on_items", 0)},
            "providers": [k for k in (strip.get("runs") or {}) if k != "chain"],
        }
    if bp:
        out["bp"] = {k: bp.get(k) for k in ("run_at", "prompt_version", "n_photos", "systolic_accuracy",
                                             "diastolic_accuracy", "pulse_accuracy", "asked_to_check",
                                             "wrong_and_not_flagged")}
    return out


@router.get("/pilot/stats")
def pilot() -> dict:
    """Pilot proportions with 95% Wilson intervals, from eval/pilot.csv (real households only)."""
    return pilot_stats(EVAL_DIR / "pilot.csv")


@router.get("/eval/sathi")
def eval_sathi() -> list[dict]:
    """Summaries of eval/sathi_results_*.json, read by /docs and the README."""
    import json

    out = []
    for f in sorted(EVAL_DIR.glob("sathi_results_*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        out.append({k: data.get(k) for k in ("prompt_version", "mode", "run_at", "cases", "by_category",
                                              "leaks", "latency_ms")})
    return out


@router.get("/eval/review-time")
def review_time(store: Store = Depends(get_store)) -> dict:
    """Median minutes from opening a finding to deciding it: the cost of a review."""
    import statistics

    secs = [s for s in store.review_seconds() if 0 < s < 6 * 3600]  # ignore tabs left open for hours
    return {"reviews": len(secs), "median_seconds": round(statistics.median(secs), 1) if secs else None}


@router.get("/eval/retrieval")
def eval_retrieval() -> dict:
    """Sathi app-guide retrieval: recall@1 and recall@3 with 95% Wilson CIs for keyword, vector and
    hybrid search, from eval/help_retrieval_results.json (empty until the eval has run)."""
    import json

    f = EVAL_DIR / "help_retrieval_results.json"
    try:
        d = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except ValueError:
        d = {}
    return {k: d.get(k) for k in ("run_at", "cases", "sources", "embed_model", "methods")}


@router.get("/eval/models")
def eval_models() -> dict:
    """Status of the escalate-only Sathi intent classifier and the missed-dose risk model, from
    their evaluation files. Both are off until they pass their data gates; /docs shows this."""
    import json

    def read(name: str) -> dict | None:
        f = EVAL_DIR / name
        try:
            return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None
        except ValueError:
            return None

    intent = read("intent_results.json") or {}
    risk = read("adherence_model_results.json") or {}
    return {
        "intent": {"status": intent.get("status", "in_progress"), "heldout_human": intent.get("heldout_human", 0),
                   "required": intent.get("required", 200), "enabled": intent_classifier_enabled()},
        "adherence_risk": {"status": risk.get("status", "in_progress"), "households": risk.get("households", 0),
                           "required_households": risk.get("required_households", 30),
                           "household_weeks": risk.get("household_weeks", 0),
                           "required_household_weeks": risk.get("required_household_weeks", 300)},
    }


def intent_classifier_enabled() -> bool:
    from .. import intent_classifier
    return intent_classifier.enabled()
