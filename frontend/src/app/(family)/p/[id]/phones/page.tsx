"use client";

import { BadgeCheck, CreditCard, Hash, Plus, Smartphone, Trash2, UsersRound, Wallet } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useLocale, useTranslations } from "next-intl";
import { useState } from "react";
import { OtpField, phoneField } from "@/components/applink/OtpField";
import { buttonStyles, FamilyHeader, familyWidth } from "@/components/Chrome";
import { ErrorState, Skeleton } from "@/components/States";
import { api, ApiError } from "@/lib/api";
import { cx } from "@/lib/format";
import { reveal } from "@/lib/reveal";
import type { ApplinkPayment, ApplinkView, LinkedPhone, OtpStart } from "@/lib/types";
import { useApi } from "@/lib/useApi";

/** Phones and Family Plan: numbers linked by OTP (a caregiver needs the older person's consent code), SMS
 * reminders, the Family Plan subscription and pay-per-review through Banglalink Applink. */
export default function PhonesPage() {
  const { id } = useParams<{ id: string }>();
  const pid = Number(id);
  const t = useTranslations("applink.family");
  const view = useApi(() => api.familyApplink(pid), [pid]);

  return (
    <>
      <FamilyHeader back={`/p/${pid}`} />
      <main className={`mx-auto w-full px-4 pb-16 pt-4 lg:pt-8 ${familyWidth}`}>
        <h1 {...reveal(0)} className="font-bn-display text-[32px] leading-[1.2] lg:text-[40px]">{t("title")}</h1>
        <p className="mt-2 max-w-[60ch] text-ink-soft">{t("body")}</p>
        {view.error ? <ErrorState error={view.error} onRetry={view.reload} />
          : !view.data ? <Skeleton /> : (
          <div className="mt-6 grid gap-6 lg:grid-cols-2 lg:items-start">
            <div className="grid gap-6">
              <Numbers pid={pid} view={view.data} setView={view.setData} />
              <AddNumber pid={pid} hasElder={view.data.phones.some((p) => p.role === "elder" && p.status === "active")}
                onDone={view.setData} onChange={view.reload} />
            </div>
            <div className="grid gap-6">
              <Plan pid={pid} view={view.data} setView={view.setData} />
              <Payments pid={pid} view={view.data} onChange={view.reload} />
              <AnyPhone view={view.data} />
            </div>
          </div>
        )}
      </main>
    </>
  );
}

function Card({ Icon, title, children }: { Icon: typeof Smartphone; title: string; children: React.ReactNode }) {
  return (
    <section className="rounded-card border border-rule bg-paper p-5">
      <h2 className="flex items-center gap-2 text-xl font-semibold text-ink"><Icon aria-hidden size={22} className="text-neel" /> {title}</h2>
      <div className="mt-3 grid gap-3 text-base text-ink-soft">{children}</div>
    </section>
  );
}

const msg = (e: unknown) => (e instanceof ApiError ? e.message : String(e));

function Numbers({ pid, view, setView }: { pid: number; view: ApplinkView; setView: (v: ApplinkView) => void }) {
  const t = useTranslations("applink.family.numbers");
  const [error, setError] = useState<string | null>(null);
  const [detail, setDetail] = useState<{ phoneId: number; start: OtpStart; code: string } | null>(null);

  async function run(fn: () => Promise<unknown>) {
    setError(null);
    try { await fn(); } catch (e) { setError(msg(e)); }
  }

  return (
    <Card Icon={Smartphone} title={t("title")}>
      {view.phones.length === 0 && <p>{t("none")}</p>}
      <ul className="grid gap-3">
        {view.phones.map((p: LinkedPhone) => (
          <li key={p.id} className="rounded-md border border-rule bg-paper-raised p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-ink">
                <span className="font-mono font-semibold" translate="no">{p.phone}</span>
                <span className="ml-2 text-[15px]">{t(`role.${p.role}`)}{p.label ? ` · ${p.label}` : ""}</span>
              </p>
              <button type="button" aria-label={t("remove")} onClick={() => run(async () => { await api.phoneDelete(pid, p.id); setView(await api.familyApplink(pid)); })}
                className="press inline-flex h-10 w-10 items-center justify-center rounded-md text-ink-faint hover:text-red"><Trash2 aria-hidden size={18} /></button>
            </div>
            {p.status === "pending_consent" ? (
              <p className="mt-1 text-[15px] text-amber">{t("pending")}</p>
            ) : (
              <div className="mt-2 grid gap-1.5 text-[15px]">
                <label className="flex min-h-10 items-center gap-2 text-ink">
                  <input type="checkbox" checked={p.sms_reminders} className="h-5 w-5 accent-[var(--neel)]"
                    onChange={(e) => run(async () => setView(await api.phonePrefs(pid, p.id, { sms_reminders: e.target.checked })))} />
                  {t("reminders")}
                </label>
                {p.role === "elder" && (
                  <label className="flex min-h-10 items-center gap-2 text-ink">
                    <input type="checkbox" checked={p.sms_detail} className="h-5 w-5 accent-[var(--neel)]"
                      onChange={(e) => run(async () => {
                        const r = await api.phoneDetail(pid, p.id, { on: e.target.checked });
                        if ("reference" in r) setDetail({ phoneId: p.id, start: r, code: "" });
                        else setView(r);
                      })} />
                    {t("detail")}
                  </label>
                )}
                {p.plan === "REGISTERED" && <p className="inline-flex items-center gap-1.5 text-green"><BadgeCheck aria-hidden size={16} /> {t("payer")}</p>}
              </div>
            )}
            {detail?.phoneId === p.id && (
              <form className="mt-3 grid gap-2" onSubmit={(e) => { e.preventDefault(); run(async () => {
                const r = await api.phoneDetail(pid, p.id, { on: true, reference: detail.start.reference, otp: detail.code });
                if ("phones" in r) setView(r);
                setDetail(null);
              }); }}>
                <OtpField value={detail.code} onChange={(code) => setDetail({ ...detail, code })} label={t("detailCode")}
                  sentTo={detail.start.phone} simulated={detail.start.simulated} />
                <button type="submit" disabled={detail.code.length !== 6} className={buttonStyles.secondary}>{t("confirm")}</button>
              </form>
            )}
          </li>
        ))}
      </ul>
      <p className="text-[15px]">{t("privacy")}</p>
      {error && <p role="alert" className="text-red">{error}</p>}
    </Card>
  );
}

function AddNumber({ pid, hasElder, onDone, onChange }: {
  pid: number; hasElder: boolean; onDone: (v: ApplinkView) => void; onChange: () => void;
}) {
  const t = useTranslations("applink.family.add");
  const [phone, setPhone] = useState("");
  const [role, setRole] = useState<"elder" | "caregiver">(hasElder ? "caregiver" : "elder");
  const [label, setLabel] = useState("");
  const [consent, setConsent] = useState(false);
  const [step, setStep] = useState<OtpStart | null>(null);
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);

  async function begin() {
    setBusy(true); setError(null); setDone(false);
    try {
      setStep(await api.phoneStart(pid, { phone, role, label: label || undefined, consent: true }));
      setCode("");
    } catch (e) { setError(msg(e)); } finally { setBusy(false); }
  }

  async function verify() {
    if (!step) return;
    setBusy(true); setError(null);
    try {
      const r = await api.phoneVerify(pid, step.reference, code);
      if (r.step === "elder_consent") { setStep(r); setCode(""); onChange(); }
      else { onDone(r); setStep(null); setPhone(""); setLabel(""); setConsent(false); setDone(true); }
    } catch (e) { setError(msg(e)); } finally { setBusy(false); }
  }

  return (
    <Card Icon={Plus} title={t("title")}>
      {!step ? (
        <form className="grid gap-3" onSubmit={(e) => { e.preventDefault(); begin(); }}>
          <div role="radiogroup" aria-label={t("role")} className="grid grid-cols-2 gap-2">
            {(["elder", "caregiver"] as const).map((r) => (
              <button key={r} type="button" role="radio" aria-checked={role === r} onClick={() => setRole(r)}
                className={cx("press min-h-12 rounded-card border px-3 text-[15px] font-semibold",
                  role === r ? "border-neel bg-neel-tint text-neel" : "border-rule-strong text-ink-soft")}>{t(`roles.${r}`)}</button>
            ))}
          </div>
          <input type="tel" inputMode="tel" required maxLength={20} placeholder="01XXXXXXXXX" aria-label={t("phone")}
            value={phone} onChange={(e) => setPhone(e.target.value)} className={phoneField} />
          <input maxLength={60} placeholder={t("labelPh")} aria-label={t("label")} value={label}
            onChange={(e) => setLabel(e.target.value)} className={phoneField} />
          <label className="flex items-start gap-3 text-ink">
            <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} className="mt-0.5 h-6 w-6 shrink-0 accent-[var(--neel)]" />
            <span className="text-[15px]">{t(role === "caregiver" && hasElder ? "consentCaregiver" : "consent")}</span>
          </label>
          <button type="submit" disabled={busy || !consent || phone.replace(/\D/g, "").length < 11} className={buttonStyles.secondary}>
            {busy ? t("sending") : t("send")}
          </button>
        </form>
      ) : (
        <form className="grid gap-3" onSubmit={(e) => { e.preventDefault(); verify(); }}>
          <p className="font-semibold text-ink">{t(step.step === "elder_consent" ? "elderStep" : "numberStep")}</p>
          <OtpField value={code} onChange={setCode} sentTo={step.phone} simulated={step.simulated} />
          <button type="submit" disabled={busy || code.length !== 6} className={buttonStyles.secondary}>{t("verify")}</button>
          <button type="button" onClick={() => setStep(null)} className={buttonStyles.quiet}>{t("cancel")}</button>
        </form>
      )}
      {done && <p className="text-green" role="status">{t("done")}</p>}
      {error && <p role="alert" className="text-red">{error}</p>}
    </Card>
  );
}

function Plan({ pid, view, setView }: { pid: number; view: ApplinkView; setView: (v: ApplinkView) => void }) {
  const t = useTranslations("applink.family.plan");
  const locale = useLocale() as "bn" | "en";
  const active = view.phones.filter((p) => p.status === "active");
  const payer = active.find((p) => p.plan === "REGISTERED");
  const [choice, setChoice] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const pick = choice ?? (active.find((p) => p.role === "caregiver") ?? active[0])?.id ?? null;

  async function set(phoneId: number, on: boolean) {
    setError(null);
    try { setView(await api.setPlan(pid, phoneId, on)); } catch (e) { setError(msg(e)); }
  }

  return (
    <Card Icon={UsersRound} title={t("title")}>
      <p className="text-ink">{t("price", { price: view.family_plan[locale] })}</p>
      <ul className="grid gap-1 text-[15px]">
        {(["f1", "f2", "f3", "f4"] as const).map((k) => <li key={k}>• {t(k)}</li>)}
      </ul>
      <p className="text-[15px]">{t("free")}</p>
      {view.plan_active && payer ? (
        <div className="grid gap-2 rounded-md border border-green-line bg-green-tint p-3">
          <p className="font-semibold text-green">{t("on", { phone: payer.phone })}</p>
          <button type="button" onClick={() => set(payer.id, false)} className={buttonStyles.quiet}>{t("turnOff")}</button>
        </div>
      ) : active.length === 0 ? (
        <p className="text-amber">{t("needNumber")}</p>
      ) : (
        <div className="grid gap-2">
          <label className="grid gap-1 text-[15px] text-ink">{t("payWith")}
            <select value={pick ?? ""} onChange={(e) => setChoice(Number(e.target.value))} className={phoneField}>
              {active.map((p) => <option key={p.id} value={p.id}>{p.phone} · {p.label ?? p.role}</option>)}
            </select>
          </label>
          <button type="button" disabled={!pick} onClick={() => pick && set(pick, true)} className={buttonStyles.primary}>{t("turnOn")}</button>
          <p className="text-[14px] text-ink-faint">{t(view.mode === "live" ? "liveNote" : "simNote")}</p>
        </div>
      )}
      {error && <p role="alert" className="text-red">{error}</p>}
    </Card>
  );
}

function Payments({ pid, view, onChange }: { pid: number; view: ApplinkView; onChange: () => void }) {
  const t = useTranslations("applink.family.pay");
  const active = view.phones.filter((p) => p.status === "active");
  const [phoneId, setPhoneId] = useState<number | null>(null);
  const [pending, setPending] = useState<ApplinkPayment | null>(null);
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [paid, setPaid] = useState<string | null>(null);
  const from = phoneId ?? (active.find((p) => p.role === "caregiver") ?? active[0])?.id ?? null;

  async function start(purpose: "review" | "passport_card") {
    if (!from) return;
    setError(null); setPaid(null);
    try { setPending(await api.paymentStart(pid, purpose, from)); setCode(""); } catch (e) { setError(msg(e)); }
  }

  async function verify() {
    if (!pending) return;
    setError(null);
    try {
      const r = await api.paymentVerify(pid, pending.id, code);
      setPending(null);
      setPaid(r.status === "checking" ? t("checking") : t(`paid.${r.purpose}`));
      onChange();
    } catch (e) { setError(msg(e)); }
  }

  return (
    <Card Icon={Wallet} title={t("title")}>
      <p>{t("body")}</p>
      {active.length === 0 ? <p className="text-amber">{t("needNumber")}</p> : !pending ? (
        <div className="grid gap-2">
          <select value={from ?? ""} onChange={(e) => setPhoneId(Number(e.target.value))} aria-label={t("from")} className={phoneField}>
            {active.map((p) => <option key={p.id} value={p.id}>{p.phone} · {p.label ?? p.role}</option>)}
          </select>
          <div className="grid gap-2 sm:grid-cols-2">
            <button type="button" onClick={() => start("review")} className={buttonStyles.secondary}>
              <CreditCard aria-hidden size={18} /> {t("review", { price: view.prices.review })}
            </button>
            <button type="button" onClick={() => start("passport_card")} className={buttonStyles.secondary}>
              <CreditCard aria-hidden size={18} /> {t("card", { price: view.prices.passport_card })}
            </button>
          </div>
        </div>
      ) : (
        <form className="grid gap-2" onSubmit={(e) => { e.preventDefault(); verify(); }}>
          <p className="font-semibold text-ink">{t("confirmCharge", { amount: pending.amount })}</p>
          <OtpField value={code} onChange={setCode} simulated={pending.provider === "simulator"} />
          <button type="submit" disabled={code.length !== 6} className={buttonStyles.secondary}>{t("pay")}</button>
          <button type="button" onClick={() => setPending(null)} className={buttonStyles.quiet}>{t("cancel")}</button>
        </form>
      )}
      {paid && <p role="status" className="text-green">{paid}</p>}
      {view.payments.length > 0 && (
        <ul className="grid gap-1 border-t border-rule pt-2 text-[14px]">
          {view.payments.slice(0, 5).map((p) => (
            <li key={p.id} className="flex justify-between gap-2"><span>{t(`purpose.${p.purpose}`)} · ৳{p.amount}</span>
              <span className={p.status === "paid" ? "text-green" : "text-ink-faint"}>{t(`status.${p.status}`)}</span></li>
          ))}
        </ul>
      )}
      {error && <p role="alert" className="text-red">{error}</p>}
    </Card>
  );
}

function AnyPhone({ view }: { view: ApplinkView }) {
  const t = useTranslations("applink.family.any");
  const kw = view.sms_keyword.toUpperCase();
  return (
    <Card Icon={Hash} title={t("title")}>
      <p>{view.ussd_enabled ? t("body", { code: view.ussd_code }) : t("bodySms", { short: view.sms_short_code })}</p>
      <ul className="grid gap-1 font-mono text-[14px] text-ink">
        {view.ussd_enabled && <li>{view.ussd_code} → {t("menu")}</li>}
        <li>{kw} 1 / {kw} 2 → {t("dose")}</li>
        <li>{kw} ACE → {t("buy")}</li>
        <li>{kw} BP 150 90 → {t("bp")}</li>
      </ul>
      <Link href="/phone" className="font-semibold text-neel underline-offset-4 hover:underline">{t("try")}</Link>
    </Card>
  );
}
