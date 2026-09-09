"use client";

import { useState } from "react";

import { apiErrorMessage, csrfToken } from "../auth";
import { WorkspaceShell, useApi } from "../workspace-shell";

type Account = { id: string; name: string; state: string };
type Preview = { digest: string; channels: number; plans: number; samples: { channel: string; placement: string; price_minor_units: number }[] };

function toBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("خواندن فایل ناموفق بود."));
    reader.onload = () => resolve((reader.result as string).split(",", 2)[1] ?? "");
    reader.readAsDataURL(file);
  });
}

export default function CatalogImportPage() {
  const accounts = useApi<{ items: Account[] }>("/backend/v1/accounts");
  const [file, setFile] = useState<File | null>(null);
  const [accountId, setAccountId] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [encoded, setEncoded] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function inspect() {
    if (!file || !accountId) return;
    setBusy(true); setMessage(null);
    try {
      const workbook_base64 = await toBase64(file);
      const response = await fetch("/backend/v1/workspace/catalog-import/preview", { method: "POST", credentials: "include", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken() ?? "" }, body: JSON.stringify({ account_id: accountId, workbook_base64 }) });
      if (!response.ok) throw new Error(await apiErrorMessage(response, "پیش‌نمایش فایل ناموفق بود."));
      setEncoded(workbook_base64); setPreview((await response.json()) as Preview);
    } catch (error) { setPreview(null); setMessage(error instanceof Error ? error.message : "پیش‌نمایش فایل ناموفق بود."); }
    finally { setBusy(false); }
  }

  async function publish() {
    if (!file || !encoded || !preview) return;
    setBusy(true); setMessage(null);
    try {
      const response = await fetch("/backend/v1/workspace/catalog-import/commit", { method: "POST", credentials: "include", headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken() ?? "", "Idempotency-Key": crypto.randomUUID() }, body: JSON.stringify({ account_id: accountId, workbook_base64: encoded, filename: file.name, digest: preview.digest }) });
      if (!response.ok) throw new Error(await apiErrorMessage(response, "انتشار کاتالوگ ناموفق بود."));
      const result = (await response.json()) as { status: string; channels: number; plans: number };
      setMessage(result.status === "already_imported" ? "این فایل پیش‌تر برای این حساب وارد شده است." : `${result.channels} کانال و ${result.plans} تعرفه با موفقیت منتشر شد.`);
    } catch (error) { setMessage(error instanceof Error ? error.message : "انتشار کاتالوگ ناموفق بود."); }
    finally { setBusy(false); }
  }

  return <WorkspaceShell title="ورود کاتالوگ تلگرام" eyebrow="تعرفه‌های منبع‌دار و نسخه‌بندی‌شده"><div className="catalog-import">
    <section className="import-hero"><div><p className="eyebrow">کنترل‌شده و قابل ممیزی</p><h3>کانال‌ها و تعرفه‌ها را با یک بررسی وارد کنید</h3><p>قیمت‌ها مستقیماً از کاتالوگ منتشرشده خوانده می‌شوند؛ مدل زبانی هرگز قیمت را حدس نمی‌زند.</p></div><span className="status">IRR · نسخه‌بندی‌شده</span></section>
    <section className="import-card"><label>حساب پیام‌رسان<select value={accountId} onChange={(event) => { setAccountId(event.target.value); setPreview(null); }}><option value="">یک حساب فعال انتخاب کنید</option>{accounts.data?.items.filter((item) => item.state === "ACTIVE").map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label><label className="drop-zone">فایل اکسل کاتالوگ<input type="file" accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" onChange={(event) => { setFile(event.target.files?.[0] ?? null); setPreview(null); setEncoded(null); }} /><strong>{file?.name ?? "فایل .xlsx را انتخاب کنید"}</strong><small>حداکثر ۱۰ مگابایت · ساختار فایل پیش از انتشار اعتبارسنجی می‌شود.</small></label><button className="primary-action" onClick={inspect} disabled={busy || !file || !accountId}>بررسی کاتالوگ</button>{message && <p className="form-error">{message}</p>}</section>
    {preview && <section className="preview-card"><div className="catalog-stats"><article><strong>{preview.channels}</strong><span>کانال</span></article><article><strong>{preview.plans}</strong><span>جایگاه تبلیغاتی</span></article><article><strong>IRR</strong><span>واحد قیمت</span></article></div><h3>آماده انتشار</h3><p>انتشار، اطلاعات کانال را به‌روزرسانی و برای تغییر قیمت‌ها نسخه جدید ایجاد می‌کند.</p><ul>{preview.samples.map((sample, index) => <li key={index}>کانال {sample.channel} · {sample.placement} · {sample.price_minor_units.toLocaleString("fa-IR")} ریال</li>)}</ul><button className="primary-action" onClick={publish} disabled={busy}>تأیید و انتشار</button></section>}
  </div></WorkspaceShell>;
}
