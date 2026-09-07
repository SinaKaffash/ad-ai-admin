"use client";

import { useCallback, useEffect, useState } from "react";

import { inboxViewState } from "./inbox-state";
import { CommercialQueues, type CommercialSection } from "./commercial-queues";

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

const modes: Mode[] = ["AI_ACTIVE", "AI_DRAFT_ONLY", "HUMAN_ACTIVE", "PAUSED", "CLOSED"];

function csrfToken() {
  return document.cookie
    .split("; ")
    .find((item) => item.startsWith("ad_ops_csrf="))
    ?.split("=")[1];
}

export default function Inbox() {
  const [section, setSection] = useState<"inbox" | CommercialSection>("inbox");
  const [items, setItems] = useState<Conversation[]>([]);
  const [messages, setMessages] = useState<Message[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const response = await fetch("/backend/v1/conversations?assignment=mine", {
        credentials: "include",
        cache: "no-store",
      });
      if (!response.ok) {
        throw new Error(response.status === 401 ? "Sign in required" : "Inbox unavailable");
      }
      const data = (await response.json()) as { items: Conversation[] };
      setItems(data.items);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Inbox unavailable");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    void fetch("/backend/v1/conversations?assignment=mine", {
      credentials: "include",
      cache: "no-store",
    })
      .then(async (response) => {
        if (!response.ok) {
          throw new Error(response.status === 401 ? "Sign in required" : "Inbox unavailable");
        }
        return (await response.json()) as { items: Conversation[] };
      })
      .then((data) => {
        if (!cancelled) setItems(data.items);
      })
      .catch((reason: unknown) => {
        if (!cancelled) {
          setError(reason instanceof Error ? reason.message : "Inbox unavailable");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function openConversation(id: string) {
    setSelected(id);
    setError(null);
    try {
      const response = await fetch(`/backend/v1/conversations/${id}`, {
        credentials: "include",
        cache: "no-store",
      });
      if (!response.ok) throw new Error("Conversation unavailable");
      const data = (await response.json()) as { messages: Message[] };
      setMessages(data.messages);
      await fetch(`/backend/v1/conversations/${id}/read`, {
        method: "POST",
        credentials: "include",
        headers: { "X-CSRF-Token": decodeURIComponent(csrfToken() ?? "") },
      });
      setItems((current) =>
        current.map((item) => (item.id === id ? { ...item, unread: false } : item)),
      );
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Conversation unavailable");
    }
  }

  async function setMode(conversation: Conversation, mode: Mode) {
    setSaving(true);
    setError(null);
    const takeover = mode === "HUMAN_ACTIVE";
    const release =
      conversation.mode === "HUMAN_ACTIVE" &&
      (mode === "AI_ACTIVE" || mode === "AI_DRAFT_ONLY");
    try {
      const response = await fetch(
        takeover
          ? `/backend/v1/conversations/${conversation.id}/takeover`
          : release
            ? `/backend/v1/conversations/${conversation.id}/release`
          : `/backend/v1/conversations/${conversation.id}/mode`,
        {
          method: takeover || release ? "POST" : "PUT",
          credentials: "include",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": decodeURIComponent(csrfToken() ?? ""),
          },
          body: takeover ? undefined : JSON.stringify({ mode }),
        },
      );
      if (!response.ok) throw new Error("Mode change was rejected");
      const result = (await response.json()) as { mode: Mode; version: number };
      setItems((current) =>
        current.map((item) =>
          item.id === conversation.id
            ? { ...item, mode: result.mode, version: result.version }
            : item,
        ),
      );
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Mode change failed");
    } finally {
      setSaving(false);
    }
  }

  const view = inboxViewState({ loading, error, count: items.length });
  const active = items.find((item) => item.id === selected) ?? null;

  return (
    <main className="workspace">
      <aside className="sidebar" aria-label="Workspace navigation">
        <div><p className="eyebrow">Ad operations</p><h1>Control desk</h1></div>
        <nav aria-label="Dashboard sections"><ul><li><button onClick={() => setSection("inbox")}>Inbox</button></li><li><button onClick={() => setSection("sales")}>Sales</button></li><li><button onClick={() => setSection("finance")}>Finance review</button></li><li><button onClick={() => setSection("approvals")}>Approvals</button></li></ul></nav>
        <p className="phase-label">Human-operated commercial workflow</p>
      </aside>
      {section !== "inbox" ? <CommercialQueues key={section} section={section} /> : <section className="content">
        <header className="topbar"><div><p className="eyebrow">Assigned conversations</p><h2>Inbox</h2></div><button className="refresh" onClick={load}>Refresh</button></header>
        {view === "loading" && <div className="state-panel" role="status">Loading assigned conversations…</div>}
        {view === "error" && <div className="state-panel error" role="alert"><h3>Inbox could not be loaded</h3><p>{error}</p><button onClick={load}>Try again</button></div>}
        {view === "empty" && <div className="state-panel"><h3>No assigned conversations</h3><p>New assignments will appear here. No sample customer data is shown.</p></div>}
        {view === "ready" && <div className="inbox-grid">
          <ul className="conversation-list" aria-label="Assigned conversations">{items.map((conversation) => <li key={conversation.id}><button className={selected === conversation.id ? "conversation active" : "conversation"} onClick={() => openConversation(conversation.id)}><span><strong>{conversation.customer?.display_name ?? "Telegram customer"}</strong>{conversation.unread && <i aria-label="Unread" />}</span><small>{conversation.mode.replaceAll("_", " ")}</small><p>{conversation.last_message_preview ?? "No message preview"}</p></button></li>)}</ul>
          <section className="thread" aria-label="Conversation detail">{!active ? <div className="thread-empty">Select a conversation</div> : <><header><div><h3>{active.customer?.display_name ?? "Telegram customer"}</h3><p>Version {active.version} · {active.assignment?.display_name ?? "Unassigned"}</p></div></header><div className="mode-controls" aria-label="Conversation mode">{modes.map((mode) => <button key={mode} disabled={saving || active.mode === mode} onClick={() => setMode(active, mode)}>{mode.replaceAll("_", " ")}</button>)}</div><ol className="messages">{messages.map((message) => <li key={message.id} className={message.direction.toLowerCase()}><small>{message.direction} · revision {message.revision}</small><p>{message.deleted_at ? "Message deleted" : message.text ?? "Unsupported message"}</p></li>)}</ol></>}</section>
        </div>}
      </section>}
    </main>
  );
}
