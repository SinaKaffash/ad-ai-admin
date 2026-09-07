"use client";

import { FormEvent, useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import { apiErrorMessage } from "../auth";

export default function LoginPage() {
  const router = useRouter();
  const [organizationSlug, setOrganizationSlug] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [checkingSession, setCheckingSession] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void fetch("/backend/v1/auth/me", { credentials: "include", cache: "no-store" })
      .then((response) => {
        if (response.ok && !cancelled) router.replace("/");
      })
      .finally(() => {
        if (!cancelled) setCheckingSession(false);
      });
    return () => {
      cancelled = true;
    };
  }, [router]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const response = await fetch("/backend/v1/auth/login", {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          organization_slug: organizationSlug.trim().toLowerCase(),
          email: email.trim().toLowerCase(),
          password,
        }),
      });
      if (!response.ok) {
        throw new Error(await apiErrorMessage(response, "Sign in failed. Check your details."));
      }
      router.replace("/");
      router.refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Sign in is temporarily unavailable.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main className="auth-page">
      <section className="auth-brand" aria-label="Product introduction">
        <div>
          <p className="eyebrow">Advertising operations</p>
          <h1>One control desk for every campaign conversation.</h1>
          <p>
            Review Telegram conversations, sales orders, receipts, and channel approvals with
            deterministic operational controls.
          </p>
        </div>
        <p className="auth-footnote">Secure, tenant-scoped access</p>
      </section>
      <section className="auth-panel">
        <form className="login-card" onSubmit={submit}>
          <div>
            <p className="eyebrow">Welcome back</p>
            <h2>Sign in to Control Desk</h2>
            <p className="form-intro">Use the organization and account issued by your administrator.</p>
          </div>
          <label>
            Organization
            <input name="organization" value={organizationSlug} onChange={(event) => setOrganizationSlug(event.target.value)} placeholder="organization-slug" autoComplete="organization" minLength={2} maxLength={63} pattern="[A-Za-z0-9-]+" required disabled={submitting || checkingSession} />
          </label>
          <label>
            Email address
            <input name="email" type="email" value={email} onChange={(event) => setEmail(event.target.value)} placeholder="you@company.com" autoComplete="username" required disabled={submitting || checkingSession} />
          </label>
          <label>
            Password
            <input name="password" type="password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="current-password" required disabled={submitting || checkingSession} />
          </label>
          {error && <div className="form-error" role="alert">{error}</div>}
          <button className="primary-action" type="submit" disabled={submitting || checkingSession}>
            {checkingSession ? "Checking session…" : submitting ? "Signing in…" : "Sign in"}
          </button>
        </form>
      </section>
    </main>
  );
}
