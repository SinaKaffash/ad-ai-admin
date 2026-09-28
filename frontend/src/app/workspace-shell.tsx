"use client";

import { useCallback, useEffect, useState, type ReactNode } from "react";
import { usePathname, useRouter } from "next/navigation";

import { apiErrorMessage, csrfToken, type Principal } from "./auth";

export const navItems = [
  ["/", "نمای کلی"],
  ["/inbox", "صندوق گفتگو"],
  ["/channels", "کانال‌ها"],
  ["/plans", "طرح‌های تبلیغاتی"],
  ["/packages", "پکیج‌ها"],
  ["/slots", "جایگاه‌ها"],
  ["/knowledge", "دانش تأییدشده"],
  ["/catalog-import", "ورود کاتالوگ تلگرام"],
  ["/sales", "فروش"],
  ["/finance", "بررسی مالی"],
  ["/approvals", "تأیید کانال‌ها"],
] as const;

export function useWorkspaceSession() {
  const router = useRouter();
  const [principal, setPrincipal] = useState<Principal | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const requireLogin = useCallback(() => router.replace("/login"), [router]);
  const reload = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await fetch("/backend/v1/auth/me", { credentials: "include", cache: "no-store" });
      if (response.status === 401) { requireLogin(); return; }
      if (!response.ok) throw new Error(await apiErrorMessage(response, "نشست کاربری در دسترس نیست."));
      setPrincipal((await response.json()) as Principal);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "نشست کاربری در دسترس نیست.");
    } finally { setLoading(false); }
  }, [requireLogin]);

  useEffect(() => {
    // Loading is intentionally kicked off by this subscription-style mount effect.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void reload();
  }, [reload]);

  async function logout() {
    const response = await fetch("/backend/v1/auth/logout", {
      method: "POST", credentials: "include", headers: { "X-CSRF-Token": csrfToken() ?? "" },
    });
    if (response.ok || response.status === 401) { router.replace("/login"); router.refresh(); }
    else setError(await apiErrorMessage(response, "خروج انجام نشد."));
  }

  return { principal, loading, error, reload, logout, requireLogin };
}

export function WorkspaceShell({ children, title, eyebrow }: { children: ReactNode; title: string; eyebrow?: string }) {
  const pathname = usePathname();
  const session = useWorkspaceSession();
  if (session.loading) return <main className="centered-page"><div className="state-panel" role="status">در حال بررسی نشست…</div></main>;
  if (session.error) return <main className="centered-page"><div className="state-panel error" role="alert"><h1>فضای کاری در دسترس نیست</h1><p>{session.error}</p><button onClick={session.reload}>تلاش دوباره</button></div></main>;
  if (!session.principal) return <main className="centered-page"><div className="state-panel" role="status">در حال انتقال به ورود…</div></main>;
  return <main className="workspace" dir="rtl">
    <aside className="sidebar" aria-label="ناوبری فضای کاری">
      <div><p className="eyebrow">عملیات تبلیغات</p><h1>میز کنترل</h1></div>
      <nav aria-label="بخش‌های داشبورد"><ul>{navItems.map(([href, label]) => <li key={href} className={(href === "/" ? pathname === "/" : pathname.startsWith(href)) ? "active" : undefined}><a href={href}>{label}</a></li>)}</ul></nav>
      <div className="account-panel"><strong>{session.principal.display_name}</strong><span>{session.principal.organization_name}</span><button onClick={session.logout}>خروج</button></div>
    </aside>
    <section className="content"><header className="topbar"><div><p className="eyebrow">{eyebrow ?? "فضای کاری سازمان"}</p><h2>{title}</h2></div></header>{children}</section>
  </main>;
}

export function useApi<T>(url: string) {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(async () => {
    setLoading(true); setError(null);
    try {
      const response = await fetch(url, { credentials: "include", cache: "no-store" });
      if (!response.ok) throw new Error(await apiErrorMessage(response, "دریافت اطلاعات ناموفق بود."));
      setData((await response.json()) as T);
    } catch (reason) { setError(reason instanceof Error ? reason.message : "دریافت اطلاعات ناموفق بود."); }
    finally { setLoading(false); }
  }, [url]);
  useEffect(() => {
    // The generic data hook owns its initial network synchronization.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);
  return { data, loading, error, reload: load };
}
