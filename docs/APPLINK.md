# The Banglalink Applink layer (AppQuest 2.0)

OushodhSathi on any phone. This is the work built during **Banglalink AppQuest 2.0** on top of the
pre-existing OushodhSathi core (see [Pre-existing work](../README.md#pre-existing-work-declaration)). Code:
[`backend/app/applink/`](../backend/app/applink) and [`backend/app/applink_api.py`](../backend/app/applink_api.py);
tests: [`backend/tests/test_applink.py`](../backend/tests/test_applink.py); demo page: `/phone`.

All five Applink APIs are used. Base URL `https://api.applink.com.bd`, credentials (`applicationId`,
`password`) in the JSON body, success is `statusCode: "S1000"` (a CaaS debit answers `P1003`, "OTP sent").

| API | Where it is used |
| --- | --- |
| **USSD** | The menu on a basic phone: today's medicines, the 1 / 2 / 9 daily check-in (replaces the simulated phone call), a check before buying, BP, Family Plan, emergency |
| **SMS** | Dose reminders and 1 / 2 replies; a caregiver alert after two missed or unanswered doses; "a confirmed finding is waiting" after a pharmacist confirms; refill, expiry and weekly SMS; `ACE` before-buying checks; `BP 150 90` |
| **OTP** | Phone-number login and lost-link recovery; the older person's consent code before a caregiver is linked; opt-in medicine names in reminders; the pharmacist's 2-step login |
| **Subscription** | The **Family Plan**: reminders, caregiver alerts and the weekly report |
| **CaaS** | Pay-per-pharmacist-review of a new prescription; a printed medicine passport card |

## Safety and privacy rules (unchanged from the core, plus two for SMS)

1. **No model anywhere in this layer.** Every reply is a fixed template ([`texts.py`](../backend/app/applink/texts.py))
   filled from the rules engine's and the reviewer's own data. The before-buying check runs the **same
   deterministic rules engine** (`rules.run_rules`) on the household's confirmed list plus the typed brand.
2. **SMS the service starts never names a medicine or an illness** (a family phone is often shared). It says
   something is waiting and how to see it: *"Notun sotorkota ache... Dekhte \*213\*68# dial korun."* Names appear
   only on the USSD screen of a linked number, in a reply to a question the person just asked, or in reminders
   the older person turned on with a code from their own phone.
3. Only **pharmacist-confirmed** findings are announced, and every finding message ends with
   *"Daktar er sathe kotha na bole kono oshudh bondho ba bodlaben na."* Nothing tells anyone to stop, skip or change a medicine (tested).
4. Phone numbers are encrypted at rest, looked up by a keyed hash, masked in the app and never sent to a model.
5. The invented demo household is **always** simulated: a demo can never text a real number.

## USSD menu tree

Plain ASCII (encoding `440`), Banglish, one page at most 182 characters.

```
*213*68#  (mo-init, from a linked number; an unknown number gets "not linked" and the session ends)
OushodhSathi
1 Ajker oshudh ─────► "Ajker oshudh 1/3 / Sokal: Napa 500mg, Camlodin 5mg ... / 1 Porer 0 Fire"
                       (one page per approved time: morning, noon, night)
2 Dose check-in ────► "Sokal er oshudh kheyechen? 1 Kheyechi 2 Khaini 9 Joruri"
                       → one question per approved time that has come → dose_events (source=ussd)
                       → "Dhonnobad. Likhe rakhlam: 1 bar kheyechen, 1 bar khanni."  → missed-dose check
3 Kenar age check ──► "Je oshudh kinben tar naam likhun"  → ACE
                       → "Paracetamol. Apnar talikay already Napa, Ace (paracetamol) ache. ... Kenar age pharmacist ke dekhan."
4 Sotorkota ────────► "2 ta sotorkota pharmacist confirm korechen. Bistarito poribarer app e ..."  (counts only)
5 BP likhun ────────► "150 90" → passport (bp_readings, source=sms)
6 Family Plan ──────► "1 Chalu korun / 2 Bondho korun"  → subscription/send action 1 / 0
9 Joruri ───────────► "Ekhoni 999 e phone korun ..."  + an SMS to every caregiver + the alert webhook
```

## SMS

| Who | Text (example) | When |
| --- | --- | --- |
| Older person → service | `1` / `2` (`YES`/`NO`) | Answers the open reminder (else the latest approved time today) |
| Older person → service | `ACE`, `CHECK Seclo` | Before-buying check (reply names the medicine: it was asked for) |
| Older person → service | `BP 150 90` | Saved to the passport |
| Anyone linked → service | `STOP` / `START` / `HELP` / `9` | Family Plan off / on, help, emergency |
| Service → older person | *OushodhSathi: Sokal er oshudher somoy. Kheye thakle 1, na khele 2 reply korun.* | 08:00 / 14:00 / 20:30 at the approved times (Family Plan) |
| Service → caregivers | *Por por 2 bar oshudh khaoar khobor pawa jayni. Ekbar phone kore khoj nin.* | Two missed or unanswered (3 h) doses in a row, once per streak |
| Service → all linked | *Notun sotorkota ache, pharmacist confirm korechen. Dekhte \*213\*68# dial korun.* | A pharmacist confirms a finding (once a day) |
| Service → caregivers | refill in N days · N strips expire in 30 days · weekly summary | Daily 10:00 · weekly · Friday 18:00 |

## API flows

```mermaid
sequenceDiagram
    participant E as Older person (basic phone)
    participant A as Banglalink Applink
    participant S as OushodhSathi API
    participant C as Caregiver phone
    E->>A: dials *213*68#
    A->>S: POST /applink/ussd/receive (mo-init, sessionId)
    S->>A: POST /ussd/send (mt-cont: menu)
    E->>A: 2 (check-in) ... 2 (not taken)
    A->>S: POST /applink/ussd/receive (mo-cont)
    S->>S: dose_events; missed_streak() >= 2 ?
    S->>A: POST /sms/send to caregivers (no medicine names)
    A->>C: "Por por 2 bar oshudh ..."
    Note over S: Pharmacist confirms a finding in /review
    S->>A: POST /sms/send "Notun sotorkota ache, *213*68# dial korun"
```

```mermaid
sequenceDiagram
    participant F as Family app
    participant S as OushodhSathi API
    participant A as Applink
    F->>S: POST /patients/{id}/applink/phones/start (caregiver number)
    S->>A: POST /otp/request (caregiver)
    F->>S: .../phones/verify (code) → caregiver number proven
    S->>A: POST /otp/request (older person's phone: consent)
    F->>S: .../phones/verify (older person's code) → caregiver linked
    F->>S: POST /patients/{id}/applink/plan → A: /subscription/send action 1
    A-->>S: POST /applink/subscription/notify (REGISTERED)
    F->>S: POST /patients/{id}/applink/payments (review) → A: /caas/direct/debit (P1003)
    F->>S: .../payments/{pid}/verify (code) → A: /caas/otp/verify (S1000)
```

## Endpoints registered with Applink

Append `?token=<APPLINK_WEBHOOK_TOKEN>` to each URL you register:

| Applink setting | URL |
| --- | --- |
| USSD receive (only if USSD is added later) | `https://oushodhsathi-api-aeg0.onrender.com/applink/ussd/receive` |
| SMS receive | `https://oushodhsathi-api-aeg0.onrender.com/applink/sms/receive` |
| SMS delivery report | `https://oushodhsathi-api-aeg0.onrender.com/applink/sms/report` |
| Subscription notification | `https://oushodhsathi-api-aeg0.onrender.com/applink/subscription/notify` |
| CaaS charging notification | `https://oushodhsathi-api-aeg0.onrender.com/applink/caas/notify` |

## Going live

The Applink app (`OSathi`) is provisioned for **SMS** (short code 21213, keyword `sathi`), **Subscription**
and **CaaS**. USSD was left out: no 3-digit keyword under the shared code 213 was free. The OTP API was not
requested. So `APPLINK_LIVE_APIS` defaults to `sms,subscription,caas`, and:

- **USSD** stays in the `/phone` simulator as a demo of the basic-phone menu. SMS never mentions a USSD code
  unless `APPLINK_USSD_ENABLED=1`.
- **Login and consent codes** are made by the server (6 digits, stored only as a hash, 5 tries, 5 minutes)
  and sent as a plain SMS (provider `applink-sms`). With `otp` in `APPLINK_LIVE_APIS` they go through the
  Applink OTP API instead, with no other change.
- The demo household is always simulated, whatever the settings.

Steps once Applink sends the credentials:

1. Set `APPLINK_APP_ID` and `APPLINK_PASSWORD` on the API service (keep `APPLINK_SMS_KEYWORD=sathi`).
2. Call `GET /applink/smoke` with `X-Admin-Token`. It calls `subscription/query-base`, which sends and charges
   nothing. `ok: true` means live. `E1313` = wrong id or password; `E1303` = the host address on Applink is
   not this server (`GET /applink/outbound-ip` lists the server's IPs).
3. `GET /applink/status` shows each API's mode (`api_modes`) and how codes go out (`otp_via`).
4. Link a number that is on Applink's test list (in limited production other numbers get `E1343`) and text
   `sathi help` to 21213.

What the code does with Applink's answers:

| Case | Handling |
| --- | --- |
| `E1351` on subscribe (already registered) | Counted as on the Family Plan |
| A Subscription notification was missed | `POST /patients/{pid}/applink/plan/refresh` asks `subscription/getSubscriberChargingInfo` |
| No answer to `caas/otp/verify` | Payment shows `checking`; it is never asked again, and the CaaS notification settles it |
| `E1343`, `E1326`, `E1850`, `E1851`, `E1318` and similar | Shown to the family in plain English and Bangla |
| `STOP`, `UNSUB`, `BONDHO` by SMS | Leaves the Family Plan |

All settings: [CONFIGURATION.md](CONFIGURATION.md).

## Business model (summary for the proposal)

- **Free for every family:** the USSD menu, the before-buying check, emergency alerts, "a confirmed finding is waiting".
- **Family Plan (Applink Subscription), about BDT 2 a day:** SMS dose reminders, caregiver missed-dose alerts,
  refill and expiry reminders, weekly SMS report. Paid by the caregiver (often a son or daughter in a city or abroad).
- **Pay-per-use (Applink CaaS):** a pharmacist review of a new prescription (BDT 30), a printed passport card (BDT 50).
- **Next (B2B):** partner pharmacies see a family's list from a family code over USSD; pharmacy chains, NGOs
  and insurers sponsor Family Plans for their members.
