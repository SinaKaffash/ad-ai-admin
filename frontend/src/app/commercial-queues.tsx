"use client";

import { useCallback, useEffect, useState } from "react";

import { apiErrorMessage, csrfToken } from "./auth";

export type CommercialSection = "sales" | "finance" | "approvals";
type QueueRecord = { id: string; state: string; channel_id?: string; expected_minor_units?: number; observed_minor_units?: number | null; currency?: string; content_type?: string };

const endpoints: Record<CommercialSection, string> = {
  sales: "/backend/v1/orders",
  finance: "/backend/v1/finance/receipts",
  approvals: "/backend/v1/channel-approvals",
};

export function CommercialQueues({ section, onUnauthorized }: { section: CommercialSection; onUnauthorized: () => void }) {
  const [items, setItems] = useState<QueueRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await fetch(endpoints[section], { credentials: "include", cache: "no-store" });
      if (response.status === 401) { onUnauthorized(); return; }
      if (!response.ok) throw new Error(await apiErrorMessage(response, "Queue unavailable."));
      setItems((await response.json()) as QueueRecord[]);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Queue unavailable.");
    } finally {
      setLoading(false);
    }
  }, [onUnauthorized, section]);

  useEffect(() => {
    void Promise.resolve().then(load);
  }, [load]);

  async function decide(item: QueueRecord, decision: "APPROVED" | "REJECTED") {
    const reason = window.prompt(`Reason for ${decision.toLowerCase()}:`);
    if (!reason) return;
    const observed = section === "finance" ? window.prompt("Observed amount in minor units (optional):") : null;
    const path = section === "finance" ? `/backend/v1/finance/receipts/${item.id}/decision` : `/backend/v1/channel-approvals/${item.id}/decision`;
    const response = await fetch(path, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken() ?? "" },
      body: JSON.stringify({ decision, reason, observed_minor_units: observed?.trim() ? Number(observed) : null }),
    });
    if (response.status === 401) onUnauthorized();
    else if (!response.ok) setError(await apiErrorMessage(response, "Decision was rejected."));
    else await load();
  }

  async function openReceipt(item: QueueRecord) {
    const response = await fetch(`/backend/v1/finance/receipts/${item.id}/access`, { credentials: "include", cache: "no-store" });
    if (response.status === 401) { onUnauthorized(); return; }
    if (!response.ok) { setError(await apiErrorMessage(response, "Receipt access was rejected.")); return; }
    const access = (await response.json()) as { url: string };
    window.open(access.url, "_blank", "noopener,noreferrer");
  }

  const title = section === "sales" ? "Sales orders" : section === "finance" ? "Finance review" : "Channel approvals";
  return <section className="content">
    <header className="topbar"><div><p className="eyebrow">Human-operated workflow</p><h2>{title}</h2></div><button className="refresh" onClick={load}>Refresh</button></header>
    {loading && <div className="state-panel" role="status">Loading queue…</div>}
    {error && <div className="state-panel error" role="alert"><h3>Queue could not be loaded</h3><p>{error}</p><button onClick={load}>Try again</button></div>}
    {!loading && !error && items.length === 0 && <div className="state-panel success"><h3>No pending records</h3><p>This queue is connected and up to date. New records will appear here automatically.</p><span className="connection-status">Queue healthy</span></div>}
    {!loading && !error && items.length > 0 && <div className="commercial-grid">{items.map((item) => <article key={item.id} className="commercial-card"><p className="eyebrow">{item.state.replaceAll("_", " ")}</p><h3>{section === "approvals" ? `Channel ${item.channel_id}` : section === "finance" ? `Receipt ${item.id}` : `Order ${item.id}`}</h3>{item.expected_minor_units !== undefined && <p>{item.expected_minor_units} {item.currency}</p>}{item.content_type && <p>{item.content_type}</p>}{section === "finance" && <button className="receipt-link" onClick={() => openReceipt(item)}>Open private receipt</button>}{section !== "sales" && (item.state === "PENDING" || item.state === "AWAITING_REVIEW") ? <div className="decision-controls"><button onClick={() => decide(item, "APPROVED")}>Approve</button><button className="reject" onClick={() => decide(item, "REJECTED")}>Reject</button></div> : null}</article>)}</div>}
  </section>;
}
