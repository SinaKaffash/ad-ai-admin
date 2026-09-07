export type InboxViewState = "loading" | "error" | "empty" | "ready";

export function inboxViewState(input: {
  loading: boolean;
  error: string | null;
  count: number;
}): InboxViewState {
  if (input.loading) return "loading";
  if (input.error) return "error";
  return input.count === 0 ? "empty" : "ready";
}
