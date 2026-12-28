import { Download, Loader2, Settings as SettingsIcon } from "lucide-react";
import type { ModelsCatalogResponse } from "../../api/types";
import { Alert, Button, ProgressBar } from "../ui";

export interface LiveProgressInfo {
  label: string;
  progress: number;
  percent: number;
}

export interface AudioCppRuntimeBannersProps {
  catalogData: ModelsCatalogResponse | undefined;
  audiocppUpdating: boolean;
  runtimeUpdateLive: LiveProgressInfo | null;
  switchingToManaged: boolean;
  alignerBusy: boolean;
  alignerLive: LiveProgressInfo | null;
  onUpdateAudioCpp: () => void;
  onCancelAudioCppUpdate: () => void;
  onUseManagedAudioCpp: () => void;
  onDownloadAligner: () => void;
  onOpenSettings: () => void;
}

/**
 * Shared audio.cpp runtime update, eSpeak NG provisioning, and Qwen3 forced
 * aligner download banners rendered on the Models page.
 */
export function AudioCppRuntimeBanners({
  catalogData,
  audiocppUpdating,
  runtimeUpdateLive,
  switchingToManaged,
  alignerBusy,
  alignerLive,
  onUpdateAudioCpp,
  onCancelAudioCppUpdate,
  onUseManagedAudioCpp,
  onDownloadAligner,
  onOpenSettings,
}: AudioCppRuntimeBannersProps) {
  const audiocpp = catalogData?.audiocpp;
  const releaseTag =
    audiocpp?.release_tag || (audiocpp?.pinned_version ? `v${audiocpp.pinned_version}` : "");
  const installedVersion = audiocpp?.version
    ? `v${String(audiocpp.version).replace(/^v/, "")}`
    : "";

  return (
    <>
      {audiocppUpdating && (
        <Alert
          tone="info"
          title={`Updating audio.cpp runtime${releaseTag ? ` to ${releaseTag}` : ""}`}
        >
          <div className="space-y-1.5" role="status" aria-live="polite">
            <div className="flex flex-wrap items-center justify-between gap-2 text-[11px]">
              <span className="inline-flex min-w-0 items-center gap-1.5 text-[var(--c-ink-2)]">
                <Loader2
                  className="h-3.5 w-3.5 shrink-0 animate-spin text-[var(--c-accent)] motion-reduce:animate-none"
                  aria-hidden="true"
                />
                <span className="truncate font-medium text-[var(--c-ink)]">
                  {runtimeUpdateLive
                    ? runtimeUpdateLive.label
                    : `Downloading pinned audio.cpp${releaseTag ? ` ${releaseTag}` : ""}...`}
                </span>
              </span>
              <div className="flex items-center gap-2">
                {runtimeUpdateLive && (
                  <span className="shrink-0 rounded-full bg-[var(--c-surface)] px-2 py-0.5 tabular-nums text-[var(--c-ink-3)]">
                    {runtimeUpdateLive.percent}%
                  </span>
                )}
                <Button size="sm" variant="ghost" onClick={onCancelAudioCppUpdate}>
                  Cancel
                </Button>
              </div>
            </div>
            <ProgressBar
              value={runtimeUpdateLive?.progress ?? 0}
              accent
              label="audio.cpp runtime update progress"
              className="h-1"
            />
          </div>
        </Alert>
      )}

      {!audiocppUpdating && audiocpp?.state === "update_required" && audiocpp.custom_binary_path && (
        <Alert
          tone="warning"
          title={`Custom audio.cpp binary does not match ${releaseTag || "pinned release"}`}
        >
          <p>{audiocpp.reason}</p>
          {audiocpp.custom_binary_from_env && (
            <p className="mt-1 text-[11px]">
              <code>ABOGEN_AUDIOCPP_BINARY</code> is set in the environment. Unset it and
              restart Abogen to switch to the managed runtime.
            </p>
          )}
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant="secondary"
              disabled={switchingToManaged || Boolean(audiocpp.custom_binary_from_env)}
              onClick={onUseManagedAudioCpp}
            >
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              {switchingToManaged
                ? "Switching..."
                : `Switch to managed audio.cpp${releaseTag ? ` (${releaseTag})` : ""}`}
            </Button>
            <Button size="sm" variant="ghost" onClick={onOpenSettings}>
              <SettingsIcon className="h-3.5 w-3.5" aria-hidden="true" />
              Settings
            </Button>
          </div>
        </Alert>
      )}

      {!audiocppUpdating && audiocpp?.state === "update_required" && !audiocpp.custom_binary_path && (
        <Alert
          tone="warning"
          title={`audio.cpp ${releaseTag || "runtime"} update required`}
        >
          <p>
            {installedVersion
              ? `Installed: ${installedVersion}. Required for this version of Abogen: ${releaseTag}. `
              : `This version of Abogen requires audio.cpp ${releaseTag}. `}
            Downloaded models and saved voices stay untouched.
          </p>
          {audiocpp.offline_mode && (
            <p className="mt-1 text-[11px]">
              Strict Offline Mode paused automatic updates. Disable it once in Settings to
              update audio.cpp.
            </p>
          )}
          <div className="mt-2">
            <Button size="sm" variant="secondary" onClick={onUpdateAudioCpp}>
              <Download className="h-3.5 w-3.5" aria-hidden="true" />
              {`Update audio.cpp${releaseTag ? ` to ${releaseTag}` : ""}`}
            </Button>
          </div>
        </Alert>
      )}

      {audiocpp?.espeak?.available && (
        <div className="flex flex-wrap items-center gap-2 text-[11px] text-[var(--c-ink-3)]">
          <span>
            Phonemizers: eSpeak NG ({audiocpp.espeak.source || audiocpp.espeak.mode})
          </span>
          {audiocpp.japanese?.backend && (
            <span>- Japanese Kokoro ({audiocpp.japanese.backend})</span>
          )}
        </div>
      )}

      {audiocpp?.espeak && !audiocpp.espeak.available && (
        <Alert tone="warning" title="eSpeak NG is needed for some local engines">
          <p>{audiocpp.espeak.reason}</p>
          <p className="mt-1">{audiocpp.espeak.setup_instructions}</p>
          <p className="mt-1 text-[11px]">
            Engines that do not use eSpeak NG and the shared forced aligner work without it.
          </p>
        </Alert>
      )}

      {catalogData?.aligner && !catalogData.aligner.installed && (
        <Alert tone="warning" title="Shared word-level aligner not downloaded yet">
          <p>
            Download {catalogData.aligner.name} ({catalogData.aligner.size_label}) to get
            exact word-level subtitles and Reader highlighting across every TTS
            engine. Without it, subtitles fall back to sentence or chunk timing.
          </p>
          {alignerBusy ? (
            <div className="mt-2 space-y-1.5" role="status" aria-live="polite">
              <div className="flex items-center justify-between gap-2 text-[11px]">
                <span className="inline-flex min-w-0 items-center gap-1.5 text-[var(--c-ink-2)]">
                  <Loader2
                    className="h-3.5 w-3.5 shrink-0 animate-spin text-[var(--c-accent)] motion-reduce:animate-none"
                    aria-hidden="true"
                  />
                  <span className="truncate font-medium text-[var(--c-ink)]">
                    {alignerLive
                      ? alignerLive.label
                      : "Starting the aligner download..."}
                  </span>
                </span>
                {alignerLive && (
                  <span className="shrink-0 rounded-full bg-[var(--c-surface)] px-2 py-0.5 tabular-nums text-[var(--c-ink-3)]">
                    {alignerLive.percent}%
                  </span>
                )}
              </div>
              <ProgressBar
                value={alignerLive?.progress ?? 0}
                accent
                label={`${catalogData.aligner.name} download progress`}
                className="h-1"
              />
            </div>
          ) : (
            <div className="mt-2">
              <Button size="sm" variant="secondary" onClick={onDownloadAligner}>
                <Download className="h-3.5 w-3.5" aria-hidden="true" />
                Download Qwen3 Forced Aligner 0.6B
              </Button>
            </div>
          )}
        </Alert>
      )}
    </>
  );
}
