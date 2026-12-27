export interface AuthUser {
  user_id: string;
  email: string;
  full_name: string;
  auth_provider?: string;
}

export interface AuthTokenResponse {
  access_token: string;
  token_type: string;
  user_id: string;
  email: string;
  full_name: string;
}

const TOKEN_STORAGE_KEY = "statyra_access_token";
const API_BASE = (process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000").replace(/\/+$/, "");

export function getStoredAccessToken(): string | null {
  if (typeof window === "undefined") return null;
  return window.sessionStorage.getItem(TOKEN_STORAGE_KEY);
}

export function setStoredAccessToken(token: string): void {
  if (typeof window === "undefined") return;
  window.sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
}

export function clearStoredAccessToken(): void {
  if (typeof window === "undefined") return;
  window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
}

export function consumeOAuthFragmentToken(): string | null {
  if (typeof window === "undefined") return null;
  const hash = window.location.hash.startsWith("#") ? window.location.hash.slice(1) : "";
  if (!hash) return null;
  const params = new URLSearchParams(hash);
  const token = params.get("token")?.trim();
  if (!token) return null;
  setStoredAccessToken(token);
  window.history.replaceState(null, "", `${window.location.pathname}${window.location.search}`);
  return token;
}

async function authRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getStoredAccessToken();
  const headers = new Headers(init.headers);
  if (!headers.has("Content-Type") && init.body) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  if (!res.ok) {
    const errBody = await res.json().catch(() => ({}));
    const message = errBody?.error?.message ?? `Auth request failed (${res.status})`;
    throw new Error(message);
  }
  return (await res.json()) as T;
}

export async function registerAccount(email: string, password: string, fullName = ""): Promise<AuthUser> {
  const data = await authRequest<AuthTokenResponse>("/auth/register", {
    method: "POST",
    body: JSON.stringify({ email, password, full_name: fullName }),
  });
  setStoredAccessToken(data.access_token);
  return { user_id: data.user_id, email: data.email, full_name: data.full_name, auth_provider: "local" };
}

export async function loginAccount(email: string, password: string): Promise<AuthUser> {
  const data = await authRequest<AuthTokenResponse>("/auth/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
  setStoredAccessToken(data.access_token);
  return { user_id: data.user_id, email: data.email, full_name: data.full_name, auth_provider: "local" };
}

export async function fetchCurrentUser(): Promise<AuthUser> {
  return authRequest<AuthUser>("/auth/me", { method: "GET" });
}

export async function logoutAccount(): Promise<void> {
  try {
    await authRequest<{ status: string }>("/auth/logout", { method: "POST" });
  } finally {
    clearStoredAccessToken();
  }
}

export function startGoogleOAuth(redirectTo = "/"): void {
  if (typeof window === "undefined") return;
  const query = new URLSearchParams({ redirect_to: redirectTo });
  window.location.assign(`${API_BASE}/auth/google/start?${query.toString()}`);
}
export async function requestPasswordReset(email: string): Promise<void> {
  await authRequest<{ status?: string }>('/auth/forgot-password', {
    method: 'POST',
    body: JSON.stringify({ email }),
  });
}

export async function confirmPasswordReset(token: string, newPassword: string): Promise<void> {
  await authRequest<{ status?: string }>('/auth/reset-password', {
    method: 'POST',
    body: JSON.stringify({ token, new_password: newPassword }),
  });
}

export async function checkServiceHealth(): Promise<boolean> {
  try {
    const res = await fetch(`${API_BASE}/health`, {
      method: 'GET',
      cache: 'no-store',
    });
    return res.ok;
  } catch {
    return false;
  }
}
