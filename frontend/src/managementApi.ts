import { requestJson } from "./http";
import type { Office, OfficeTelegramSettings } from "./types";

type SuperadminSession = { username: string };

function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  return requestJson<T>(`/api/superadmin${path}`, { ...options, credentials: "same-origin" });
}

export function loginSuperadmin(password: string) {
  return request<SuperadminSession>("/login", {
    method: "POST",
    body: JSON.stringify({ password }),
  });
}

export function currentSuperadminSession() {
  return request<SuperadminSession>("/session");
}

export function logoutSuperadmin() {
  return request<void>("/logout", { method: "POST" });
}

export function listOffices() {
  return request<Office[]>("/offices");
}

export function createOffice(name: string, adminPhones: string[], descriptionTemplateEnabled: boolean, telegramBotToken: string) {
  return request<Office>("/offices", {
    method: "POST",
    body: JSON.stringify({
      name, admin_phones: adminPhones, description_template_enabled: descriptionTemplateEnabled,
      telegram_bot_token: telegramBotToken,
    }),
  });
}

export function updateOffice(officeId: number, name: string, adminPhones: string[], descriptionTemplateEnabled: boolean) {
  return request<Office>(`/offices/${officeId}`, {
    method: "PUT",
    body: JSON.stringify({ name, admin_phones: adminPhones, description_template_enabled: descriptionTemplateEnabled }),
  });
}

export function getOfficeTelegram(officeId: number, signal: AbortSignal) {
  return request<OfficeTelegramSettings>(`/offices/${officeId}/telegram`, { signal });
}

export function saveOfficeTelegram(officeId: number, token: string, enabled: boolean) {
  return request<OfficeTelegramSettings>(`/offices/${officeId}/telegram`, {
    method: "PUT",
    body: JSON.stringify({ token: token || undefined, enabled }),
  });
}
