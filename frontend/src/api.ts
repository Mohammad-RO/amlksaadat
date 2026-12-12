import { requestJson } from "./http";
import type { OfficeSelection, Agent, DescriptionTemplateSettings, DivarColleagues, DivarRefresh, DivarSync, Listing, Role, Session, TelegramFilterSettings } from "./types";
export { ApiError } from "./http";

const TOKEN_KEY = "amlak_token";
type LoginSession = { token: string; role: Role; name: string };

export function token() {
  return localStorage.getItem(TOKEN_KEY);
}

export function saveToken(value: string) {
  localStorage.setItem(TOKEN_KEY, value);
}

export function clearToken() {
  localStorage.removeItem(TOKEN_KEY);
}

function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  const current = token();
  if (current) headers.set("Authorization", `Bearer ${current}`);
  return requestJson<T>(`/api${path}`, { ...options, headers });
}

export function sendLoginOtp(role: "agent" | "admin", phone: string) {
  return request<{ challenge_id: string; expires_in: number; resend_after: number }>(`/auth/${role}/send-otp`, {
    method: "POST",
    body: JSON.stringify({ phone }),
  });
}

export async function loginAgent(phone: string, challengeId: string, code: string) {
  const data = await request<LoginSession | OfficeSelection>("/auth/agent", {
    method: "POST",
    body: JSON.stringify({ phone, challenge_id: challengeId, code }),
  });
  if ("token" in data) saveToken(data.token);
  return data;
}

export async function loginAdmin(phone: string, challengeId: string, code: string) {
  const data = await request<LoginSession | OfficeSelection>("/auth/admin", {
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

export async function selectAgentOffice(officeId: number, selectionToken: string) {
  const data = await request<LoginSession>("/auth/agent/select-office", {
    method: "POST",
    body: JSON.stringify({ office_id: officeId, selection_token: selectionToken }),
  });
  saveToken(data.token);
  return data;
}

export async function currentSession() {
  return request<Session>("/auth/me");
}

export async function listAgents() {
  return request<Agent[]>("/admin/agents");
}

export function getTelegramFilters(signal: AbortSignal) {
  return request<TelegramFilterSettings>("/admin/telegram-filters", { signal });
}

export function saveTelegramFilters(settings: TelegramFilterSettings) {
  return request<TelegramFilterSettings>("/admin/telegram-filters", {
    method: "PUT",
    body: JSON.stringify(settings),
  });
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
