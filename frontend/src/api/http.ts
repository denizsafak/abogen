export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;

  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("X-Abogen-Client", "1");
  if (!(init.body instanceof FormData) && !headers.has("Content-Type") && init.body !== undefined) {
    headers.set("Content-Type", "application/json");
  }

  const res = await fetch(path, {
    ...init,
    headers,
    credentials: "same-origin",
  });

  if (!res.ok) {
    let message = `HTTP ${res.status}`;
    let detail: unknown = null;
    try {
      const data = await res.json();
      // A structured error payload (for example the GPU fallback contract
      // `{ code, message, gpu_error, estimated_cpu_seconds }`) is the most
      // specific detail: keep it whole so callers can act on `code`.
      const structuredError =
        data?.error && typeof data.error === "object" ? data.error : null;
      detail = structuredError ?? data?.detail ?? data;
      if (typeof structuredError?.message === "string" && structuredError.message.trim()) {
        message = structuredError.message;
      } else if (typeof data?.detail === "string") message = data.detail;
      else if (typeof data?.error === "string") message = data.error;
      else if (data?.detail && typeof data.detail === "object") {
        message = Object.entries(data.detail as Record<string, string>)
          .map(([k, v]) => `${k}: ${v}`)
          .join("; ");
      }
    } catch {
      // ignore json parse errors
    }
    throw new ApiError(res.status, message, detail);
  }

  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export async function apiBlob(path: string, init: RequestInit = {}): Promise<Blob> {
  const headers = new Headers(init.headers);
  headers.set("X-Abogen-Client", "1");
  if (!(init.body instanceof FormData) && !headers.has("Content-Type") && init.body !== undefined) {
    headers.set("Content-Type", "application/json");
  }
  const res = await fetch(path, { ...init, headers, credentials: "same-origin" });
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    let detail: unknown = null;
    try {
      const err = await res.json();
      detail = err?.error ?? err?.detail ?? err;
      if (typeof err?.detail === "string") msg = err.detail;
      else if (typeof err?.error?.message === "string") msg = err.error.message;
    } catch {
      // ignore
    }
    throw new ApiError(res.status, msg, detail);
  }
  return await res.blob();
}
