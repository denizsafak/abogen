import { Volume2, X } from "lucide-react";
import { useAudioDock } from "../lib/audio";
import { Button } from "./ui";

export function AudioDock() {
  const { track, closeDock } = useAudioDock();
  if (!track) return null;

  return (
    <div className="border-t border-[var(--c-border)] bg-[var(--c-sidebar)] px-4 py-2.5">
      <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-[var(--c-accent-soft)] text-[var(--c-accent)]">
            <Volume2 className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <div className="truncate text-xs font-medium text-[var(--c-ink)]">{track.title}</div>
            {track.subtitle && (
              <div className="truncate text-[11px] text-[var(--c-ink-2)]">{track.subtitle}</div>
            )}
          </div>
        </div>
        <audio key={track.src} controls autoPlay src={track.src} className="h-8 flex-1 min-w-60" />
        <Button size="sm" variant="ghost" onClick={closeDock} aria-label="Close player">
          <X className="h-4 w-4" />
        </Button>
      </div>
    </div>
  );
}
