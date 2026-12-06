export interface PlatformBridge {
  readonly host: "webview" | "app" | "browser";
  pickFiles?(opts?: { multiple?: boolean; accept?: string[] }): Promise<string[] | null>;
  pickFolder?(): Promise<string | null>;
}

declare global {
  interface Window {
    __ABOGEN_BRIDGE__?: PlatformBridge;
  }
}

export function getPlatformBridge(): PlatformBridge {
  if (typeof window !== "undefined" && window.__ABOGEN_BRIDGE__) {
    return window.__ABOGEN_BRIDGE__;
  }
  return { host: "browser" };
}
