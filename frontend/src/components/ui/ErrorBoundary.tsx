import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertTriangle, Home, RotateCcw } from "lucide-react";

export interface ErrorBoundaryProps {
  children: ReactNode;
  scope?: string;
}

interface ErrorBoundaryState {
  hasError: boolean;
  message: string;
}

/**
 * Catch rendering errors inside routes or the root app and present a calm,
 * actionable recovery screen instead of a blank page.
 */
export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = {
    hasError: false,
    message: "",
  };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return {
      hasError: true,
      message: error?.message || "An unexpected error occurred.",
    };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    // Keep diagnostic context minimal in browser console without leaking secrets.
    console.error(`[ErrorBoundary${this.props.scope ? `:${this.props.scope}` : ""}]`, error, info.componentStack);
  }

  private handleReset = (): void => {
    this.setState({ hasError: false, message: "" });
  };

  private handleReload = (): void => {
    window.location.reload();
  };

  private handleGoHome = (): void => {
    this.setState({ hasError: false, message: "" });
    window.location.assign("/");
  };

  render(): ReactNode {
    if (!this.state.hasError) {
      return this.props.children;
    }

    return (
      <div
        role="alert"
        className="mx-auto flex min-h-[280px] max-w-lg flex-col items-center justify-center px-6 py-12 text-center"
      >
        <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-full bg-[var(--c-danger-soft)] text-[var(--c-danger)]">
          <AlertTriangle className="h-6 w-6" aria-hidden="true" />
        </div>
        <h2 className="text-[18px] font-semibold tracking-tight text-[var(--c-ink)]">
          Something went wrong
        </h2>
        <p className="mt-2 text-[13.5px] leading-relaxed text-[var(--c-ink-2)]">
          This screen ran into a problem. You can try again, reload the page, or return home.
        </p>
        <div className="mt-6 flex flex-wrap items-center justify-center gap-2">
          <button
            type="button"
            onClick={this.handleReset}
            className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-md bg-[var(--c-primary)] px-4 text-[13px] font-medium text-[var(--c-primary-ink)] transition-colors hover:bg-[var(--c-primary-hover)] ds-focus"
          >
            <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
            Try again
          </button>
          <button
            type="button"
            onClick={this.handleReload}
            className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-md border border-[var(--c-border-strong)] bg-[var(--c-surface)] px-4 text-[13px] font-medium text-[var(--c-ink)] transition-colors hover:bg-[var(--c-hover)] ds-focus"
          >
            Reload page
          </button>
          <button
            type="button"
            onClick={this.handleGoHome}
            className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-md px-3 text-[13px] font-medium text-[var(--c-ink-2)] transition-colors hover:bg-[var(--c-hover)] hover:text-[var(--c-ink)] ds-focus"
          >
            <Home className="h-3.5 w-3.5" aria-hidden="true" />
            Go Home
          </button>
        </div>
        {this.state.message && (
          <details className="mt-6 w-full rounded-md border border-[var(--c-border)] bg-[var(--c-surface)] px-3.5 py-2.5 text-left">
            <summary className="cursor-pointer text-[12px] font-medium text-[var(--c-ink-3)]">
              Technical details
            </summary>
            <p className="mt-2 break-words font-mono text-[11.5px] text-[var(--c-ink-2)]">
              {this.state.message}
            </p>
          </details>
        )}
      </div>
    );
  }
}
