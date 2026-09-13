"use client";

import { useMemo, useState } from "react";

import { apiErrorMessage, csrfToken } from "../auth";
import { useApi, WorkspaceShell } from "../workspace-shell";
import { reorderPackageMembers, splitPackageAliases } from "./package-state";

type Account = { id: string; name: string; state: string };
type Channel = { id: string; account_id: string; name: string; state: string };
type PackageChannel = { id: string; name: string; username: string | null };
type ChannelPackage = {
  id: string;
  account_id: string;
  name: string;
  aliases: string[];
  state: string;
  revision: number;
  channels: PackageChannel[];
};

export default function PackagesPage() {
  const accounts = useApi<{ items: Account[] }>("/backend/v1/accounts?limit=100");
  const channels = useApi<{ items: Channel[] }>("/backend/v1/channels?limit=100");
  const packages = useApi<{ items: ChannelPackage[] }>("/backend/v1/packages");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [accountId, setAccountId] = useState("");
  const [name, setName] = useState("");
  const [aliases, setAliases] = useState("");
  const [memberIds, setMemberIds] = useState<string[]>([]);
  const [revision, setRevision] = useState(1);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const activeAccounts = accounts.data?.items.filter((item) => item.state === "ACTIVE") ?? [];
  const eligibleChannels = useMemo(
    () => channels.data?.items.filter((item) => item.account_id === accountId && item.state === "ACTIVE") ?? [],
    [accountId, channels.data],
  );
  const selectedChannels = memberIds
    .map((id) => eligibleChannels.find((channel) => channel.id === id))
    .filter((channel): channel is Channel => Boolean(channel));

  function reset() {
    setEditingId(null);
    setName("");
    setAliases("");
    setMemberIds([]);
    setRevision(1);
    setMessage(null);
  }

  function edit(item: ChannelPackage) {
    setEditingId(item.id);
    setAccountId(item.account_id);
    setName(item.name);
    setAliases(item.aliases.join("، "));
    setMemberIds(item.channels.map((channel) => channel.id));
    setRevision(item.revision);
    setMessage(null);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function toggleMember(id: string) {
    setMemberIds((current) => current.includes(id) ? current.filter((item) => item !== id) : [...current, id]);
  }

  function moveMember(index: number, direction: -1 | 1) {
    setMemberIds((current) => reorderPackageMembers(current, index, direction));
  }

  async function submit(retire = false) {
    if (!editingId && !accountId) return;
    setSaving(true);
    setMessage(null);
    const url = editingId ? `/backend/v1/packages/${editingId}` : "/backend/v1/packages";
    const body = editingId
      ? { expected_revision: revision, name, aliases: splitPackageAliases(aliases), channel_ids: memberIds, retire }
      : { account_id: accountId, name, aliases: splitPackageAliases(aliases), channel_ids: memberIds };
    try {
      const response = await fetch(url, {
        method: editingId ? "PUT" : "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken() ?? "",
          "Idempotency-Key": crypto.randomUUID(),
        },
        body: JSON.stringify(body),
      });
      if (!response.ok) throw new Error(await apiErrorMessage(response, "ذخیره پکیج ناموفق بود."));
      reset();
      setMessage(retire ? "پکیج بازنشسته شد." : "پکیج ذخیره شد.");
      await packages.reload();
    } catch (reason) {
      setMessage(reason instanceof Error ? reason.message : "ذخیره پکیج ناموفق بود.");
    } finally {
      setSaving(false);
    }
  }

  const loading = accounts.loading || channels.loading || packages.loading;
  const loadError = accounts.error || channels.error || packages.error;

  return <WorkspaceShell title="پکیج‌های کانال" eyebrow="کاتالوگ تبلیغات">
    <div className="package-workspace">
      <section className="package-editor" aria-labelledby="package-editor-title">
        <div>
          <p className="eyebrow">{editingId ? "ویرایش پکیج" : "پکیج جدید"}</p>
          <h3 id="package-editor-title">تعریف گروه کانال‌ها</h3>
          <p>تعرفه پکیج از قیمت‌های منتشرشده اعضا محاسبه می‌شود و قیمت مستقلی ندارد.</p>
        </div>
        <div className="package-fields">
          <label>حساب پیام‌رسان
            <select value={accountId} disabled={Boolean(editingId) || saving} onChange={(event) => { setAccountId(event.target.value); setMemberIds([]); }}>
              <option value="">یک حساب فعال انتخاب کنید</option>
              {activeAccounts.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </label>
          <label>نام پکیج<input value={name} maxLength={160} disabled={saving} onChange={(event) => setName(event.target.value)} /></label>
          <label>نام‌های جایگزین<input value={aliases} maxLength={3220} disabled={saving} onChange={(event) => setAliases(event.target.value)} placeholder="با ویرگول جدا کنید" /></label>
        </div>
        <fieldset className="channel-picker" disabled={!accountId || saving}>
          <legend>کانال‌های عضو</legend>
          {eligibleChannels.length === 0 ? <p>برای این حساب کانال فعالی در دسترس نیست.</p> : eligibleChannels.map((channel) =>
            <label key={channel.id}><input type="checkbox" checked={memberIds.includes(channel.id)} onChange={() => toggleMember(channel.id)} />{channel.name}</label>)}
        </fieldset>
        {selectedChannels.length > 0 && <ol className="member-order" aria-label="ترتیب کانال‌های پکیج">
          {selectedChannels.map((channel, index) => <li key={channel.id}><span>{channel.name}</span><span>
            <button type="button" disabled={saving || index === 0} onClick={() => moveMember(index, -1)} aria-label={`انتقال ${channel.name} به بالا`}>↑</button>
            <button type="button" disabled={saving || index === selectedChannels.length - 1} onClick={() => moveMember(index, 1)} aria-label={`انتقال ${channel.name} به پایین`}>↓</button>
          </span></li>)}
        </ol>}
        {message && <p className="form-message" role="status">{message}</p>}
        <div className="package-actions">
          <button className="primary-action" disabled={saving || !name.trim() || memberIds.length === 0} onClick={() => void submit()}>{saving ? "در حال ذخیره…" : "ذخیره پکیج"}</button>
          {editingId && <button disabled={saving} onClick={reset}>انصراف</button>}
          {editingId && <button className="danger-action" disabled={saving} onClick={() => void submit(true)}>بازنشسته‌کردن</button>}
        </div>
      </section>

      {loading ? <div className="state-panel" role="status">در حال دریافت پکیج‌ها…</div> : loadError ? <div className="state-panel error" role="alert">{loadError}</div> :
        <section className="package-list" aria-label="پکیج‌های ثبت‌شده">
          {packages.data?.items.length === 0 && <div className="state-panel">هنوز پکیجی ثبت نشده است.</div>}
          {packages.data?.items.map((item) => <article key={item.id}>
            <div><h3>{item.name}</h3><span className="status">{item.state === "ACTIVE" ? "فعال" : "بازنشسته"}</span></div>
            <p>نام‌های جایگزین: {item.aliases.join("، ") || "—"}</p>
            <ol>{item.channels.map((channel) => <li key={channel.id}>{channel.name}{channel.username ? ` — @${channel.username}` : ""}</li>)}</ol>
            {item.state === "ACTIVE" && <button onClick={() => edit(item)}>ویرایش</button>}
          </article>)}
        </section>}
    </div>
  </WorkspaceShell>;
}
