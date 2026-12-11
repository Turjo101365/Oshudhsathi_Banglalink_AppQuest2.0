"""The Banglalink Applink layer (built for AppQuest 2.0): OushodhSathi on any phone.

USSD and SMS let an older person with a basic phone do the daily check-in, see today's medicines and
check a brand before buying it. OTP replaces the private link with a phone-number login and records an
older person's consent before a caregiver is linked. Subscription is the Family Plan, and CaaS charges
for a pharmacist review or a printed passport card.

The safety rules do not change: no model is called anywhere in this package. Every reply is a fixed
template filled from the rules engine's and the reviewer's own data, and SMS never names a medicine or
an illness unless the older person asked for it in that message (a shared family phone is common).
"""
