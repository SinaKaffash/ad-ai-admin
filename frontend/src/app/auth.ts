export type Principal = {
  user_id: string;
  organization_id: string;
  organization_slug: string;
  organization_name: string;
  email: string;
  display_name: string;
  session_expires_at: string;
};

type ApiErrorPayload = {
  error?: { code?: string; message?: string };
  detail?: Array<{ msg?: string }> | string;
};

export async function apiErrorMessage(response: Response, fallback: string): Promise<string> {
  try {
    const payload = (await response.json()) as ApiErrorPayload;
    if (payload.error?.message) return payload.error.message;
    if (typeof payload.detail === "string") return payload.detail;
    const validationMessage = payload.detail?.find((item) => item.msg)?.msg;
    if (validationMessage) return validationMessage;
  } catch {
    // Proxy and infrastructure errors are not guaranteed to contain JSON.
  }
  return fallback;
}

export function csrfToken(): string | null {
  if (typeof document === "undefined") return null;
  const encoded = document.cookie
    .split("; ")
    .find((item) => item.startsWith("ad_ops_csrf="))
    ?.split("=")[1];
  return encoded ? decodeURIComponent(encoded) : null;
}
