export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;

  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

function buildRequestInit(
  init: RequestInit = {},
  options: { keepalive?: boolean } = {},
): RequestInit {
  const headers = new Headers(init.headers);
  headers.set("X-Abogen-Client", "1");
  if (!(init.body instanceof FormData) && !headers.has("Content-Type") && init.body !== undefined) {
    headers.set("Content-Type", "application/json");
  }
  return {
    ...init,
    headers,
    credentials: "same-origin",
    ...(options.keepalive ? { keepalive: true } : {}),
  };
}

async function toApiError(res: Response): Promise<ApiError> {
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
    } else if (typeof data?.detail === "string") {
      message = data.detail;
    } else if (typeof data?.error === "string") {
      message = data.error;
    } else if (data?.detail && typeof data.detail === "object") {
      message = Object.entries(data.detail as Record<string, string>)
        .map(([key, value]) => `${key}: ${value}`)
        .join("; ");
    }
  } catch {
    // ignore json parse errors
  }
  return new ApiError(res.status, message, detail);
}

async function apiResponse(path: string, init: RequestInit = {}): Promise<Response> {
  const res = await fetch(path, buildRequestInit(init));
  if (!res.ok) throw await toApiError(res);
  return res;
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const res = await apiResponse(path, init);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export async function apiBlob(path: string, init: RequestInit = {}): Promise<Blob> {
  const res = await apiResponse(path, init);
  return await res.blob();
}

/**
 * Fire-and-forget request for pagehide/visibility handlers. It shares the
 * CSRF header and same-origin credentials with apiFetch while keeping the
 * request alive across navigation.
 */
export function keepaliveApiFetch(path: string, init: RequestInit = {}): void {
  try {
    const requestInit = buildRequestInit(init, { keepalive: true });
    void fetch(path, requestInit).catch(() => {
      // ignore unload/navigation failures
    });
  } catch {
    // ignore unload/navigation failures
  }
}
