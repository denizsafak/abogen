import { useState } from "react";
import { Check, Copy } from "lucide-react";
import { copyToClipboard } from "../../lib/clipboard";
import { IconButton, cn } from "./primitives";

/**
 * Small icon-only clipboard action shared by the Activity drawer, the engine
 * dialogs and any surface that shows long error text. The accessible label
 * stays stable; the tooltip flips to "Copied" for a moment.
 */
export function CopyButton({
  text,
  label = "Copy message",
  title,
  className,
}: {
  text: string;
  label?: string;
  title?: string;
  className?: string;
}) {
  const [copied, setCopied] = useState(false);

  return (
    <IconButton
      type="button"
      className={cn("h-6 w-6 shrink-0", className)}
      title={copied ? "Copied" : title || label}
      aria-label={label}
      onClick={async (event) => {
        event.stopPropagation();
        if (!text) return;
        if (!(await copyToClipboard(text))) return;
        setCopied(true);
        window.setTimeout(() => setCopied(false), 1500);
      }}
    >
      {copied ? (
        <Check className="h-3.5 w-3.5 text-[var(--c-success)]" />
      ) : (
        <Copy className="h-3.5 w-3.5" />
      )}
    </IconButton>
  );
}
