"""The Banglalink Applink layer: USSD, SMS, OTP, Subscription (Family Plan) and CaaS.

Everything runs in the simulator here, except the live-client tests, which mock httpx and check the exact
Applink request shape. No model is called anywhere in this layer.
"""
import re
from datetime import datetime, timedelta

import pytest

from app.applink import checks, client, config, phonebook, service, texts
from app.demo_seed import seed_demo

ELDER, CARER = service.DEMO_ELDER, service.DEMO_CAREGIVER
DEMO_BRANDS = ["Napa", "Ace", "Camlodin", "Amdocal", "Angilock", "Clofenac", "Rivotril", "Tryptin", "Comet"]


@pytest.fixture
def demo(store):
    return seed_demo(store)["patient_id"]


def inbox(c, phone):
    return c.get("/applink/sim/inbox", params={"phone": phone}).json()


def last_code(c, phone):
    bodies = [m["body"] for m in inbox(c, phone)]
    return re.findall(r"\b(\d{6})\b", bodies[-1])[0]


def ussd(c, phone, sid, msg="", op="mo-cont"):
    r = c.post("/applink/sim/ussd", json={"phone": phone, "session_id": sid, "operation": op, "message": msg})
    assert r.status_code == 200, r.text
    return r.json()


# ---- templates ------------------------------------------------------------------------------------

def test_templates_never_tell_anyone_to_stop_or_skip():
    every = [texts.menu_main(), texts.reminder("morning"), texts.missed_alert(2), texts.new_finding(), texts.refill(3),
             texts.expiry(2), texts.weekly(10, 14, 2), texts.emergency_alert(), texts.findings(2, 0), texts.help_text(),
             texts.buy_duplicate("paracetamol", ["Napa"]), texts.buy_clear("omeprazole"), texts.buy_other_rule("x"),
             texts.buy_antibiotic("azithromycin")]
    for t in every:
        body = t.replace(texts.SAFETY, "").lower()
        for bad in ("bondho korun", "khaben na", "bad din", "baad din", "kom khan", "beshi khan", "bodlan"):
            assert bad not in body, t


def test_messages_the_service_starts_name_no_medicine():
    started = [texts.reminder("night"), texts.missed_alert(2), texts.new_finding(), texts.refill(3), texts.expiry(1),
               texts.weekly(1, 2, 3), texts.emergency_alert()]
    for t in started:
        assert not any(b.lower() in t.lower() for b in DEMO_BRANDS), t
        assert "pressure" not in t.lower() and "diabet" not in t.lower()


def test_ussd_screens_fit_plain_ascii():
    for t in (texts.menu_main(), texts.checkin_ask("morning"), texts.plan_status(False, "BDT 2 a day")):
        assert t.isascii() and len(t) <= 182


# ---- USSD -----------------------------------------------------------------------------------------

def test_ussd_menu_today_and_checkin(client, store, demo):
    assert "1 Ajker oshudh" in ussd(client, ELDER, "sess-1", op="mo-init")["text"]
    today = ussd(client, ELDER, "sess-1", "1")
    assert "Camlodin 5mg" in today["text"] and "1/3" in today["text"] and not today["final"]
    pages = [today["text"]]
    while "1 Porer" in pages[-1]:
        pages.append(ussd(client, ELDER, "sess-1", "1")["text"])
    assert len(pages) == 3 and all(len(p) <= texts.USSD_MAX and p.isascii() for p in pages)
    assert "1 Ajker oshudh" in ussd(client, ELDER, "sess-1", "0")["text"]
    ask = ussd(client, ELDER, "sess-1", "2")
    assert "kheyechen?" in ask["text"]
    out = ask
    while not out["final"]:
        out = ussd(client, ELDER, "sess-1", "1")
    assert out["text"].startswith("Dhonnobad")
    assert any(e["source"] == "ussd" and e["status"] == "taken" for e in store.list_doses(demo, since="2000-01-01"))


def test_ussd_before_buying_finds_the_duplicate(client, demo):
    ussd(client, ELDER, "sess-2", op="mo-init")
    ussd(client, ELDER, "sess-2", "3")
    out = ussd(client, ELDER, "sess-2", "ACE")
    assert out["final"] and "Paracetamol" in out["text"] and "Napa" in out["text"] and texts.SAFETY in out["text"]


def test_ussd_unknown_number(client, demo):
    out = ussd(client, "01911111111", "sess-3", op="mo-init")
    assert out["final"] and "jukto nei" in out["text"]


def test_ussd_emergency_alerts_the_caregiver(client, demo):
    ussd(client, ELDER, "sess-4", op="mo-init")
    out = ussd(client, ELDER, "sess-4", "9")
    assert "999" in out["text"] and out["final"]
    assert any("Joruri" in m["body"] for m in inbox(client, CARER))


# ---- SMS ------------------------------------------------------------------------------------------

def test_sms_before_buying(client, demo):
    r = client.post("/applink/sim/sms", json={"phone": ELDER, "message": "ACE"}).json()
    assert r["action"] == "buy_duplicate_generic"
    assert "Apnar talikay already Napa" in r["reply"]
    assert inbox(client, ELDER)[-1]["body"] == r["reply"]


def test_sms_bp_goes_to_the_passport(client, store, demo):
    r = client.post("/applink/sim/sms", json={"phone": ELDER, "message": "BP 150 90"}).json()
    assert r["action"] == "bp" and "150/90" in r["reply"]
    assert store.list_bp(demo, limit=1)[-1]["systolic"] == 150
    assert client.post("/applink/sim/sms", json={"phone": ELDER, "message": "BP 50 300"}).json()["reply"] == texts.bp_bad()


def test_two_missed_doses_alert_the_caregiver_once(client, store, demo):
    client.post("/applink/sim/remind", json={"pid": demo, "slot": "morning"})
    assert "Sokal er oshudher somoy" in inbox(client, ELDER)[-1]["body"]
    assert client.post("/applink/sim/sms", json={"phone": ELDER, "message": "2"}).json()["action"] == "dose_missed"
    assert not any("Por por" in m["body"] for m in inbox(client, CARER))
    client.post("/applink/sim/remind", json={"pid": demo, "slot": "noon"})
    later = client.post("/applink/sim/later", json={"pid": demo}).json()  # nobody answered the noon reminder
    assert later["no_reply"] == 1 and later["caregiver_alerted"] is True
    alerts = [m for m in inbox(client, CARER) if "Por por 2 bar" in m["body"]]
    assert len(alerts) == 1 and not any(b in alerts[0]["body"] for b in DEMO_BRANDS)
    assert client.post("/applink/sim/later", json={"pid": demo}).json()["caregiver_alerted"] is False


def test_missed_alert_needs_the_family_plan(client, store, demo):
    client.post("/applink/sim/sms", json={"phone": CARER, "message": "STOP"})
    assert not client_plan(store, demo)
    for slot in ("morning", "noon"):
        client.post("/applink/sim/remind", json={"pid": demo, "slot": slot})
        client.post("/applink/sim/sms", json={"phone": ELDER, "message": "2"})
    assert not any("Por por" in m["body"] for m in inbox(client, CARER))


def client_plan(store, pid):
    return client.plan_active(store, pid)


def test_detailed_reminders_need_a_code_from_the_elders_phone(client, store, demo):
    view = client.get(f"/patients/{demo}/applink").json()
    elder = next(p for p in view["phones"] if p["role"] == "elder")
    carer = next(p for p in view["phones"] if p["role"] == "caregiver")
    assert client.post(f"/patients/{demo}/applink/phones/{carer['id']}/detail", json={"on": True}).status_code == 422
    start = client.post(f"/patients/{demo}/applink/phones/{elder['id']}/detail", json={"on": True}).json()
    done = client.post(f"/patients/{demo}/applink/phones/{elder['id']}/detail",
                       json={"on": True, "reference": start["reference"], "otp": last_code(client, ELDER)}).json()
    assert done["step"] == "done"
    client.post("/applink/sim/remind", json={"pid": demo, "slot": "morning"})
    assert "Camlodin 5mg" in inbox(client, ELDER)[-1]["body"]


# ---- confirmed findings -----------------------------------------------------------------------------

def test_pharmacist_confirm_sends_one_private_sms(client, store, demo):
    pending = [f for f in store.list_flags(demo) if f.status == "pending_review"]
    for f in pending[:2]:
        r = client.post(f"/flags/{f.id}/review", headers={"X-Reviewer-Token": "test-token"},
                        json={"status": "confirmed", "reviewer": "Test"})
        assert r.status_code == 200
    msgs = [m for m in inbox(client, CARER) if "Notun sotorkota" in m["body"]]
    assert len(msgs) == 1 and not any(b in msgs[0]["body"] for b in DEMO_BRANDS)


# ---- OTP: login, linking, consent ---------------------------------------------------------------------

def test_otp_login_recovers_the_household(client, store, demo):
    ref = client.post("/auth/otp/request", json={"phone": "01900000099"}).json()["reference"]
    assert client.post("/auth/otp/verify", json={"reference": ref, "otp": "000000"}).status_code == 422
    r = client.post("/auth/otp/verify", json={"reference": ref, "otp": last_code(client, CARER)}).json()
    assert r["households"][0]["patient_id"] == demo
    assert r["households"][0]["family_key"] == store.family_key(demo)
    # a code works once
    assert client.post("/auth/otp/verify", json={"reference": ref, "otp": last_code(client, CARER)}).status_code == 422


def test_otp_login_does_not_reveal_unknown_numbers(client, demo):
    r = client.post("/auth/otp/request", json={"phone": "01712345678"})
    assert r.status_code == 200 and set(r.json()) >= {"reference", "phone"}
    assert client.post("/auth/otp/verify", json={"reference": r.json()["reference"], "otp": "123456"}).status_code == 422


def _new_household(client):
    r = client.post("/patients", json={"name": "Test Elder", "age": 70, "consent": True}).json()
    return r["id"], {"X-Family-Key": r["family_key"]}


def test_caregiver_link_needs_the_elders_consent(client, store):
    pid, h = _new_household(client)
    s = client.post(f"/patients/{pid}/applink/phones/start", headers=h,
                    json={"phone": "01811000001", "role": "elder", "label": "Abba", "consent": True}).json()
    code = client_codes(store, "+8801811000001")
    assert client.post(f"/patients/{pid}/applink/phones/verify", headers=h,
                       json={"reference": s["reference"], "otp": code}).json()["step"] == "done"
    s = client.post(f"/patients/{pid}/applink/phones/start", headers=h,
                    json={"phone": "01811000002", "role": "caregiver", "label": "Son", "consent": True}).json()
    step = client.post(f"/patients/{pid}/applink/phones/verify", headers=h,
                       json={"reference": s["reference"], "otp": client_codes(store, "+8801811000002")[-6:]}).json()
    assert step["step"] == "elder_consent"
    view = client.get(f"/patients/{pid}/applink", headers=h).json()
    assert [p["status"] for p in view["phones"] if p["role"] == "caregiver"] == ["pending_consent"]
    done = client.post(f"/patients/{pid}/applink/phones/verify", headers=h,
                       json={"reference": step["reference"], "otp": client_codes(store, "+8801811000001")[-6:]}).json()
    assert done["step"] == "done"
    assert [p["status"] for p in done["phones"] if p["role"] == "caregiver"] == ["active"]
    assert all("•" in p["phone"] for p in done["phones"])  # the family app only sees masked numbers


def client_codes(store, phone):
    """The newest one-time code the simulator 'sent' to this number."""
    body = client.outbox(store, phone=phone)[-1]["body"]
    return re.findall(r"\d{6}", body)[-1]


def test_simulator_cannot_drive_a_real_households_phone(client, store):
    pid, h = _new_household(client)
    phonebook.link(store, pid, "+8801811000009", "elder", None, "test")
    r = client.post("/applink/sim/sms", json={"phone": "01811000009", "message": "1"})
    assert r.status_code == 404
    assert client.post("/applink/sim/sms", headers=h, json={"phone": "01811000009", "message": "1"}).status_code == 200


# ---- Family Plan and CaaS --------------------------------------------------------------------------------

def test_family_plan_and_paid_review(client, store, demo):
    view = client.get(f"/patients/{demo}/applink").json()
    assert view["plan_active"] and view["mode"] == "simulator"
    carer = next(p for p in view["phones"] if p["role"] == "caregiver")
    off = client.post(f"/patients/{demo}/applink/plan", json={"phone_id": carer["id"], "on": False}).json()
    assert off["plan_active"] is False
    pay = client.post(f"/patients/{demo}/applink/payments", json={"purpose": "review", "phone_id": carer["id"]}).json()
    assert pay["status"] == "otp_sent" and pay["amount"] == "30.00"
    assert client.post(f"/patients/{demo}/applink/payments/{pay['id']}/verify", json={"otp": "000000"}).status_code == 422
    paid = client.post(f"/patients/{demo}/applink/payments/{pay['id']}/verify", json={"otp": last_code(client, CARER)}).json()
    assert paid["status"] == "paid"


# ---- the schedule --------------------------------------------------------------------------------------

def test_run_due_sends_each_reminder_once(store, demo):
    at = datetime.combine(datetime.now(checks.DHAKA).date(), checks.slot_time("morning"), checks.DHAKA) + timedelta(minutes=5)
    first = service.run_due(store, at)
    assert first["reminders"] == 1
    assert service.run_due(store, at)["reminders"] == 0


def test_run_due_endpoint_needs_a_token(client, demo, monkeypatch):
    assert client.post("/applink/run-due").status_code == 401
    monkeypatch.setenv("APPLINK_CRON_TOKEN", "cron-secret")
    assert client.post("/applink/run-due", headers={"X-Cron-Token": "cron-secret"}).status_code == 200


# ---- pharmacist 2-step login ----------------------------------------------------------------------

def test_reviewer_otp(client, store, monkeypatch):
    monkeypatch.setenv("REVIEWER_OTP", "1")
    acct, token = store.create_reviewer("Ph. Test", "pharmacist", "P-1")
    assert client.get("/reviewer/me", headers={"X-Reviewer-Token": token}).status_code == 200  # no phone yet
    client.put(f"/admin/reviewers/{acct.id}/phone", headers={"X-Admin-Token": "test-admin"}, json={"phone": "01811000077"})
    assert client.get("/reviewer/me", headers={"X-Reviewer-Token": token}).status_code == 401
    start = client.post("/reviewer/otp/request", headers={"X-Reviewer-Token": token}).json()
    assert start["required"]
    r = client.post("/reviewer/otp/verify", headers={"X-Reviewer-Token": token},
                    json={"reference": start["reference"], "otp": client_codes(store, "+8801811000077")})
    session = r.json()["session_token"]
    assert client.get("/reviewer/me", headers={"X-Reviewer-Token": session}).json()["name"] == "Ph. Test"


# ---- live client: the exact Applink request shape ------------------------------------------------------

class _Resp:
    def __init__(self, data):
        self._d = data

    def json(self):
        return self._d


def test_live_sms_and_otp_request_shape(store, monkeypatch):
    monkeypatch.setenv("APPLINK_APP_ID", "APP_000001")
    monkeypatch.setenv("APPLINK_PASSWORD", "secret")
    monkeypatch.setenv("APPLINK_LIVE_APIS", "sms,otp")
    calls = []

    def fake_post(url, json, timeout, headers):
        calls.append((url, json))
        if url.endswith("/otp/request"):
            return _Resp({"statusCode": "S1000", "referenceNo": "R123"})
        if url.endswith("/otp/verify"):
            return _Resp({"statusCode": "S1000", "subscriptionStatus": "REGISTERED"})
        return _Resp({"statusCode": "S1000", "requestId": "1"})

    monkeypatch.setattr(client.httpx, "post", fake_post)
    assert config.live()
    client.send_sms(store, "+8801811000001", "hello", "test")
    url, body = calls[-1]
    assert url == "https://api.applink.com.bd/sms/send"
    assert body["applicationId"] == "APP_000001" and body["password"] == "secret"
    assert body["destinationAddresses"] == ["tel:8801811000001"] and body["version"] == "1.0"
    otp = client.otp_request(store, "+8801811000001", "login")
    assert calls[-1][1]["subscriberId"] == "tel:8801811000001"
    client.otp_verify(store, otp["reference"], "123456")
    assert calls[-1][1] == {"applicationId": "APP_000001", "password": "secret", "referenceNo": "R123", "otp": "123456"}
    assert client.outbox(store)[-1]["body"] is None  # live bodies are not kept


def test_webhook_checks_the_application_id(client, demo, monkeypatch):
    monkeypatch.setenv("APPLINK_APP_ID", "APP_000001")
    monkeypatch.setenv("APPLINK_MODE", "simulator")
    bad = client.post("/applink/sms/receive", json={"applicationId": "OTHER", "sourceAddress": "tel:8801900000068", "message": "1"})
    assert bad.status_code == 403
    ok = client.post("/applink/ussd/receive", json={"applicationId": "APP_000001", "sourceAddress": "tel:8801900000068",
                                                    "sessionId": "abc123", "ussdOperation": "mo-init", "message": "*213*68#"})
    assert ok.json()["statusCode"] == "S1000"


def test_demo_household_is_never_sent_live(store, demo, monkeypatch):
    monkeypatch.setenv("APPLINK_APP_ID", "APP_000001")
    monkeypatch.setenv("APPLINK_PASSWORD", "secret")
    monkeypatch.setattr(client.httpx, "post", lambda *a, **k: pytest.fail("demo must not call Applink"))
    service.sms(store, ELDER, "ACE")
    assert client.outbox(store, phone=ELDER)[-1]["provider"] == "simulator"


def test_outbound_ip_admin_only(client, monkeypatch):
    import httpx

    class R:
        status_code = 200
        text = "203.0.113.7\n"

    monkeypatch.setenv("ADMIN_TOKEN", "adm")
    monkeypatch.setattr(httpx, "get", lambda *a, **k: R())
    assert client.get("/applink/outbound-ip").status_code in (401, 403)
    r = client.get("/applink/outbound-ip?tries=3", headers={"X-Admin-Token": "adm"})
    assert r.status_code == 200 and r.json()["ips"] == ["203.0.113.7"]


def test_sms_mentions_ussd_only_when_live(monkeypatch):
    from app.applink import texts

    sms = lambda: [texts.reminder("morning"), texts.missed_alert(2), texts.new_finding(), texts.refill(5),
                   texts.expiry(2), texts.help_text()]
    monkeypatch.delenv("APPLINK_USSD_ENABLED", raising=False)
    assert all("*213*" not in t and "app e dekhun" in t for t in sms()[:5])
    assert "*213*" not in sms()[5]
    assert all(len(t) <= 160 and t.isascii() for t in sms())
    monkeypatch.setenv("APPLINK_USSD_ENABLED", "1")
    assert all("*213*" in t for t in sms())


def _live(monkeypatch, replies):
    """Live credentials and a fake Applink: `replies` maps an API path to its JSON answer."""
    monkeypatch.setenv("APPLINK_APP_ID", "APP_000001")
    monkeypatch.setenv("APPLINK_PASSWORD", "secret")
    calls = []

    def fake_post(url, json, timeout, headers):
        path = url.removeprefix("https://api.applink.com.bd")
        calls.append((path, json))
        if path not in replies:
            pytest.fail(f"unexpected Applink call {path}")
        r = replies[path]
        if isinstance(r, Exception):
            raise r
        return _Resp(r)

    monkeypatch.setattr(client.httpx, "post", fake_post)
    return calls


def test_only_provisioned_apis_go_live(client, store, monkeypatch):
    _live(monkeypatch, {})
    modes = client.get("/applink/status").json()["api_modes"]
    assert modes == {"sms": "applink", "ussd": "simulator", "otp": "simulator", "subscription": "applink", "caas": "applink"}
    assert client.get("/applink/status").json()["otp_via"] == "applink-sms"
    monkeypatch.setenv("APPLINK_LIVE_APIS", "sms, USSD ,bogus")
    assert config.live_apis() == {"sms", "ussd"}
    monkeypatch.setenv("APPLINK_MODE", "simulator")
    assert config.live_apis() == frozenset()


def test_otp_goes_as_plain_sms_without_the_otp_api(store, monkeypatch):
    from app.applink import client as al

    calls = _live(monkeypatch, {"/sms/send": {"statusCode": "S1000", "requestId": "9"}})
    otp = al.otp_request(store, "+8801811000001", "login")
    assert otp["provider"] == "applink-sms" and not otp["simulated"]
    (path, body), = calls
    assert path == "/sms/send" and body["destinationAddresses"] == ["tel:8801811000001"]
    code = re.findall(r"\b(\d{6})\b", body["message"])[0]
    assert all(r["body"] is None for r in al.outbox(store))  # the code is never stored
    with pytest.raises(al.OtpFailed):
        al.otp_verify(store, otp["reference"], "000000" if code != "000000" else "111111")
    assert al.otp_verify(store, otp["reference"], code)["phone"] == "+8801811000001"
    assert len(calls) == 1  # verified locally, no /otp/verify


def test_otp_by_sms_fails_loudly(store, monkeypatch):
    from app.applink import client as al

    _live(monkeypatch, {"/sms/send": {"statusCode": "E1343", "statusDetail": "not whitelisted"}})
    with pytest.raises(al.ApplinkError) as e:
        al.otp_request(store, "+8801811000001", "login")
    assert e.value.code == "E1343" and "test list" in al.hint("E1343")


def test_already_subscribed_counts_as_on(store, monkeypatch):
    from app.applink import client as al

    _live(monkeypatch, {"/subscription/send": {"statusCode": "E1351", "statusDetail": "already registered"},
                        "/subscription/getSubscriberChargingInfo": {
                            "statusCode": "S1000", "subscriberInfo": [{"subscriberId": "x", "subscriptionStatus": "UNREGISTERED"}]}})
    assert al.subscribe(store, "+8801811000001", 7, True)["status"] == "REGISTERED"
    assert al.plan_active(store, 7)
    assert al.subscription_lookup(store, "+8801811000001", 7) == "UNREGISTERED"
    assert not al.plan_active(store, 7)


def test_caas_verify_timeout_waits_for_the_notification(store, demo, monkeypatch):
    import httpx
    from app.applink import client as al

    _live(monkeypatch, {"/caas/direct/debit": {"statusCode": "P1003", "requestCorrelator": "C1"},
                        "/caas/otp/verify": httpx.ReadTimeout("slow")})
    pay = al.caas_debit(store, demo, "+8801811000001", "review", "30.00")
    assert pay["status"] == "otp_sent"
    pay = al.caas_verify(store, pay, "123456")
    assert pay["status"] == "checking"
    assert al.caas_verify(store, pay, "123456")["status"] == "checking"  # never asked twice
    assert al.caas_notified(store, pay["external_trx_id"], "S1000", "T9")
    assert al.get_payment(store, pay["id"])["status"] == "paid"


def test_smoke_is_admin_only_and_explains_errors(client, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "adm")
    h = {"X-Admin-Token": "adm"}
    assert client.get("/applink/smoke").status_code in (401, 403)
    assert client.get("/applink/smoke", headers=h).json()["ok"] is False  # no credentials yet
    calls = _live(monkeypatch, {"/subscription/query-base": {"statusCode": "E1303", "statusDetail": "host"}})
    r = client.get("/applink/smoke", headers=h).json()
    assert r["ok"] is False and r["statusCode"] == "E1303" and "IP" in r["hint"]
    assert calls == [("/subscription/query-base", {"applicationId": "APP_000001", "password": "secret"})]
    _live(monkeypatch, {"/subscription/query-base": {"statusCode": "S1000", "baseSize": "4"}})
    r = client.get("/applink/smoke", headers=h).json()
    assert r["ok"] and r["base_size"] == "4" and r["live_apis"] == ["caas", "sms", "subscription"]


def test_sms_unsub_keyword(store, demo):
    assert service.sms(store, CARER, "sathi unsub")["action"] == "unsubscribe"


# ---- which dose an answer belongs to ---------------------------------------------------------------------

def _at(day, hhmm):
    return datetime.combine(day, datetime.strptime(hhmm, "%H:%M").time(), checks.DHAKA)


def _approve(store, pid, when):
    store._exec("UPDATE items SET schedule_approved_at = ? WHERE patient_id = ? AND schedule_approved_at IS NOT NULL",
                (when.isoformat(), pid))


def test_an_answer_after_midnight_belongs_to_last_night(store, demo):
    today = datetime.now(checks.DHAKA).date()
    yesterday = today - timedelta(days=1)
    _approve(store, demo, _at(today - timedelta(days=5), "10:00"))
    store._exec("DELETE FROM dose_events WHERE patient_id = ?", (demo,))
    assert checks.current_slot(store, demo, _at(today, "00:20")) == (yesterday.isoformat(), "night")
    checks.record_slot(store, demo, yesterday.isoformat(), "night", "taken", "sms")
    # last night is answered and this morning's time has not come: nothing may be written down as taken
    assert checks.current_slot(store, demo, _at(today, "00:25")) is None
    assert checks.current_slot(store, demo, _at(today, "08:05")) == (today.isoformat(), "morning")


def test_no_answer_is_kept_for_a_night_before_the_plan_was_approved(store, demo):
    today = datetime.now(checks.DHAKA).date()
    store._exec("DELETE FROM dose_events WHERE patient_id = ?", (demo,))
    _approve(store, demo, _at(today - timedelta(days=1), "22:00"))
    assert checks.current_slot(store, demo, _at(today, "00:20")) is None


def test_weekly_numbers_count_only_doses_that_were_due(store, demo):
    friday = datetime.now(checks.DHAKA).date() - timedelta(days=7)
    store._exec("DELETE FROM dose_events WHERE patient_id = ?", (demo,))
    items = [it for it in store.list_items(demo, confirmed_only=True) if service.counts(it) and it.schedule_approved_at]
    morning = sum("morning" in it.schedule for it in items)
    noon = sum("noon" in it.schedule for it in items)
    _approve(store, demo, _at(friday, "07:00"))
    # approved this morning, sent at 18:00: tonight's doses and the six days before the plan do not count
    assert service.weekly_numbers(store, demo, _at(friday, "18:00"))[:2] == (0, morning + noon)
    checks.record_slot(store, demo, friday.isoformat(), "morning", "taken", "sms")
    assert service.weekly_numbers(store, demo, _at(friday, "18:00"))[:2] == (morning, morning + noon)


def test_weekly_numbers_leave_out_a_stopped_medicine(store, demo):
    friday = datetime.now(checks.DHAKA).date() - timedelta(days=7)
    store._exec("DELETE FROM dose_events WHERE patient_id = ?", (demo,))
    _approve(store, demo, _at(friday - timedelta(days=30), "10:00"))
    for back in range(7):
        for slot in checks.SLOTS:
            checks.record_slot(store, demo, (friday - timedelta(days=back)).isoformat(), slot, "taken", "sms")
    taken, expected, _ = service.weekly_numbers(store, demo, _at(friday, "18:00"))
    assert taken == expected
    gone = next(it for it in store.list_items(demo, confirmed_only=True) if service.counts(it) and it.schedule_approved_at)
    store._exec("UPDATE items SET stopped = ? WHERE id = ?", (True, gone.id))
    after, due, _ = service.weekly_numbers(store, demo, _at(friday, "18:00"))
    assert after == due == taken - 7 * len(gone.schedule)


def test_report_and_weekly_email_show_the_recorded_doses(store, demo):
    from app import notify
    from app.household import build_weekly_report
    today = datetime.now(checks.DHAKA).date()
    store._exec("DELETE FROM dose_events WHERE patient_id = ?", (demo,))
    store._exec("DELETE FROM bp_readings WHERE patient_id = ?", (demo,))
    _approve(store, demo, _at(today - timedelta(days=30), "10:00"))
    checks.record_slot(store, demo, (today - timedelta(days=1)).isoformat(), "morning", "taken", "sms")
    taken, due, _ = service.weekly_numbers(store, demo, checks.dhaka_now())
    assert 0 < taken < due
    for back in (1, 20, 40):
        store.add_bp(demo, (today - timedelta(days=back)).isoformat(), 130, 80)
    report = build_weekly_report(store, demo)
    assert report["doses"] == {"scheduled": due, "taken": taken}  # the demo household has no invented numbers either
    assert len(report["bp"]["readings"]) == 3 and report["bp"]["this_week"] == 1
    _, text = notify.weekly(demo, report)
    assert f"Doses recorded as taken: {taken} of {due}" in text and "Blood pressure readings: 1\n" in text
    assert "Doses recorded" not in notify.weekly(demo, {**report, "doses": None})[1]
