"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import { apiErrorMessage, csrfToken, type Principal } from "./auth";
import { CommercialQueues, type CommercialSection } from "./commercial-queues";
import { inboxViewState } from "./inbox-state";

type Mode = "AI_ACTIVE" | "AI_DRAFT_ONLY" | "HUMAN_ACTIVE" | "PAUSED" | "CLOSED";
type Conversation = {
  id: string;
  customer: { id: string; display_name: string | null } | null;
  mode: Mode;
  version: number;
  assignment: { user_id: string; display_name: string } | null;
  unread: boolean;
  last_message_preview: string | null;
};
type Message = {
  id: string;
  direction: string;
  revision: number;
  text: string | null;
  deleted_at: string | null;
};
type AiDraft = {
  id: string;
  text: string;
  state: string;
  created_at: string;
  provider: string | null;
  model: string | null;
  response_category: string | null;
  safe_error_code: string | null;
  intent_category: string;
  policy_reason_codes: string[];
  evidence_references: Record<string, string>[];
};
type SalesState = {
  phase: string;
  customer_has_business_intent: boolean;
  sales_stage: string;
  intent: string | null;
  requirements: Record<string, unknown>;
  state: {
    customer_profile?: { business_category?: string | null; business_description?: string | null; products?: string[] };
    campaign?: Record<string, unknown>;
    commercial?: Record<string, boolean>;
    conversation?: { current_intent?: string | null; stage?: string | null };
  };
  version: number;
};

const modes: Mode[] = ["AI_ACTIVE", "AI_DRAFT_ONLY", "HUMAN_ACTIVE", "PAUSED", "CLOSED"];

export default function Inbox() {
  const router = useRouter();
  const [principal, setPrincipal] = useState<Principal | null>(null);
  const [checkingSession, setCheckingSession] = useState(true);
  const [sessionError, setSessionError] = useState<string | null>(null);
  const [section, setSection] = useState<"inbox" | CommercialSection>("inbox");
  const [items, setItems] = useState<Conversation[]>([]);
  const [messages, setMessages] = useState<Message[]>([]);
  const [aiDrafts, setAiDrafts] = useState<AiDraft[]>([]);
  const [salesState, setSalesState] = useState<SalesState | null>(null);
  const [replyText, setReplyText] = useState("");
  const [selected, setSelected] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const requireLogin = useCallback(() => router.replace("/login"), [router]);

  const checkSession = useCallback(async () => {
    setCheckingSession(true);
    setSessionError(null);
    try {
      const response = await fetch("/backend/v1/auth/me", { credentials: "include", cache: "no-store" });
      if (response.status === 401) {
        requireLogin();
        return;
      }
      if (!response.ok) throw new Error(await apiErrorMessage(response, "Session verification failed."));
      setPrincipal((await response.json()) as Principal);
    } catch (reason) {
      setSessionError(reason instanceof Error ? reason.message : "Session verification failed.");
    } finally {
      setCheckingSession(false);
    }
  }, [requireLogin]);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await fetch("/backend/v1/conversations?assignment=all", { credentials: "include", cache: "no-store" });
      if (response.status === 401) {
        requireLogin();
        return;
      }
      if (!response.ok) throw new Error(await apiErrorMessage(response, "Inbox unavailable."));
      const data = (await response.json()) as { items: Conversation[] };
      setItems(data.items);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Inbox unavailable.");
    } finally {
      setLoading(false);
    }
  }, [requireLogin]);

  useEffect(() => {
    void Promise.resolve().then(checkSession);
  }, [checkSession]);
  useEffect(() => {
    if (principal) void Promise.resolve().then(load);
  }, [load, principal]);

  async function logout() {
    setSaving(true);
    setError(null);
    try {
      const response = await fetch("/backend/v1/auth/logout", {
        method: "POST",
        credentials: "include",
        headers: { "X-CSRF-Token": csrfToken() ?? "" },
      });
      if (!response.ok && response.status !== 401) throw new Error(await apiErrorMessage(response, "Sign out failed."));
      router.replace("/login");
      router.refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Sign out failed.");
    } finally {
      setSaving(false);
    }
  }

  async function openConversation(id: string) {
    setSelected(id);
    setError(null);
    try {
      const response = await fetch(`/backend/v1/conversations/${id}`, { credentials: "include", cache: "no-store" });
      if (response.status === 401) { requireLogin(); return; }
      if (!response.ok) throw new Error(await apiErrorMessage(response, "Conversation unavailable."));
      const data = (await response.json()) as { messages: Message[]; ai_drafts: AiDraft[]; sales_state: SalesState };
      setMessages(data.messages);
      setAiDrafts(data.ai_drafts);
      setSalesState(data.sales_state);
      const readResponse = await fetch(`/backend/v1/conversations/${id}/read`, {
        method: "POST",
        credentials: "include",
        headers: { "X-CSRF-Token": csrfToken() ?? "" },
      });
      if (!readResponse.ok) throw new Error(await apiErrorMessage(readResponse, "Could not mark conversation read."));
      setItems((current) => current.map((item) => item.id === id ? { ...item, unread: false } : item));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Conversation unavailable.");
    }
  }

  async function setMode(conversation: Conversation, mode: Mode) {
    setSaving(true);
    setError(null);
    const takeover = mode === "HUMAN_ACTIVE";
    const release = conversation.mode === "HUMAN_ACTIVE" && (mode === "AI_ACTIVE" || mode === "AI_DRAFT_ONLY");
    try {
      const response = await fetch(
        takeover ? `/backend/v1/conversations/${conversation.id}/takeover` : release ? `/backend/v1/conversations/${conversation.id}/release` : `/backend/v1/conversations/${conversation.id}/mode`,
        {
          method: takeover || release ? "POST" : "PUT",
          credentials: "include",
          headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken() ?? "" },
          body: takeover ? undefined : JSON.stringify({ mode }),
        },
      );
      if (response.status === 401) { requireLogin(); return; }
      if (!response.ok) throw new Error(await apiErrorMessage(response, "Mode change was rejected."));
      const result = (await response.json()) as { mode: Mode; version: number };
      setItems((current) => current.map((item) => item.id === conversation.id ? { ...item, mode: result.mode, version: result.version } : item));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Mode change failed.");
    } finally {
      setSaving(false);
    }
  }

  async function resolveCreativeReview(approved: boolean) {
    if (!selected) return;
    setSaving(true);
    setError(null);
    try {
      const response = await fetch(`/backend/v1/conversations/${selected}/creative-review`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken() ?? "" },
        body: JSON.stringify({ approved }),
      });
      if (!response.ok) throw new Error(await apiErrorMessage(response, "Creative review could not be saved."));
      await openConversation(selected);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Creative review could not be saved.");
    } finally {
      setSaving(false);
    }
  }

  if (checkingSession) return <main className="centered-page"><div className="state-panel" role="status">Checking your session…</div></main>;
  if (sessionError) return <main className="centered-page"><div className="state-panel error" role="alert"><h1>Control Desk is unavailable</h1><p>{sessionError}</p><button onClick={checkSession}>Try again</button></div></main>;
  if (!principal) return <main className="centered-page"><div className="state-panel" role="status">Opening sign in…</div></main>;

  const view = inboxViewState({ loading, error, count: items.length });
  const active = items.find((item) => item.id === selected) ?? null;

  async function sendReply(text: string) {
    if (!selected || !text.trim()) return;
    setSaving(true);
    setError(null);
    try {
      const response = await fetch(`/backend/v1/conversations/${selected}/replies`, {
        method: "POST",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": csrfToken() ?? "",
          "Idempotency-Key": crypto.randomUUID(),
        },
        body: JSON.stringify({ text: text.trim() }),
      });
      if (!response.ok) throw new Error(await apiErrorMessage(response, "Reply could not be sent."));
      setReplyText("");
      await openConversation(selected);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Reply could not be sent.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <main className="workspace">
      <aside className="sidebar" aria-label="Workspace navigation">
        <div><p className="eyebrow">Ad operations</p><h1>Control desk</h1></div>
        <nav aria-label="Dashboard sections"><ul>
          <li className={section === "inbox" ? "active" : undefined}><button onClick={() => setSection("inbox")}>Inbox</button></li>
          <li className={section === "sales" ? "active" : undefined}><button onClick={() => setSection("sales")}>Sales</button></li>
          <li className={section === "finance" ? "active" : undefined}><button onClick={() => setSection("finance")}>Finance review</button></li>
          <li className={section === "approvals" ? "active" : undefined}><button onClick={() => setSection("approvals")}>Approvals</button></li>
        </ul></nav>
        <div className="account-panel"><strong>{principal.display_name}</strong><span>{principal.organization_name}</span><button onClick={logout} disabled={saving}>Sign out</button></div>
      </aside>
      {section !== "inbox" ? <CommercialQueues key={section} section={section} onUnauthorized={requireLogin} /> : <section className="content">
        <header className="topbar"><div><p className="eyebrow">All organization conversations</p><h2>Inbox</h2></div><button className="refresh" onClick={load}>Refresh</button></header>
        {view === "loading" && <div className="state-panel" role="status">Loading assigned conversations…</div>}
        {view === "error" && <div className="state-panel error" role="alert"><h3>Inbox could not be loaded</h3><p>{error}</p><button onClick={load}>Try again</button></div>}
        {view === "empty" && <div className="state-panel success"><h3>You’re signed in</h3><p>There are no conversations in this organization yet. New Telegram conversations will appear here after their first inbound message.</p><span className="connection-status">Inbox connected</span></div>}
        {view === "ready" && <div className="inbox-grid">
          <ul className="conversation-list" aria-label="Organization conversations">{items.map((conversation) => <li key={conversation.id}><button className={selected === conversation.id ? "conversation active" : "conversation"} onClick={() => openConversation(conversation.id)}><span><strong>{conversation.customer?.display_name ?? "Telegram customer"}</strong>{conversation.unread && <i aria-label="Unread" />}</span><small>{conversation.mode.replaceAll("_", " ")}</small><p>{conversation.last_message_preview ?? "No message preview"}</p></button></li>)}</ul>
          <section className="thread" aria-label="Conversation detail">{!active ? <div className="thread-empty">Select a conversation</div> : <><header><div><h3>{active.customer?.display_name ?? "Telegram customer"}</h3><p>Version {active.version} · {active.assignment?.display_name ?? "Unassigned"}</p></div></header>{salesState && <section className="sales-state" aria-label="Conversation memory"><strong>{salesState.state.conversation?.stage?.replaceAll("_", " ") ?? salesState.sales_stage.replaceAll("_", " ")}</strong><span>{salesState.state.customer_profile?.business_category ?? "No business category yet"}</span><small>{[salesState.state.customer_profile?.business_description, salesState.state.customer_profile?.products?.join(", "), ...Object.entries(salesState.state.campaign ?? {}).filter(([, value]) => value !== null && value !== false).map(([key, value]) => `${key}: ${String(value)}`)].filter(Boolean).join(" · ") || "No durable customer details collected"}</small></section>}<div className="mode-controls" aria-label="Conversation mode">{modes.map((mode) => <button key={mode} disabled={saving || active.mode === mode} onClick={() => setMode(active, mode)}>{mode.replaceAll("_", " ")}</button>)}</div>{messages.some((message) => message.direction === "INBOUND" && message.text === null && !message.deleted_at) && <div className="state-panel"><h4>Captionless banner review</h4><p>Review the creative manually before the held customer question is answered.</p><button disabled={saving} onClick={() => resolveCreativeReview(true)}>Approve creative</button><button disabled={saving} onClick={() => resolveCreativeReview(false)}>Reject creative</button></div>}{active.mode === "HUMAN_ACTIVE" && <div className="state-panel error" role="alert"><h4>AI replies are paused for this conversation</h4><p>This conversation is under human control, so inbound Telegram messages are saved but no LLM request or automatic reply is created. Use AI ACTIVE to release it when it is safe to resume automation.</p></div>}<ol className="messages">{messages.map((message) => <li key={message.id} className={message.direction.toLowerCase()}><small>{message.direction} · revision {message.revision}</small><p>{message.deleted_at ? "Message deleted" : message.text ?? "Unsupported message"}</p></li>)}</ol>{aiDrafts.length > 0 && <section className="ai-drafts"><h4>AI response log</h4>{aiDrafts.map((draft) => <article key={draft.id}><small>{draft.state.replaceAll("_", " ")} · {draft.response_category?.replaceAll("_", " ") ?? "unknown"} · {draft.provider === "application" ? "Database answer (no LLM)" : draft.provider && draft.model ? `LLM: ${draft.provider} / ${draft.model}` : "LLM trace unavailable"}{draft.safe_error_code ? ` · ${draft.safe_error_code}` : ""}</small><p>{draft.text}</p>{["DRAFT_ONLY", "HUMAN_REVIEW", "FAILED"].includes(draft.state) && <button disabled={saving} onClick={() => setReplyText(draft.text)}>Use draft</button>}</article>)}</section>}<form className="reply-composer" onSubmit={(event) => { event.preventDefault(); void sendReply(replyText); }}><textarea aria-label="Reply" value={replyText} onChange={(event) => setReplyText(event.target.value)} placeholder="Write or edit a reply" maxLength={4096} /><button type="submit" disabled={saving || active.mode === "CLOSED" || !replyText.trim()}>Send to Telegram</button></form></>}</section>
        </div>}
      </section>}
    </main>
  );
}
