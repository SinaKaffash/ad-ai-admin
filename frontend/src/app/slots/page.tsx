"use client";

import { useMemo, useState } from "react";

import { apiErrorMessage, csrfToken } from "../auth";
import { useApi, WorkspaceShell } from "../workspace-shell";

type Account = { id: string; name: string };
type Channel = { id: string; account_id: string; name: string; state: string };
type Slot = {
  id: string; channel_id: string; starts_at: string; ends_at: string; state: string; revision: number;
  available: boolean; claim_type: string | null; claim_id: string | null; claim_expires_at: string | null; block_reason: string | null;
};
type IntervalStatus = { status: "UNREGISTERED" | "AVAILABLE" | "HOLD" | "RESERVATION" | "BLOCK" | "RETIRED" | "PARTIAL" | "UNAVAILABLE"; slots: Slot[] };

const tehran = new Intl.DateTimeFormat("fa-IR", { dateStyle: "short", timeStyle: "short", timeZone: "Asia/Tehran" });
const toIso = (value: string) => new Date(value).toISOString();
function localValue(date: Date) { return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 16); }

export default function SlotsPage() {
  const accounts = useApi<{ items: Account[] }>("/backend/v1/accounts?limit=100");
  const channels = useApi<{ items: Channel[] }>("/backend/v1/channels?limit=100");
  const now = useMemo(() => new Date(), []);
  const [accountId, setAccountId] = useState("");
  const [channelId, setChannelId] = useState("");
  const [startsAt, setStartsAt] = useState(localValue(now));
  const [endsAt, setEndsAt] = useState(localValue(new Date(now.getTime() + 7 * 86_400_000)));
  const [slots, setSlots] = useState<Slot[]>([]);
  const [interval, setInterval] = useState<IntervalStatus | null>(null);
  const [view, setView] = useState<"calendar" | "list">("calendar");
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const visibleChannels = channels.data?.items.filter((channel) => channel.state === "ACTIVE" && (!accountId || channel.account_id === accountId)) ?? [];

  async function request(path: string, init?: RequestInit) {
    const response = await fetch(path, { credentials: "include", ...init, headers: { "X-CSRF-Token": csrfToken() ?? "", ...(init?.headers ?? {}) } });
    if (!response.ok) throw new Error(await apiErrorMessage(response, "عملیات انجام نشد."));
    return response.json() as Promise<Slot>;
  }
  async function load() {
    if (!channelId) { setMessage("ابتدا یک کانال انتخاب کنید."); return; }
    setBusy(true); setMessage(null);
    try {
      const params = `starts_at=${encodeURIComponent(toIso(startsAt))}&ends_at=${encodeURIComponent(toIso(endsAt))}`;
      const response = await fetch(`/backend/v1/channels/${channelId}/slots/interval-status?${params}`, { credentials: "include" });
      if (!response.ok) throw new Error(await apiErrorMessage(response, "دریافت جایگاه‌ها ناموفق بود."));
      const result = (await response.json()) as IntervalStatus;
      setInterval(result);
      setSlots(result.slots);
    } catch (error) { setInterval(null); setMessage(error instanceof Error ? error.message : "دریافت جایگاه‌ها ناموفق بود."); }
    finally { setBusy(false); }
  }
  async function createSlot() {
    if (!channelId) return;
    setBusy(true); setMessage(null);
    try { await request(`/backend/v1/channels/${channelId}/slots`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ starts_at: toIso(startsAt), ends_at: toIso(endsAt) }) }); await load(); }
    catch (error) { setMessage(error instanceof Error ? error.message : "ایجاد جایگاه ناموفق بود."); } finally { setBusy(false); }
  }
  async function block(slotId: string) {
    const reason = window.prompt("دلیل مسدودسازی جایگاه را وارد کنید:"); if (!reason?.trim()) return;
    setBusy(true); try { await request(`/backend/v1/slots/${slotId}/blocks`, { method: "POST", headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() }, body: JSON.stringify({ reason }) }); await load(); }
    catch (error) { setMessage(error instanceof Error ? error.message : "مسدودسازی ناموفق بود."); } finally { setBusy(false); }
  }
  async function release(slot: Slot) {
    if (!slot.claim_id) return;
    setBusy(true); try {
      const path = slot.claim_type === "BLOCK" ? `/backend/v1/blocks/${slot.claim_id}/release` : `/backend/v1/holds/${slot.claim_id}/release`;
      await request(path, { method: "POST" }); await load();
    } catch (error) { setMessage(error instanceof Error ? error.message : "آزادسازی ناموفق بود."); } finally { setBusy(false); }
  }
  return <WorkspaceShell title="جایگاه‌های تبلیغاتی" eyebrow="تقویم و ظرفیت کانال">
    <section className="slots-page">
      <div className="slots-controls"><label>حساب<select value={accountId} onChange={(e) => { setAccountId(e.target.value); setChannelId(""); }}><option value="">همه حساب‌ها</option>{accounts.data?.items.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
      <label>کانال<select value={channelId} onChange={(e) => setChannelId(e.target.value)}><option value="">انتخاب کانال</option>{visibleChannels.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
      <label>از<input type="datetime-local" value={startsAt} onChange={(e) => setStartsAt(e.target.value)} /></label><label>تا<input type="datetime-local" value={endsAt} onChange={(e) => setEndsAt(e.target.value)} /></label>
      <button onClick={() => void load()} disabled={busy}>بررسی ظرفیت</button><button className="primary-action" onClick={() => void createSlot()} disabled={busy || !channelId}>ایجاد جایگاه</button></div>
      <div className="slots-controls" aria-label="نمایش جایگاه‌ها"><button onClick={() => setView("calendar")} aria-pressed={view === "calendar"}>تقویم</button><button onClick={() => setView("list")} aria-pressed={view === "list"}>فهرست</button></div>
      {message && <p className="state-panel error" role="alert">{message}</p>}
      {interval && <p className="state-panel" role="status">{interval.status === "UNREGISTERED" ? "برای بازه انتخاب‌شده جایگاهی ثبت نشده است؛ ظرفیت آزاد تأیید نشده است." : interval.status === "AVAILABLE" ? "برای کل بازه انتخاب‌شده جایگاه آزاد ثبت شده است." : interval.status === "PARTIAL" ? "جایگاه‌های ثبت‌شده کل بازه انتخاب‌شده را پوشش نمی‌دهند." : "بازه انتخاب‌شده آزاد نیست."}</p>}
      <div className={`slots-calendar ${view === "list" ? "slots-list" : ""}`} aria-label="جایگاه‌ها">{slots.length === 0 ? <p>جایگاهی برای نمایش وجود ندارد.</p> : slots.map((slot) => <article key={slot.id} className={slot.available ? "slot-open" : "slot-busy"}><strong>{tehran.format(new Date(slot.starts_at))} تا {tehran.format(new Date(slot.ends_at))}</strong><span>{slot.available ? "خالی" : slot.claim_type === "BLOCK" ? "مسدود" : slot.claim_type === "HOLD" ? "در انتظار" : "رزرو شده"}</span>{slot.block_reason && <small>{slot.block_reason}</small>}<div>{slot.available ? <button onClick={() => void block(slot.id)} disabled={busy}>مسدودسازی</button> : (slot.claim_type === "BLOCK" || slot.claim_type === "HOLD") && <button onClick={() => void release(slot)} disabled={busy}>آزادسازی</button>}</div></article>)}</div>
    </section>
  </WorkspaceShell>;
}
