import { requestJson } from "./http";
import type { Office } from "./types";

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

export function createOffice(name: string, adminPhones: string[]) {
  return request<Office>("/offices", {
    method: "POST",
    body: JSON.stringify({ name, admin_phones: adminPhones }),
  });
}

export function updateOfficeAdminPhones(officeId: number, adminPhones: string[]) {
  return request<Office>(`/offices/${officeId}/admin-phones`, {
    method: "PUT",
    body: JSON.stringify({ admin_phones: adminPhones }),
  });
}
