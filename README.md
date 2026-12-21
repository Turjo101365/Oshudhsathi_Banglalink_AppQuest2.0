<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/readme/banner-dark.svg">
    <img alt="OushodhSathi (ওষুধসাথী): a pharmacist for every elderly home in Bangladesh" src="docs/brand/readme/banner-light.svg" width="100%">
  </picture>
</p>

<h1 align="center">OushodhSathi (ওষুধসাথী)</h1>

<p align="center"><b lang="bn">প্রতিটি বয়স্ক মানুষের ঘরে একজন ফার্মাসিস্ট, এখন যেকোনো ফোনে</b><br><sub>"A pharmacist in every elderly person's home, now on any phone"</sub></p>

**OushodhSathi on Banglalink Applink: for Banglalink AppQuest 2.0.** A family photographs every medicine in
the house; AI reads the strips; fixed safety rules find the same medicine twice, risky combinations and
expired strips; a registered pharmacist or doctor confirms every finding. For AppQuest we added the part that
was missing: **the older person no longer needs a smartphone.** Through Applink **USSD, SMS, OTP,
Subscription and CaaS**, they check in, see today's medicines and check a brand before buying it on any
basic phone, and the family hears by SMS when doses are missed.

[![CI](https://github.com/Turjo101365/Oshudhsathi_Banglalink_AppQuest2.0/actions/workflows/ci.yml/badge.svg)](https://github.com/Turjo101365/Oshudhsathi_Banglalink_AppQuest2.0/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-2A3B91)](LICENSE)
[![Banglalink AppQuest 2.0](https://img.shields.io/badge/Banglalink%20AppQuest-2.0-F37021)](#banglalink-appquest-20)
[![Applink APIs: 5 of 5](https://img.shields.io/badge/Applink%20APIs-USSD%20·%20SMS%20·%20OTP%20·%20Subscription%20·%20CaaS-2A3B91)](docs/APPLINK.md)
[![Tests: 469](https://img.shields.io/badge/tests-469%20passing-067647)](backend/tests)

| | |
| --- | --- |
| **Live app** | <https://oushodhsathi.onrender.com> (Bangla and English; switch at the top right) |
| **Sathi on any phone** | [https://oushodhsathi.onrender.com/phone](https://oushodhsathi.onrender.com/phone): two basic phones on the real backend: USSD menu, SMS, the caregiver alert |
| **Phone-number login (OTP)** | [/login](https://oushodhsathi.onrender.com/login) · demo caregiver number `01900000099` (read the code on her phone at `/phone`) |
| **Phones and Family Plan** | [/p/1/phones](https://oushodhsathi.onrender.com/p/1/phones): link numbers with OTP, Family Plan subscription, pay-per-review (CaaS) |
| **Reviewer dashboard** | [/review](https://oushodhsathi.onrender.com/review) · demo token `demo-reviewer` |
| **API** | <https://oushodhsathi-api-aeg0.onrender.com/docs> (OpenAPI) · [docs/API.md](docs/API.md) |
| **Applink design** | [docs/APPLINK.md](docs/APPLINK.md): USSD menu tree, SMS templates, API flows, business model |

The API runs on Render's free plan and sleeps when idle: the first visit can take a minute while it starts.
Without Applink credentials every Applink call runs in a **simulator** behind the same code; the demo
household is always simulated, so the demo never texts a real number.

## Contents

- [Banglalink AppQuest 2.0](#banglalink-appquest-20)
- [Why Bangladesh needs this](#why-bangladesh-needs-this)
- [How it works](#how-it-works)
- [Screenshots](#screenshots)
- [Measured results](#measured-results)
- [Safety by design](#safety-by-design)
- [Architecture](#architecture)
- [Quick start](#quick-start)
- [Deployment](#deployment)
- [Limitations](#limitations)
- [Roadmap](#roadmap)
- [Team](#team)
- [Data and licences](#data-and-licences)
- [Medical disclaimer](#medical-disclaimer)
- [Acknowledgements](#acknowledgements)

## Banglalink AppQuest 2.0

### The gap we closed

| Before (OushodhSathi core) | Now, with Applink |
| --- | --- |
| Daily check-in by phone call or WhatsApp existed only as browser simulators | **USSD check-in** (1 kheyechi · 2 khaini · 9 joruri) and **SMS reminders** with 1 / 2 replies |
| A household opened only with a private link; a lost link needed the team | **OTP login** by phone number, self-service link recovery, pharmacist 2-step login |
| Caregivers were added by sharing the link | A caregiver is linked only after **the older person's own OTP consent** |
| Free pilot, no revenue | **Family Plan** (Applink Subscription) and **pay-per-review / passport card** (Applink CaaS) |
| Needed a smartphone | **Any phone**: a smartphone is needed only once, to photograph the medicines |

### What runs where

| Applink API | Feature |
| --- | --- |
| **USSD** | `*213*68#` menu: today's medicines (one page per time of day), daily check-in, check before buying, BP, Family Plan, emergency |
| **SMS** | Dose reminders; **missed-dose alert** to caregivers after 2 in a row; "a confirmed finding is waiting"; refill, expiry and weekly SMS; text `ACE` at the shop → *"Paracetamol. Apnar talikay already Napa (paracetamol) ache. Kenar age pharmacist ke dekhan."*; `BP 150 90` |
| **OTP** | Login and link recovery; caregiver consent; opt-in medicine names in reminders; pharmacist 2-step |
| **Subscription** | Family Plan (reminders, caregiver alerts, weekly report), about BDT 2 a day |
| **CaaS** | Pharmacist review of a new prescription (BDT 30), printed passport card (BDT 50) |

**The before-buying check is the same deterministic rules engine**, run on the confirmed list plus the typed
brand: no model, no new finding stored, and the reply always says to show the pharmacist.

**SMS privacy rule:** a family phone is often shared, so an SMS the service starts never names a medicine or
an illness: *"Notun sotorkota ache, dekhte \*213\*68# dial korun."* Only pharmacist-confirmed findings are
announced, and every finding message keeps the line *"Daktar er sathe kotha na bole kono oshudh bondho ba
bodlaben na"* (do not stop or change any medicine without talking to your doctor).

### Try it in 2 minutes

1. Open **[/phone](https://oushodhsathi.onrender.com/phone)**. On Rahima's basic phone press *Type \*213\*68# for me*, then the green key: the USSD menu opens. Press `1` → *Send*: today's medicines.
2. Open *Messages* and send `ACE`: Napa (paracetamol) is already on her list.
3. Press *08:00 · morning reminder*, reply `2`; press *14:00 · noon reminder*, then *3 hours later*: her daughter's phone gets the missed-dose SMS.
4. Open **[/review](https://oushodhsathi.onrender.com/review)** (token `demo-reviewer`) and confirm a finding: both phones get *"Notun sotorkota ache"*.
5. Open **[/login](https://oushodhsathi.onrender.com/login)**, enter `01900000099`, read the code on the daughter's phone at `/phone`, and you are in the family app.
6. Open **[/p/1/phones](https://oushodhsathi.onrender.com/p/1/phones)**: linked numbers, Family Plan, and a pay-per-review charged after a code.

### Pre-existing work declaration

The OushodhSathi core (photo reading, brand matching, the rules engine, pharmacist review and the family app)
existed before AppQuest 2.0 and is imported in the first commit. Everything in
[`backend/app/applink/`](backend/app/applink) and the `/phone`, `/login` and `/p/[id]/phones` pages was built
during AppQuest 2.0.

## Why Bangladesh needs this

A reader outside Bangladesh may not know how medicines reach an older patient there:

- **Many prescribers, nobody with the whole picture.** One patient often gets medicines from a hospital outpatient
  doctor, a *village doctor* (a rural practitioner, often without formal registration) and the local drug shop.
  Each sees only their own prescription.
- **One medicine, many names.** A national dataset lists 13,622 medicine brands (see [Data](docs/DATA.md)). *Napa* and *Ace*
  are both paracetamol; *Camlodin* and *Amdocal* are both amlodipine. A family cannot tell.
- **Medicines without prescriptions.** Many medicines, antibiotics included, are bought over the counter.
- **Bangla first.** Strips are printed in English, Bangla or both, and many older patients and carers read
  Bangla more comfortably than English.

The scale of the need:

- **Hypertension is now the most common illness in Bangladesh**, at 78.28 per 1,000 people (BBS Health and
  Morbidity Status Survey 2025, reported by [BSS](https://www.bssnews.net/others/337437) and
  [The Daily Star](https://www.thedailystar.net/health/disease/news/hypertension-most-common-illness-country-4047686)).
- **Only 11% of people with hypertension had it controlled** below 140/90, a background figure in the
  [WHO-HEARTS evaluation in Bangladesh (Heart, 2024)](https://heart.bmj.com/content/heartjnl/early/2024/07/16/heartjnl-2024-324253.full.pdf).
- **69% of older outpatients were prescribed five or more medicines** in a small 2011 study of 35 patients at a
  private hospital ([Trends of prescribing for out-door geriatric patients](https://www.academia.edu/111376182/Trends_of_prescribing_for_out_door_geriatric_patients_in_a_private_hospital_of_Bangladesh)).

Unfamiliar words are explained in the [glossary](docs/GLOSSARY.md).

## How it works

1. **Photograph** every strip, box and prescription (smartphone, once).
2. **Read**: a vision model reads brand, strength, expiry and its own confidence.
3. **Match** each brand to its generic (Napa → paracetamol; 13,600+ brands).
4. **Check**: eleven deterministic rules: the same medicine twice, two of the same class, interactions, risky after
   65 (AGS Beers 2023), anticholinergic burden, look-alike names, kidney "triple whammy" and dose, antibiotics
   without a prescription (WHO AWaRe), expired strips. **No AI.**
5. **Confirm**: a pharmacist or doctor confirms or dismisses each finding.
6. **Follow up on any phone** (new): USSD check-in, SMS reminders and alerts, the before-buying check, BP by SMS,
   plus the plain-Bangla results, weekly report and printable passport in the app.

```mermaid
flowchart LR
    A["Photograph<br/>(smartphone, once)"] --> B["AI reads"] --> C["Brand → generic"] --> D["Rules engine<br/><b>no AI</b>"] --> E["Pharmacist confirms"]
    E --> F["Family app<br/>Bangla results, passport"]
    E --> G["Applink SMS<br/>'a confirmed finding is waiting'"]
    H["Basic phone<br/>USSD *213*68# · SMS"] --> I["Check-in · today's list ·<br/>check before buying · BP"]
    I --> J["Missed twice → caregiver SMS"]
```

## Screenshots

Captured from the app; the demo household is invented data.

<table>
<tr><td width="50%" valign="top"><img src="docs/screens/desktop.png" alt="Home (English)"><br><sub><b>Home (English)</b></sub></td><td width="50%" valign="top"><img src="docs/screens/desktop-bn.png" alt="Home (Bangla)"><br><sub><b>Home (Bangla)</b></sub></td></tr>
<tr><td width="50%" valign="top"><img src="docs/screens/d-review.png" alt="Reviewer queue"><br><sub><b>Reviewer queue: pharmacist confirms each finding</b></sub></td><td width="50%" valign="top"><img src="docs/screens/d-results.png" alt="Family results in Bangla"><br><sub><b>Family results in plain Bangla</b></sub></td></tr>
<tr><td width="50%" valign="top"><img src="docs/screens/demo-05-family.png" alt="Family view on a phone"><br><sub><b>Family view on a phone</b></sub></td><td width="50%" valign="top"><img src="docs/screens/passport-print.png" alt="Printable medicine passport"><br><sub><b>Printable medicine passport</b></sub></td></tr>
</table>

<p align="center">
  <img src="docs/screens/m-scan.png" width="240" alt="Scan on a phone">
  <img src="docs/screens/m-results.png" width="240" alt="Results on a phone">
  <img src="docs/screens/m-status.png" width="240" alt="Status on a phone">
</p>

## Measured results

Every number below comes from a results file in [`eval/`](eval), with a 95% confidence interval because the
samples are small. Real and computer-drawn test images are never mixed. Full methods: **[docs/EVALUATION.md](docs/EVALUATION.md)**.

| What | Result |
| --- | --- |
| Brand read correctly, 40 real medicine photos | **35 / 40 (88%)**, 95% CI 74%–95% |
| Strength read correctly | **24 / 28 (86%)**, 95% CI 69%–94% |
| By photo: clear · glare · cut strip | 19 / 19 · 12 / 14 · 3 / 3 |
| By photo: **printed only in Bangla** | **1 / 4: our weak spot**, being worked on |
| Medical questions to the helper, sent to a pharmacist | **33 / 33** (never answered by the app) |
| Emergencies, sent to the 999 card | **10 / 10** |
| Help search finds the right article first | 95%, 95% CI 88%–98% |
| Computer-drawn benchmark (not real-photo accuracy) | brand 40 / 45; blood-pressure screens 20 / 20 |
| Automated tests | **444 passing**, on every push |

The photo labels were checked against each photo with AI assistance and have not yet been re-checked by a person.

## Safety by design

1. **Rules make every finding.** Language models never create, remove or grade a safety finding. The Applink
   layer calls no model at all.
2. **A clinician confirms before the family sees anything**, by app, USSD or SMS.
3. **No instruction to stop or change a medicine**, anywhere (tested for the SMS and USSD templates too).
4. **Uncertain readings are marked** for a person to check.
5. **Names and phone numbers stay out of models.** Phone numbers are encrypted at rest and masked in the app.
6. **Photos are not kept**; **SMS never names a medicine or illness** unless the person asked in that message.

Details: [docs/SAFETY.md](docs/SAFETY.md) · [docs/APPLINK.md](docs/APPLINK.md).

## Architecture

| Layer | Tools |
| --- | --- |
| Frontend | Next.js 15, React 19, TypeScript, Tailwind CSS 4, next-intl (Bangla + English) |
| Backend | Python 3.12, FastAPI, Pydantic 2, Pydantic-AI, RapidFuzz, NetworkX, SQLite or Postgres |
| Telecom | **Banglalink Applink**: USSD, SMS, OTP, Subscription, CaaS (with a built-in simulator) |
| AI (perception only) | NVIDIA Nemotron vision, OpenRouter free models; multi-provider router with fallbacks |
| Hosting | Render (API and web, Singapore); GitHub Actions for CI and the reminder schedule |
| Quality | pytest (469 tests), ESLint, GitHub Actions |

More: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · [docs/API.md](docs/API.md) · [docs/CONFIGURATION.md](docs/CONFIGURATION.md).

## Quick start

You need Python 3.12+, Node.js 20+ and git.

```bash
git clone https://github.com/Turjo101365/Oshudhsathi_Banglalink_AppQuest2.0.git
cd Oshudhsathi_Banglalink_AppQuest2.0/backend
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
.venv/bin/python scripts/seed_demo.py          # the invented demo household (with demo phone numbers)
.venv/bin/uvicorn app.main:app --port 8000     # API docs at http://localhost:8000/docs
```

```bash
cd Oshudhsathi_Banglalink_AppQuest2.0/frontend
cp .env.example .env.local                     # NEXT_PUBLIC_API_URL=http://localhost:8000
npm ci
npm run dev                                    # http://localhost:3000, then open /phone
```

Without `APPLINK_APP_ID` and `APPLINK_PASSWORD` the Applink layer runs in the simulator. With them, SMS,
Subscription and CaaS go live (`APPLINK_LIVE_APIS`); USSD stays a demo in the simulator and login codes go out
by SMS. Steps and the `GET /applink/smoke` check: [docs/APPLINK.md](docs/APPLINK.md#going-live).

```bash
cd backend && .venv/bin/python -m pytest
```

## Docker

GitHub Actions (`.github/workflows/docker-publish.yml`) builds two images on every push and pushes them to Docker Hub from `main` and from `v*` tags:

| Image | Dockerfile | Port |
|---|---|---|
| `<dockerhub-user>/oushodhsathi-api` | `backend/Dockerfile` (FastAPI) | 8000 |
| `<dockerhub-user>/oushodhsathi-web` | `frontend/Dockerfile` (Next.js standalone) | 3000 |

```bash
docker run -p 8000:8000 -e DEMO_MODE=true -v oushodh-data:/app/var <dockerhub-user>/oushodhsathi-api
docker exec <container> python scripts/seed_demo.py --if-empty      # optional demo household
docker run -p 3000:3000 <dockerhub-user>/oushodhsathi-web
```

The API keeps SQLite in `/app/var` unless `DATABASE_URL` is set. Applink, AI and token settings are passed at run time and never copied into the image. The web image is built for an API at `http://localhost:8000`; for a deployment build it with `--build-arg NEXT_PUBLIC_API_URL=https://your-api --build-arg NEXT_PUBLIC_SITE_URL=https://your-site`.

## Deployment

[`render.yaml`](render.yaml) describes both services (API and web, free plan, Singapore). Pushing to the
deployed branch redeploys. `APPLINK_SCHEDULER=1` sends reminders and alerts in-process;
[`.github/workflows/applink-reminders.yml`](.github/workflows/applink-reminders.yml) also wakes the free API
and calls `POST /applink/run-due` (needs the `APPLINK_CRON_TOKEN` repository secret).

## Limitations

- **No pilot with real families yet.** Every household on the demo site is invented.
- **Applink runs in the simulator** until the app is provisioned on Applink with live credentials; the code
  paths and request shapes are tested against the documented API.
- **USSD is a demo only.** No keyword under Banglalink's shared USSD code 213 was available, so the basic-phone
  menu runs in the `/phone` simulator; live families use SMS to 21213.
- The free API keeps data in SQLite, which resets on restart (the demo re-seeds itself). Set `DATABASE_URL` for real data.
- Packs printed only in Bangla are read correctly 1 time in 4; the evaluation set is small (40 photos).
- Reference tables are seeds that a pharmacist must extend before commercial use.

## Roadmap

1. Applink production approval and a USSD code from Banglalink; a pilot with consenting families and two pharmacists.
2. **Partner pharmacies**: see a family's list over USSD with a family code, for families without a smartphone at all.
3. **B2B**: pharmacy chains, NGOs and insurers sponsoring Family Plans.
4. Better reading of Bangla-only packs; pharmacist review of the interaction and Beers tables.

## Team

| | Name | Role | GitHub |
| --- | --- | --- | --- |
| <img src="frontend/public/team/tanmoy.webp" alt="Tanmoy Chowdhury Turjo" width="96"> | Tanmoy Chowdhury Turjo | Data, evaluation and the Applink layer | [@Turjo101365](https://github.com/Turjo101365) |
| <img src="frontend/public/team/prottoy.webp" alt="Prottoy Saha Dip" width="96"> | Prottoy Saha Dip | Backend and AI | [@ProttoyDip](https://github.com/ProttoyDip) |
| <img src="frontend/public/team/sakin.webp" alt="Sakin" width="96"> | Sakin | Frontend | [@Sakin542](https://github.com/Sakin542) |
| <img src="frontend/public/team/thouhidul.webp" alt="Md. Thouhidul Islam" width="96"> | Md. Thouhidul Islam | Research and testing | [@rakeythouhid](https://github.com/rakeythouhid) |

## Data and licences

- **Code:** MIT, see [`LICENSE`](LICENSE).
- **Brand list:** *Medicinal Products in Bangladesh*, Md Mahmudur Rahman and Md M Khan, University of Dhaka,
  Mendeley Data v1, 2024, [doi:10.17632/zhtvkny53n.1](https://data.mendeley.com/datasets/zhtvkny53n/1), CC BY 4.0.
- **Clinical references:** AGS Beers Criteria 2023; Anticholinergic Cognitive Burden scale (2012); WHO AWaRe 2025
  (CC BY-NC-SA 3.0 IGO, non-commercial); 2021 CKD-EPI equation; FDA Drug Safety Communication (2016); Medsafe NZ
  (2013); STOPP/START v3 (2023). DDInter 2.0 (CC BY-NC-SA 4.0) can be imported but is not shipped.
- **Fonts:** Schibsted Grotesk, Anek Bangla, Instrument Sans and Hind Siliguri (SIL Open Font License).

Every source, its licence and how it is used: [docs/DATA.md](docs/DATA.md).

## Medical disclaimer

OushodhSathi is a pilot service, not a medical device, and it does not give medical advice. Every finding is
confirmed by a registered pharmacist or doctor before a family sees it, in the app, by USSD or by SMS. The demo
household and its phone numbers are invented.

## Acknowledgements

Built for **Banglalink AppQuest 2.0** on **Banglalink Applink**, on top of the OushodhSathi core this team built
earlier (see the [pre-existing work declaration](#pre-existing-work-declaration)).

More: [Applink layer](docs/APPLINK.md) · [MCP server](mcp/README.md) · [contributing](CONTRIBUTING.md) · [security](SECURITY.md).

---

<p align="center"><sub>Part of <a href="https://github.com/Turjo101365">Tanmoy Chowdhury Turjo</a>’s portfolio · <a href="https://turjo-portfolio.onrender.com">turjo-portfolio.onrender.com</a></sub></p>
