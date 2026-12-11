"use client";

import { useTranslations } from "next-intl";

/** A six-digit one-time code box: big, numeric, filled by the phone's SMS autofill where it can. */
export function OtpField({ value, onChange, label, sentTo, simulated }: {
  value: string; onChange: (v: string) => void; label?: string; sentTo?: string; simulated?: boolean;
}) {
  const t = useTranslations("applink.otp");
  return (
    <label className="grid gap-1.5 text-base text-ink">
      <span className="font-semibold">{label ?? t("label")}</span>
      {sentTo && <span className="text-[15px] text-ink-soft">{t("sentTo", { phone: sentTo })}</span>}
      <input inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]*" maxLength={6} value={value}
        onChange={(e) => onChange(e.target.value.replace(/\D/g, "").slice(0, 6))}
        className="h-14 w-full max-w-[220px] rounded-md border border-rule-strong bg-paper-raised px-3 text-center font-mono text-[28px] tracking-[0.4em] text-ink" />
      {simulated && <span className="text-[14px] text-ink-faint">{t("simNote")}</span>}
    </label>
  );
}

export const phoneField =
  "block h-12 w-full rounded-md border border-rule-strong bg-paper-raised px-3 text-lg text-ink";
