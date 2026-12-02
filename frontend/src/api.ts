import type { AdminOfficeSelection, Agent, DescriptionTemplateSettings, DivarColleagues, DivarRefresh, DivarSync, Listing, Office, Role } from "./types";

const TOKEN_KEY = "amlak_token";
type LoginSession = { token: string; role: Role; name: string };

export class ApiError extends Error {
  constructor(message: string, readonly retryAfter = 0) {
    super(message);
  }
}

export function token() {
  return localStorage.getItem(TOKEN_KEY);
}

export function saveToken(value: string) {
  localStorage.setItem(TOKEN_KEY, value);
}

export function clearToken() {
  localStorage.removeItem(TOKEN_KEY);
}

async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body) headers.set("Content-Type", "application/json");
  const current = token();
  if (current) headers.set("Authorization", `Bearer ${current}`);
  const response = await fetch(`/api${path}`, { ...options, headers });
  if (response.status === 204) return undefined as T;
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = typeof body.detail === "string" ? body.detail : "خطا در ارتباط با سرور";
    throw new ApiError(detail, Number(response.headers.get("Retry-After")) || 0);
  }
  return body as T;
}

export async function loginSuperadmin(username: string, password: string) {
  const data = await request<LoginSession>("/auth/superadmin", {
    method: "POST",
    body: JSON.stringify({ username, password }),
  });
  saveToken(data.token);
  return data;
}

export function sendLoginOtp(role: "agent" | "admin", phone: string) {
  return request<{ challenge_id: string; expires_in: number; resend_after: number }>(`/auth/${role}/send-otp`, {
    method: "POST",
    body: JSON.stringify({ phone }),
  });
}

export async function loginAgent(phone: string, challengeId: string, code: string) {
  const data = await request<LoginSession>("/auth/agent", {
    method: "POST",
    body: JSON.stringify({ phone, challenge_id: challengeId, code }),
  });
  saveToken(data.token);
  return data;
}

export async function loginAdmin(phone: string, challengeId: string, code: string) {
  const data = await request<LoginSession | AdminOfficeSelection>("/auth/admin", {
    method: "POST",
    body: JSON.stringify({ phone, challenge_id: challengeId, code }),
  });
  if ("token" in data) saveToken(data.token);
  return data;
}

export async function selectAdminOffice(officeId: number, selectionToken: string) {
  const data = await request<LoginSession>("/auth/admin/select-office", {
    method: "POST",
    body: JSON.stringify({ office_id: officeId, selection_token: selectionToken }),
  });
  saveToken(data.token);
  return data;
}

export async function currentSession() {
  return request<{ role: Role; name: string }>("/auth/me");
}

export function listOffices() {
  return request<Office[]>("/superadmin/offices");
}

export function createOffice(name: string, adminPhones: string[]) {
  return request<Office>("/superadmin/offices", {
    method: "POST",
    body: JSON.stringify({ name, admin_phones: adminPhones }),
  });
}

export function updateOfficeAdminPhones(officeId: number, adminPhones: string[]) {
  return request<Office>(`/superadmin/offices/${officeId}/admin-phones`, {
    method: "PUT",
    body: JSON.stringify({ admin_phones: adminPhones }),
  });
}

export async function listAgents() {
  return request<Agent[]>("/admin/agents");
}

export function getDescriptionTemplate(signal: AbortSignal) {
  return request<DescriptionTemplateSettings>("/admin/description-template", { signal });
}

export function updateDescriptionTemplate(changes: Partial<DescriptionTemplateSettings>) {
  return request<DescriptionTemplateSettings>("/admin/description-template", {
    method: "PATCH",
    body: JSON.stringify(changes),
  });
}

export async function createAgent(name: string, phone: string) {
  return request<Agent>("/admin/agents", {
    method: "POST",
    body: JSON.stringify({ name, phone }),
  });
}

export async function updateAgent(id: number, payload: Partial<Pick<Agent, "name" | "phone" | "is_active">>) {
  return request<Agent>(`/admin/agents/${id}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export async function divarColleagues() {
  return request<DivarColleagues>("/admin/divar/colleagues");
}

export async function saveDivarLink(url: string) {
  return request<DivarColleagues>("/admin/divar/link", {
    method: "POST",
    body: JSON.stringify({ url }),
  });
}

export async function saveDivarPostsLink(url: string) {
  return request<DivarColleagues>("/admin/divar/posts-link", {
    method: "POST",
    body: JSON.stringify({ url }),
  });
}

export async function refreshDivarColleagues() {
  return request<DivarRefresh>("/admin/divar/refresh", { method: "POST" });
}

export async function startDivarSync() {
  return request<DivarSync>("/admin/divar/sync", { method: "POST" });
}

export async function divarSyncStatus() {
  return request<DivarSync>("/admin/divar/sync");
}

export async function pauseDivarSync() {
  return request<DivarSync>("/admin/divar/sync/pause", { method: "POST" });
}

export async function resumeDivarSync() {
  return request<DivarSync>("/admin/divar/sync/resume", { method: "POST" });
}

export async function cancelDivarSync() {
  return request<DivarSync>("/admin/divar/sync/cancel", { method: "POST" });
}

export async function deleteDivarData() {
  return request<DivarColleagues>("/admin/divar/data", { method: "DELETE" });
}

export async function startDivarLogin(phone: string) {
  return request<{ ok: boolean }>("/admin/divar/login/start", {
    method: "POST",
    body: JSON.stringify({ phone }),
  });
}

export async function confirmDivarLogin(code: string) {
  return request<{ ok: boolean }>("/admin/divar/login/confirm", {
    method: "POST",
    body: JSON.stringify({ code }),
  });
}

export async function systemHealth() {
  return request<{ ok: boolean; bot_configured: boolean; archive_configured: boolean }>("/health");
}

export async function myListings() {
  return request<Listing[]>("/listings");
}

export async function createListing(divarUrl: string) {
  return request<Listing>("/listings", {
    method: "POST",
    body: JSON.stringify({ divar_url: divarUrl }),
  });
}

export async function deleteListing(id: number) {
  return request<void>(`/listings/${id}`, { method: "DELETE" });
}
