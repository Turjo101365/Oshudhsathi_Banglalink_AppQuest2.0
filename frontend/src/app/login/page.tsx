"use client";

import { KeyRound, Smartphone } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";
import { useState } from "react";
import { OtpField, phoneField } from "@/components/applink/OtpField";
import { buttonStyles, FamilyHeader } from "@/components/Chrome";
import { api, ApiError } from "@/lib/api";
import { rememberFamilyKey } from "@/lib/familyKey";
import type { OtpLogin, OtpStart } from "@/lib/types";

/** Phone-number login (Applink OTP): replaces "keep the private link safe" and recovers a lost link. */
export default function LoginPage() {
  const t = useTranslations("applink.login");
  const router = useRouter();
  const [phone, setPhone] = useState("");
  const [start, setStart] = useState<OtpStart | null>(null);
  const [code, setCode] = useState("");
  const [found, setFound] = useState<OtpLogin["households"] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function request() {
    setBusy(true);
    setError(null);
    try {
      setStart(await api.otpLoginRequest(phone));
    } catch (e) {
      setError(e instanceof ApiError ? e.message : t("offline"));
    } finally {
      setBusy(false);
    }
  }

  async function verify() {
    if (!start) return;
    setBusy(true);
    setError(null);
    try {
      const r = await api.otpLoginVerify(start.reference, code);
      r.households.forEach((h) => rememberFamilyKey(h.patient_id, h.family_key));
      if (r.households.length === 1) router.push(`/p/${r.households[0].patient_id}`);
      else setFound(r.households);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : t("offline"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <FamilyHeader back="/" />
      <main className="mx-auto w-full max-w-[520px] px-4 pb-16 pt-8">
        <h1 className="font-bn-display text-[34px] leading-[1.2] text-ink">{t("title")}</h1>
        <p className="mt-2 text-lg text-ink-soft">{t("body")}</p>

        {found ? (
          <section className="mt-8 grid gap-3">
            <h2 className="text-xl font-semibold">{t("choose")}</h2>
            {found.length === 0 && <p className="text-ink-soft">{t("none")}</p>}
            {found.map((h) => (
              <Link key={h.patient_id} href={`/p/${h.patient_id}`} className={buttonStyles.secondary}>
                {h.name_bn || h.name} · {t(`role.${h.role}`)}
              </Link>
            ))}
          </section>
        ) : !start ? (
          <form className="mt-8 grid gap-4" onSubmit={(e) => { e.preventDefault(); request(); }}>
            <label className="grid gap-1.5">
              <span className="flex items-center gap-2 font-semibold"><Smartphone aria-hidden size={20} className="text-neel" /> {t("phone")}</span>
              <input type="tel" inputMode="tel" autoComplete="tel" required maxLength={20} placeholder="01XXXXXXXXX"
                value={phone} onChange={(e) => setPhone(e.target.value)} className={phoneField} />
            </label>
            <button type="submit" disabled={busy || phone.replace(/\D/g, "").length < 11} className={buttonStyles.primary}>
              {busy ? t("sending") : t("send")}
            </button>
            <p className="text-[15px] text-ink-faint">{t("demoHint")}</p>
          </form>
        ) : (
          <form className="mt-8 grid gap-4" onSubmit={(e) => { e.preventDefault(); verify(); }}>
            <OtpField value={code} onChange={setCode} sentTo={start.phone} simulated={start.simulated} />
            {start.simulated && (
              <Link href="/phone" target="_blank" className="text-[15px] font-semibold text-neel underline-offset-4 hover:underline">{t("openPhone")}</Link>
            )}
            <button type="submit" disabled={busy || code.length !== 6} className={buttonStyles.primary}>
              <KeyRound aria-hidden size={20} /> {busy ? t("checking") : t("verify")}
            </button>
            <button type="button" onClick={() => { setStart(null); setCode(""); }} className={buttonStyles.quiet}>{t("again")}</button>
          </form>
        )}
        {error && <p role="alert" className="mt-4 text-red">{error}</p>}
        <p className="mt-10 border-t border-rule pt-4 text-[15px] text-ink-soft">{t("privacy")}</p>
      </main>
    </>
  );
}
