export class ApiError extends Error {
  constructor(message: string, readonly retryAfter = 0, readonly status = 0) {
    super(message);
  }
}

function responseError(response: Response, body: { detail?: unknown } | null) {
  const detail = typeof body?.detail === "string" ? body.detail : "خطا در ارتباط با سرور";
  return new ApiError(detail, Number(response.headers.get("Retry-After")) || 0, response.status);
}

export async function requestJson<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  if (options.body) headers.set("Content-Type", "application/json");
  const response = await fetch(path, { ...options, headers });
  if (response.status === 204) return undefined as T;
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw responseError(response, body);
  }
  return body as T;
}

export async function requestBlob(path: string, options: RequestInit = {}): Promise<Blob> {
  const response = await fetch(path, options);
  if (!response.ok) throw responseError(response, await response.json().catch(() => ({})));
  return response.blob();
}
