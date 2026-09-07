"use client";

import { useCallback, useEffect, useState } from "react";

export type CommercialSection = "sales" | "finance" | "approvals";

type QueueRecord = {
  id: string;
  state: string;
  quotation_id?: string;
  order_id?: string;
  channel_id?: string;
  expected_minor_units?: number;
  observed_minor_units?: number | null;
  currency?: string;
  content_type?: string;
};

const endpoints: Record<CommercialSection, string> = {
  sales: "/backend/v1/orders",
  finance: "/backend/v1/finance/receipts",
  approvals: "/backend/v1/channel-approvals",
};

function csrfToken() {
  return document.cookie
    .split("; ")
    .find((item) => item.startsWith("ad_ops_csrf="))
    ?.split("=")[1];
}

export function CommercialQueues({ section }: { section: CommercialSection }) {
  const [items, setItems] = useState<QueueRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await fetch(endpoints[section], { credentials: "include", cache: "no-store" });
      if (!response.ok) throw new Error("Queue unavailable");
      setItems((await response.json()) as QueueRecord[]);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Queue unavailable");
    } finally {
      setLoading(false);
    }
  }, [section]);

  useEffect(() => {
    let cancelled = false;
    void fetch(endpoints[section], { credentials: "include", cache: "no-store" })
      .then(async (response) => {
        if (!response.ok) throw new Error("Queue unavailable");
        return (await response.json()) as QueueRecord[];
      })
      .then((records) => { if (!cancelled) setItems(records); })
      .catch((reason: unknown) => {
        if (!cancelled) setError(reason instanceof Error ? reason.message : "Queue unavailable");
      })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [section]);

  async function decide(item: QueueRecord, decision: "APPROVED" | "REJECTED") {
    const reason = window.prompt(`Reason for ${decision.toLowerCase()}:`);
    if (!reason) return;
    const observed = section === "finance"
      ? window.prompt("Observed amount in minor units (optional):")
      : null;
    const path = section === "finance"
      ? `/backend/v1/finance/receipts/${item.id}/decision`
      : `/backend/v1/channel-approvals/${item.id}/decision`;
    const response = await fetch(path, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": decodeURIComponent(csrfToken() ?? "") },
      body: JSON.stringify({
        decision,
        reason,
        observed_minor_units: observed?.trim() ? Number(observed) : null,
      }),
    });
    if (!response.ok) setError("Decision was rejected"); else await load();
  }

  async function openReceipt(item: QueueRecord) {
    const response = await fetch(`/backend/v1/finance/receipts/${item.id}/access`, {
      credentials: "include",
      cache: "no-store",
    });
    if (!response.ok) { setError("Receipt access was rejected"); return; }
    const access = (await response.json()) as { url: string };
    window.open(access.url, "_blank", "noopener,noreferrer");
  }

  return <section className="content">
    <header className="topbar"><div><p className="eyebrow">Human-operated workflow</p><h2>{section === "sales" ? "Sales orders" : section === "finance" ? "Finance review" : "Channel approvals"}</h2></div><button className="refresh" onClick={load}>Refresh</button></header>
    {loading && <div className="state-panel" role="status">Loading queue…</div>}
    {error && <div className="state-panel error" role="alert"><h3>Queue could not be loaded</h3><p>{error}</p></div>}
    {!loading && !error && items.length === 0 && <div className="state-panel"><h3>No pending records</h3><p>This view contains no sample commercial data.</p></div>}
    {!loading && !error && items.length > 0 && <div className="commercial-grid">{items.map((item) => <article key={item.id} className="commercial-card"><p className="eyebrow">{item.state.replaceAll("_", " ")}</p><h3>{section === "approvals" ? `Channel ${item.channel_id}` : section === "finance" ? `Receipt ${item.id}` : `Order ${item.id}`}</h3>{item.expected_minor_units !== undefined && <p>{item.expected_minor_units} {item.currency}</p>}{item.content_type && <p>{item.content_type}</p>}{section === "finance" && <button className="receipt-link" onClick={() => openReceipt(item)}>Open private receipt</button>}{(section !== "sales" && (item.state === "PENDING" || item.state === "AWAITING_REVIEW")) ? <div className="decision-controls"><button onClick={() => decide(item, "APPROVED")}>Approve</button><button className="reject" onClick={() => decide(item, "REJECTED")}>Reject</button></div> : null}</article>)}</div>}
  </section>;
}
