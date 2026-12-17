"""Applink settings, read from the environment each time (so tests can change them).

Without APPLINK_APP_ID and APPLINK_PASSWORD everything runs in the simulator: the same code paths, but
"sent" messages land in the applink_outbox table, where the /phone demo page shows them.
"""
from __future__ import annotations

import os

BASE_URL_DEFAULT = "https://api.applink.com.bd"


def env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def live() -> bool:
    """Real Applink calls: credentials present and the simulator not forced."""
    return bool(env("APPLINK_APP_ID") and env("APPLINK_PASSWORD")) and env("APPLINK_MODE").lower() != "simulator"


ALL_APIS = ("sms", "ussd", "otp", "subscription", "caas")
# What our Applink app is provisioned for. USSD was left out (no 3-digit keyword was free on 213) and the OTP
# API was not requested: login codes go out as a plain SMS instead (client.otp_request).
LIVE_APIS_DEFAULT = "sms,subscription,caas"


def live_apis() -> frozenset[str]:
    """The Applink APIs that make real calls. The others stay in the simulator even with credentials."""
    if not live():
        return frozenset()
    raw = env("APPLINK_LIVE_APIS", LIVE_APIS_DEFAULT).lower()
    return frozenset(a for a in (x.strip() for x in raw.split(",")) if a in ALL_APIS)


def api_live(api: str) -> bool:
    return api in live_apis()


def base_url() -> str:
    return env("APPLINK_BASE_URL", BASE_URL_DEFAULT).rstrip("/")


def ussd_code() -> str:
    """The short code families dial, shown in every SMS (set to the code Applink provisions)."""
    return env("APPLINK_USSD_CODE", "*213*68#")


def ussd_enabled() -> bool:
    """Whether the app has a live USSD code on Applink. Off by default: SMS then points to the family app
    instead of a code that would not answer. The /phone simulator keeps its USSD menu either way."""
    return env("APPLINK_USSD_ENABLED", "").lower() in ("1", "true", "yes")


def sms_keyword() -> str:
    return env("APPLINK_SMS_KEYWORD", "SATHI")


def sms_short_code() -> str:
    """The shared Applink SMS short code: an SMS reaches us only when it starts with the keyword."""
    return env("APPLINK_SMS_SHORT_CODE", "21213")


def price(name: str, default: str) -> str:
    return env(f"APPLINK_PRICE_{name.upper()}", default)


PRICES = {"review": "30.00", "passport_card": "50.00"}  # BDT, overridable per purpose
FAMILY_PLAN_TEXT = {"bn": "দিনে ২ টাকা", "en": "BDT 2 a day"}

# When the SMS reminder for each approved time goes out (Bangladesh time). Night stays before the 21:00
# quiet hour that the check-in calls also respect.
REMINDER_TIMES = {"morning": "08:00", "noon": "14:00", "night": "20:30"}
NO_REPLY_AFTER_MINUTES = 180  # a reminder nobody answered for 3 hours counts as "no reply"
MISSED_IN_A_ROW = 2           # this many missed or unanswered doses in a row alert the caregiver
OTP_TTL_MINUTES = 5
OTP_MAX_ATTEMPTS = 5
