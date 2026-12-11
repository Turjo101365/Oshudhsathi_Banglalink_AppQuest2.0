> Commit as `Tanmoy Chowdhury Turjo`, with no co-author or AI lines.
> Pushing to `main` redeploys the live site on Render (render.yaml).

Read AGENTS.md and DESIGN.md first. They are the source of truth. The Banglalink Applink layer (USSD, SMS,
OTP, Subscription, CaaS) lives in `backend/app/applink/` and `backend/app/applink_api.py`; see docs/APPLINK.md.

## Commands

Backend (from `/backend`):
- Install: `python -m venv .venv && .venv/bin/pip install -r requirements.txt` (`.venv\Scripts\` on Windows)
- Seed demo household: `.venv/bin/python scripts/seed_demo.py`
- Run API: `.venv/bin/uvicorn app.main:app --reload --port 8000` (docs at http://localhost:8000/docs)
- Tests: `.venv/bin/python -m pytest`
- After changing routes or `.env.example`: `.venv/bin/python scripts/gen_docs.py`

Frontend (from `/frontend`):
- `npm install`, `npm run dev` (http://localhost:3000)
- Before commit: `npm run lint && npm run build`

Eval: `backend/.venv/bin/python eval/run_eval.py`
