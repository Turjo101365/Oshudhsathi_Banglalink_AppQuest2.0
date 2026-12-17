"use client";

import { AlarmClock, ArrowRight, Clock3, Hourglass, RotateCcw, ShieldCheck, Stethoscope } from "lucide-react";
import Link from "next/link";
import { useTranslations } from "next-intl";
import { useCallback, useState } from "react";
import { FeaturePhone } from "@/components/applink/FeaturePhone";
import { buttonStyles, FamilyHeader } from "@/components/Chrome";
import { ErrorState, Skeleton } from "@/components/States";
import { api } from "@/lib/api";
import { cx } from "@/lib/format";
import { useApi } from "@/lib/useApi";

// The invented demo numbers (backend/app/applink/service.py); the demo household is never sent to live Applink.
const ELDER = "+8801900000068";
const CARER = "+8801900000099";

export function PhoneDemo() {
  const t = useTranslations("applink.demo");
  const status = useApi(() => api.applinkStatus(), []);
  const pid = status.data?.demo_patient_id ?? null;
  const kw = (status.data?.sms_keyword ?? "SATHI").toUpperCase();
  const [tick, setTick] = useState(0);
  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const log = useApi(() => (pid ? api.simLog(pid) : Promise.resolve([])), [pid, tick], 3000);
  const bump = useCallback(() => setTick((n) => n + 1), []);

  async function act(fn: () => Promise<string>) {
    setBusy(true);
    try {
      setNote(await fn());
      bump();
    } catch (e) {
      setNote(String(e instanceof Error ? e.message : e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <FamilyHeader back="/" />
      <main className="mx-auto w-full max-w-[1200px] px-4 pb-16 pt-6 sm:px-8">
        <p className="text-[15px] font-semibold uppercase tracking-wide text-neel">{t("eyebrow")}</p>
        <h1 className="mt-2 max-w-[22ch] font-display text-[clamp(34px,4.6vw,56px)] leading-[1.06] text-ink">{t("title")}</h1>
        <p className="mt-4 max-w-[68ch] text-lg text-ink-soft">{t("body")}</p>
        <ul className="mt-5 flex flex-wrap gap-2 text-[14px] font-semibold">
          {["SMS", "Subscription", "CaaS"].map((a) => (
            <li key={a} className="rounded-chip border border-neel/40 bg-neel-tint px-3 py-1 text-neel">{a}</li>
          ))}
          <li className={cx("rounded-chip border px-3 py-1", status.data?.mode === "live" ? "border-green text-green" : "border-rule text-ink-soft")}>
            {status.data ? t(status.data.mode === "live" ? "modeLive" : "modeSim") : "…"}
          </li>
        </ul>

        {status.error ? <div className="mt-8"><ErrorState error={status.error} onRetry={status.reload} /></div>
          : !status.data || !pid ? <Skeleton className="mt-8" lines={6} /> : (
          <div className="mt-10 grid gap-10 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_minmax(0,1.1fr)]">
            <section aria-labelledby="elder-h">
              <h2 id="elder-h" className="mb-3 text-xl font-semibold text-ink">{t("elderTitle")}</h2>
              <FeaturePhone phone={ELDER} owner={t("elderOwner")} mode="sms" to={status.data.sms_short_code ?? "21213"}
                quick={[`${kw} 1`, `${kw} 2`, `${kw} ACE`, `${kw} SECLO`, `${kw} BP 150 90`, `${kw} HELP`]} onActivity={bump} />
              <ol className="mt-5 grid gap-2 text-[15px] text-ink-soft">
                {(["try1", "try2", "try3", "try4"] as const).map((k, i) => (
                  <li key={k} className="flex gap-2"><span className="font-semibold text-neel">{i + 1}.</span> {t(k, { kw, short: status.data!.sms_short_code ?? "21213" })}</li>
                ))}
              </ol>
            </section>

            <section aria-labelledby="carer-h">
              <h2 id="carer-h" className="mb-3 text-xl font-semibold text-ink">{t("carerTitle")}</h2>
              <FeaturePhone phone={CARER} owner={t("carerOwner")} mode="sms" to={status.data.sms_short_code ?? "21213"}
                quick={[`${kw} STOP`, `${kw} START`, `${kw} HELP`]} onActivity={bump} />
              <p className="mt-5 flex gap-2 text-[15px] text-ink-soft">
                <ShieldCheck aria-hidden size={18} className="mt-0.5 shrink-0 text-neel" /> {t("privacy")}
              </p>
            </section>

            <section aria-labelledby="clock-h" className="min-w-0">
              <h2 id="clock-h" className="text-xl font-semibold text-ink">{t("clockTitle")}</h2>
              <p className="mt-1 text-[15px] text-ink-soft">{t("clockBody")}</p>
              <div className="mt-4 grid gap-2 sm:grid-cols-2">
                {(["morning", "noon", "night"] as const).map((slot) => (
                  <button key={slot} type="button" disabled={busy} className={buttonStyles.secondary}
                    onClick={() => act(async () => {
                      const r = await api.simRemind(pid, slot);
                      return r.sent ? t("reminderSent", { time: status.data!.reminder_times[slot] }) : t("noApproved");
                    })}>
                    <AlarmClock aria-hidden size={18} /> {t(`remind.${slot}`, { time: status.data!.reminder_times[slot] })}
                  </button>
                ))}
                <button type="button" disabled={busy} className={buttonStyles.secondary}
                  onClick={() => act(async () => {
                    const r = await api.simLater(pid);
                    return r.caregiver_alerted ? t("alerted") : t("laterNoAlert", { n: r.no_reply });
                  })}>
                  <Hourglass aria-hidden size={18} /> {t("later")}
                </button>
              </div>
              <button type="button" disabled={busy} className={cx(buttonStyles.quiet, "mt-2")}
                onClick={() => act(async () => { await api.simReset(pid); return t("resetDone"); })}>
                <RotateCcw aria-hidden size={16} /> {t("reset")}
              </button>
              {note && <p role="status" className="mt-2 rounded-md border border-rule bg-paper-raised p-3 text-[15px] text-ink">{note}</p>}

              <div className="mt-6 rounded-card border border-rule bg-paper-raised p-4">
                <p className="flex items-center gap-2 text-[16px] font-semibold text-ink"><Stethoscope aria-hidden size={18} className="text-neel" /> {t("pharmTitle")}</p>
                <p className="mt-1 text-[15px] text-ink-soft">{t("pharmBody")}</p>
                <Link href="/review" className="mt-2 inline-flex min-h-11 items-center gap-1.5 font-semibold text-neel underline-offset-4 hover:underline">
                  {t("pharmLink")} <ArrowRight aria-hidden size={16} />
                </Link>
              </div>

              <h3 className="mt-8 flex items-center gap-2 text-lg font-semibold text-ink"><Clock3 aria-hidden size={18} className="text-neel" /> {t("logTitle")}</h3>
              <p className="text-[14px] text-ink-faint">{t("logBody")}</p>
              <div className="mt-2 max-h-[360px] overflow-auto rounded-card border border-rule">
                <table className="w-full text-left text-[13px]">
                  <thead className="sticky top-0 bg-paper-sunk text-ink-soft">
                    <tr><th className="px-2 py-1.5 font-semibold">{t("colApi")}</th><th className="px-2 py-1.5 font-semibold">{t("colKind")}</th>
                      <th className="px-2 py-1.5 font-semibold">{t("colTo")}</th><th className="px-2 py-1.5 font-semibold">{t("colCode")}</th></tr>
                  </thead>
                  <tbody>
                    {(log.data ?? []).slice().reverse().map((m) => (
                      <tr key={m.id} className="border-t border-rule">
                        <td className="px-2 py-1 font-mono text-ink" translate="no">{m.api}</td>
                        <td className="px-2 py-1 text-ink-soft">{m.kind}</td>
                        <td className="px-2 py-1 font-mono text-ink-soft" translate="no">{m.phone_masked ?? "—"}</td>
                        <td className={cx("px-2 py-1 font-mono", m.status_code?.startsWith("S") ? "text-green" : "text-amber")}>{m.status_code ?? m.status}</td>
                      </tr>
                    ))}
                    {!log.data?.length && <tr><td colSpan={4} className="px-2 py-3 text-ink-faint">{t("logEmpty")}</td></tr>}
                  </tbody>
                </table>
              </div>
            </section>
          </div>
        )}

        <section aria-labelledby="how-h" className="mt-16 border-t border-rule pt-10">
          <h2 id="how-h" className="font-display text-[32px] text-ink">{t("howTitle")}</h2>
          <div className="mt-6 grid gap-6 md:grid-cols-3">
            {(["sms", "sub", "caas"] as const).map((k) => (
              <div key={k} className="rounded-card border border-rule bg-paper p-4">
                <p className="font-mono text-[13px] font-semibold uppercase text-neel">{t(`api.${k}.name`)}</p>
                <p className="mt-2 text-[15px] leading-relaxed text-ink-soft">{t(`api.${k}.body`)}</p>
              </div>
            ))}
          </div>
          <div className="mt-8 flex flex-col gap-3 sm:flex-row">
            <Link href="/login" className={cx(buttonStyles.secondary, "sm:w-auto")}>{t("ctaLogin")}</Link>
            <Link href={`/p/${pid ?? 1}/phones`} className={cx(buttonStyles.secondary, "sm:w-auto")}>{t("ctaPlan")}</Link>
          </div>
        </section>
      </main>
    </>
  );
}
