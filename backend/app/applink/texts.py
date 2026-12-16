"""Every word the Applink layer sends: fixed templates, no model.

USSD menus use plain ASCII (Applink encoding 440), so the Bangla is written in Latin letters (Banglish),
the way most Bangladeshi basic-phone users text. SMS uses the same style so it shows on every handset.

Privacy (a family phone is often shared): an SMS the service starts never names a medicine or an illness.
It says that something is waiting and how to see it (dial the USSD code). Medicine names only appear on
the USSD screen of the linked number, or in an SMS reply to a question the person just asked (the
before-buying check), or when the older person turned on detailed reminders after an OTP.
Nothing here tells anyone to stop, start, skip or change a medicine.
"""
from __future__ import annotations

from .config import sms_keyword, sms_short_code, ussd_code, ussd_enabled

SAFETY = "Daktar er sathe kotha na bole kono oshudh bondho ba bodlaben na."
SLOT_BN = {"morning": "Sokal", "noon": "Dupur", "night": "Rat"}
BRAND = "OushodhSathi"


def dial() -> str:
    """Where to see the details: the USSD menu when it is live, otherwise the family app."""
    return f"Dekhte {ussd_code()} dial korun." if ussd_enabled() else "Bistarito app e dekhun."


def cmd(word: str) -> str:
    """How to send a command: the short code is shared, so every SMS starts with our keyword."""
    return f"{sms_keyword()} {word}"


def answer() -> str:
    return f"Kheye thakle {cmd('1')}, na khele {cmd('2')} likhe {sms_short_code()} e pathan."


# ---- USSD ------------------------------------------------------------------------------------------

def menu_main() -> str:
    return (f"{BRAND}\n1 Ajker oshudh\n2 Dose check-in\n3 Kenar age check\n4 Sotorkota\n5 BP likhun\n"
            "6 Family Plan\n9 Joruri")


def unknown_number() -> str:
    return (f"{BRAND}: Ei number kono talikay jukto nei. Poribarer smartphone theke app e "
            "'Phone o Family Plan' e number jog korun.")


def bad_choice() -> str:
    return "Bhul number. Abar chesta korun.\n" + menu_main()


USSD_MAX = 182  # one USSD page


def today_page(slot: str, names: list[str], page: int, pages: int) -> str:
    """One time of day per USSD page, cut to fit; 1 = next page, 0 = back to the menu."""
    head = f"Ajker oshudh {page}/{pages}\n{SLOT_BN[slot]}: "
    tail = "\n1 Porer 0 Fire" if page < pages else "\n0 Fire jan"
    room = USSD_MAX - len(head) - len(tail)
    body = ", ".join(names)
    if len(body) > room:
        body = body[: room - 3].rsplit(",", 1)[0] + "..."
    return head + body + tail


def today_none(waiting: int) -> str:
    tail = f" {waiting} ta oshudher somoy pharmacist dekhchen." if waiting else ""
    return f"Ajker kono anumodito talika nei.{tail}\n0 Fire jan"


def checkin_ask(slot: str) -> str:
    return f"{SLOT_BN[slot]} er oshudh kheyechen?\n1 Kheyechi\n2 Khaini\n9 Joruri"


def checkin_done(taken: int, missed: int) -> str:
    return f"Dhonnobad. Likhe rakhlam: {taken} bar kheyechen, {missed} bar khanni. Proshno thakle pharmacist ke jiggesh korun."


def checkin_nothing() -> str:
    return "Ekhon check-in er kono anumodito somoy nei. Dhonnobad."


def brand_ask() -> str:
    return "Je oshudh kinben tar naam likhun (jemon: Ace)"


def bp_ask() -> str:
    return "BP likhun, upor tarpor nicher sonkhya (jemon: 150 90)"


def bp_saved(sys_: int, dia: int) -> str:
    return f"BP {sys_}/{dia} passport e rakha holo. Dhonnobad."


def bp_bad() -> str:
    return "BP bujhte parini. Likhun: BP 150 90"


def findings(n_confirmed: int, n_pending: int) -> str:
    if n_confirmed:
        return (f"{n_confirmed} ta sotorkota pharmacist confirm korechen. Bistarito poribarer app e ba pharmacist er kache. "
                f"{SAFETY}")
    if n_pending:
        return "Pharmacist ekhono talika dekhchen. Confirm hole SMS paben."
    return "Ekhon kono sotorkota nei."


def emergency() -> str:
    return "Ekhoni 999 e phone korun ba kacher haspatal e jan. Poribarke janano hocche."


def plan_status(active: bool, price: str) -> str:
    if active:
        return "Family Plan chalu ache: dose reminder, miss alert, weekly report.\n2 Bondho korun\n0 Fire jan"
    return f"Family Plan ({price}): dose reminder, miss alert, weekly report.\n1 Chalu korun\n0 Fire jan"


def plan_on() -> str:
    return "Family Plan chalu korar onurodh pathano holo. Nischit korte operator er SMS e reply din."


def plan_off() -> str:
    return "Family Plan bondho kora holo."


# ---- before buying (USSD and SMS) --------------------------------------------------------------------

def buy_not_found(query: str) -> str:
    return f"'{query[:24]}' talikay pelam na. Banan dekhe abar pathan, ba kenar age pharmacist ke dekhan."


def buy_duplicate(generic: str, have: list[str]) -> str:
    owned = ", ".join(have[:3])
    return (f"{generic.title()}. Apnar talikay already {owned} ({generic}) ache. Ek-i oshudh duibar hote pare. "
            f"Kenar age pharmacist ke dekhan. {SAFETY}")


def buy_same_class(generic: str, drug_class: str, have: list[str]) -> str:
    return (f"{generic.title()}. Apnar talikar {', '.join(have[:3])} ek-i dhoroner ({drug_class}) oshudh. "
            f"Kenar age pharmacist ke dekhan. {SAFETY}")


def buy_other_rule(generic: str) -> str:
    return (f"{generic.title()}. Apnar talikar onno oshudher sathe eta pharmacist er dekha dorkar. "
            f"Kenar age pharmacist ke dekhan. {SAFETY}")


def buy_antibiotic(generic: str) -> str:
    return (f"{generic.title()}. Eta antibiotic. Daktarer prescription niye kinun, ar kenar age pharmacist ke dekhan.")


def buy_clear(generic: str) -> str:
    return (f"{generic.title()}. Apnar talikay ei oshudh ba eki dhoroner oshudh nei. "
            "Tobu kenar age prescription pharmacist ke dekhan.")


# ---- SMS the service starts (no medicine or illness names) -------------------------------------------

def reminder(slot: str, names: list[str] | None = None) -> str:
    if names:  # detailed reminders: only after the older person turned them on (OTP-verified)
        return f"{BRAND}: {SLOT_BN[slot]} er oshudh: {', '.join(names)}. {answer()}"
    return f"{BRAND}: {SLOT_BN[slot]} er oshudher somoy. {answer()} {dial()}"


def reply_recorded(status: str) -> str:
    return "Dhonnobad, likhe rakhlam." if status == "taken" else "Likhe rakhlam. Proshno thakle pharmacist ke jiggesh korun."


def missed_alert(n: int) -> str:
    return (f"{BRAND}: Por por {n} bar oshudh khaoar khobor pawa jayni. Ekbar phone kore khoj nin. {dial()}")


def new_finding() -> str:
    return f"{BRAND}: Notun sotorkota ache, pharmacist confirm korechen. {dial()} {SAFETY}"


def refill(days: int) -> str:
    return f"{BRAND}: Ekta oshudh {days} diner moddhe shesh hote pare. Shesh hobar age kinun. {dial()}"


def expiry(n: int) -> str:
    return f"{BRAND}: {n} ta patar meyad 30 diner moddhe shesh hobe. {dial()}"


def weekly(taken: int, expected: int, bp_count: int) -> str:
    return (f"{BRAND} saptahik: {expected} ta dose er moddhe {taken} ta kheyechen bole likha. "
            f"{bp_count} bar BP likha. Bistarito app e.")


def emergency_alert() -> str:
    return f"{BRAND}: Joruri bonotam chapa hoyeche. Ekhoni khoj nin. Dorkar hole 999."


def caregiver_consent(label: str | None) -> str:
    who = f" ({label})" if label else ""
    return f"{BRAND}: Apnar talika dekhte ekjon caregiver{who} jog korte chaichen. Rajji thakle code ti caregiver ke din."


def help_text() -> str:
    return (f"{BRAND}: {sms_short_code()} e pathan: {cmd('1')}/{cmd('2')} = kheyechi/khaini. "
            f"{cmd('ACE')} = kenar age check. {cmd('BP 150 90')} = BP."
            + (f" {ussd_code()} = menu." if ussd_enabled() else ""))


def not_linked_sms() -> str:
    return f"{BRAND}: Ei number kono talikay jukto nei. Poribarer app theke number jog korun."
