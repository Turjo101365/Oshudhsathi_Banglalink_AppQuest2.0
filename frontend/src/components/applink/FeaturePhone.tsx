"use client";

import { Delete, MessageSquare, Phone, PhoneOff, Send } from "lucide-react";
import { useTranslations } from "next-intl";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { cx } from "@/lib/format";
import type { SimMessage } from "@/lib/types";

type Screen = "home" | "ussd" | "sms";
type Bubble = { id: string; from: "me" | "them"; text: string; at: string };

const KEYS = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "*", "0", "#"] as const;

/** A basic (non-smartphone) handset: dial the USSD code for the menu, or text the service.
 * Every screen comes from the real backend (app/applink): the same code serves live Applink webhooks. */
export function FeaturePhone({
  phone, owner, ussdCode = "", to, mode = "full", quick = [], onActivity, poll = 2500,
}: {
  phone: string; owner: string; ussdCode?: string; to?: string; mode?: "full" | "sms"; quick?: string[];
  onActivity?: () => void; poll?: number;
}) {
  const t = useTranslations("applink.phone");
  const [screen, setScreen] = useState<Screen>(mode === "sms" ? "sms" : "home");
  const [dial, setDial] = useState("");
  const [ussd, setUssd] = useState<{ session: string; text: string; final: boolean } | null>(null);
  const [inbox, setInbox] = useState<SimMessage[]>([]);
  const [sent, setSent] = useState<Bubble[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [unread, setUnread] = useState(0);
  const seen = useRef(0);
  const listRef = useRef<HTMLDivElement>(null);

  const loadInbox = useCallback(async () => {
    try {
      const msgs = await api.simInbox(phone);
      setInbox(msgs);
      const last = msgs.length ? msgs[msgs.length - 1].id : 0;
      if (last > seen.current) setUnread((u) => u + msgs.filter((m) => m.id > seen.current).length);
      seen.current = last;
    } catch {
      /* the server may be waking; the next poll tries again */
    }
  }, [phone]);

  useEffect(() => {
    loadInbox();
    const id = setInterval(loadInbox, poll);
    return () => clearInterval(id);
  }, [loadInbox, poll]);

  useEffect(() => { if (screen === "sms") setUnread(0); }, [screen, inbox.length]);
  useEffect(() => { listRef.current?.scrollTo({ top: listRef.current.scrollHeight }); }, [inbox.length, sent.length, screen]);

  async function startUssd() {
    if (!/^\*[\d*]+#$/.test(dial)) {
      setError(t("dialHint", { code: ussdCode }));
      return;
    }
    setBusy(true);
    setError(null);
    const session = `sim-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
    try {
      const r = await api.simUssd(phone, session, "mo-init", dial);
      setUssd({ session, text: r.text, final: r.final });
      setScreen("ussd");
      setDial("");
      onActivity?.();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function sendUssd() {
    if (!ussd || ussd.final) return;
    setBusy(true);
    try {
      const r = await api.simUssd(phone, ussd.session, "mo-cont", dial);
      setUssd({ ...ussd, text: r.text, final: r.final });
      setDial("");
      onActivity?.();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function sendSms(text: string) {
    const body = text.trim();
    if (!body) return;
    setBusy(true);
    setError(null);
    setSent((s) => [...s, { id: `me-${Date.now()}`, from: "me", text: body, at: new Date().toISOString() }]);
    setDraft("");
    try {
      await api.simSms(phone, body);
      await loadInbox();
      onActivity?.();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  function press(k: string) {
    setError(null);
    if (screen === "sms") {
      setDraft((d) => (d + k).slice(0, 160));
      return;
    }
    setDial((d) => (d + k).slice(0, 40));
  }

  function hangUp() {
    setUssd(null);
    setDial("");
    setScreen(mode === "sms" ? "sms" : "home");
  }

  const bubbles: Bubble[] = [
    ...inbox.map((m) => ({ id: `in-${m.id}`, from: "them" as const, text: m.body, at: m.created_at })),
    ...sent,
  ].sort((a, b) => a.at.localeCompare(b.at));

  return (
    <figure className="mx-auto w-full max-w-[320px]">
      <div className="rounded-[36px] border border-rule-strong bg-paper-raised p-3 shadow-soft">
        <div className="flex items-center justify-between px-3 pb-2 pt-1 text-[12px] font-medium text-ink-soft">
          <span>{t("carrier")}</span>
          <span className="font-mono" translate="no">{phone.replace(/^\+88/, "")}</span>
        </div>
        {/* the screen */}
        <div className="flex h-[300px] flex-col overflow-hidden rounded-[14px] border border-black/30 bg-[#dfe8d8] font-mono text-[14px] leading-snug text-[#1d2a1a] dark:bg-[#cdd8c4]">
          <div className="flex items-center justify-between border-b border-black/10 px-3 py-1.5 text-[11px] uppercase tracking-wide">
            <span>{screen === "ussd" ? "USSD" : screen === "sms" ? (to ? t("messagesTo", { to }) : t("messages")) : t("home")}</span>
            {mode === "full" && screen !== "sms" && unread > 0 && (
              <button type="button" onClick={() => setScreen("sms")} className="rounded bg-[#1d2a1a] px-1.5 text-[#dfe8d8]">
                ✉ {unread}
              </button>
            )}
          </div>
          {screen === "home" && (
            <div className="flex flex-1 flex-col justify-between p-3">
              <p className="whitespace-pre-line text-[13px]">{t("homeText", { code: ussdCode })}</p>
              <p className="min-h-8 break-all text-right text-[26px] tracking-wider" aria-live="polite">{dial || " "}</p>
            </div>
          )}
          {screen === "ussd" && ussd && (
            <div className="flex min-h-0 flex-1 flex-col justify-between p-3">
              <p className="min-h-0 overflow-y-auto whitespace-pre-line" aria-live="polite">{ussd.text}</p>
              {!ussd.final ? (
                <p className="border-t border-black/15 pt-1 text-right text-[20px]">{dial || "_"}</p>
              ) : (
                <p className="border-t border-black/15 pt-1 text-center text-[12px] uppercase">{t("sessionEnded")}</p>
              )}
            </div>
          )}
          {screen === "sms" && (
            <div ref={listRef} className="flex-1 space-y-2 overflow-y-auto p-2" aria-live="polite">
              {bubbles.length === 0 && <p className="p-2 text-[12px]">{t("noMessages")}</p>}
              {bubbles.map((b) => (
                <p key={b.id} className={cx("max-w-[88%] whitespace-pre-line rounded-md px-2 py-1 text-[12.5px]",
                  b.from === "me" ? "ml-auto bg-[#1d2a1a] text-[#dfe8d8]" : "bg-white/70")}>{b.text}</p>
              ))}
            </div>
          )}
        </div>
        {/* soft keys */}
        <div className="mt-3 grid grid-cols-3 gap-2">
          {screen === "ussd" ? (
            <button type="button" disabled={busy || !ussd || ussd.final || !dial} onClick={sendUssd}
              className="press inline-flex h-11 items-center justify-center gap-1 rounded-full bg-[#2f7d4f] text-[14px] font-semibold text-white disabled:opacity-40">
              <Send aria-hidden size={16} /> {t("send")}
            </button>
          ) : screen === "sms" ? (
            <button type="button" disabled={busy || !draft.trim()} onClick={() => sendSms(draft)}
              className="press inline-flex h-11 items-center justify-center gap-1 rounded-full bg-[#2f7d4f] text-[14px] font-semibold text-white disabled:opacity-40">
              <Send aria-hidden size={16} /> {t("send")}
            </button>
          ) : (
            <button type="button" disabled={busy} onClick={startUssd} aria-label={t("call")}
              className="press inline-flex h-11 items-center justify-center rounded-full bg-[#2f7d4f] text-white disabled:opacity-40">
              <Phone aria-hidden size={18} />
            </button>
          )}
          {mode === "full" ? (
            <button type="button" onClick={() => setScreen(screen === "sms" ? "home" : "sms")}
              className="press inline-flex h-11 items-center justify-center gap-1 rounded-full border border-rule bg-paper-sunk text-[13px] text-ink">
              <MessageSquare aria-hidden size={16} /> {screen === "sms" ? t("dialer") : t("messages")}
            </button>
          ) : <span />}
          <button type="button" onClick={() => (screen === "sms" ? setDraft((d) => d.slice(0, -1)) : dial ? setDial((d) => d.slice(0, -1)) : hangUp())}
            onDoubleClick={hangUp} aria-label={t("back")}
            className="press inline-flex h-11 items-center justify-center rounded-full bg-[#a63a2c] text-white">
            {(screen === "sms" ? draft : dial) ? <Delete aria-hidden size={18} /> : <PhoneOff aria-hidden size={18} />}
          </button>
        </div>
        <div className="mt-2 grid grid-cols-3 gap-2">
          {KEYS.map((k) => (
            <button key={k} type="button" onClick={() => press(k)}
              className="press h-11 rounded-xl border border-rule bg-paper-sunk text-[19px] font-semibold text-ink hover:bg-paper">{k}</button>
          ))}
        </div>
      </div>
      {screen === "sms" && (
        <div className="mt-3 grid gap-2">
          <div className="flex gap-2">
            <input value={draft} onChange={(e) => setDraft(e.target.value.slice(0, 160))} maxLength={160}
              onKeyDown={(e) => { if (e.key === "Enter") sendSms(draft); }}
              aria-label={t("typeSms")} placeholder={t("typeSms")}
              className="h-11 min-w-0 flex-1 rounded-md border border-rule-strong bg-paper-raised px-3 text-base text-ink" />
            <button type="button" disabled={busy || !draft.trim()} onClick={() => sendSms(draft)}
              className="press inline-flex h-11 items-center rounded-md bg-neel px-3 text-on-neel disabled:opacity-50" aria-label={t("send")}>
              <Send aria-hidden size={18} />
            </button>
          </div>
          {quick.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {quick.map((q) => (
                <button key={q} type="button" disabled={busy} onClick={() => sendSms(q)}
                  className="press rounded-chip border border-rule bg-paper-raised px-3 py-1.5 text-[14px] font-medium text-ink hover:border-rule-strong">{q}</button>
              ))}
            </div>
          )}
        </div>
      )}
      {screen === "home" && mode === "full" && (
        <button type="button" onClick={() => setDial(ussdCode)}
          className="mt-3 w-full rounded-chip border border-dashed border-rule-strong px-3 py-2 text-[14px] font-medium text-ink-soft hover:text-ink">
          {t("typeCode", { code: ussdCode })}
        </button>
      )}
      {error && <p role="alert" className="mt-2 text-[14px] text-red">{error}</p>}
      <figcaption className="mt-2 text-center text-[14px] text-ink-soft">{owner}</figcaption>
    </figure>
  );
}
