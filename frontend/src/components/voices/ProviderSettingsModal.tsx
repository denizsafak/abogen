import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { SlidersHorizontal } from "lucide-react";
import { api } from "../../api/client";
import type { ProviderDescriptor } from "../../api/types";
import { useToast } from "../../lib/toast";
import { Button, Input, Modal, Select, Switch, cn } from "../ui";
import { formatProviderName } from "./voiceUtils";

export interface ProviderSettingsModalProps {
  provider: ProviderDescriptor | null;
  open: boolean;
  onClose: () => void;
  onOpenVoiceMixer?: () => void;
}

/**
 * Provider-specific configuration modal launched from a provider's gear icon.
 * Keeps engine parameters (e.g. Supertonic Quality Steps, Kokoro offline mode)
 * scoped to their provider rather than cluttering generic settings pages.
 */
export function ProviderSettingsModal({
  provider,
  open,
  onClose,
  onOpenVoiceMixer,
}: ProviderSettingsModalProps) {
  const queryClient = useQueryClient();
  const { success, error: toastError } = useToast();

  const { data: settingsData } = useQuery({
    queryKey: ["settings"],
    queryFn: api.getSettings,
    enabled: open,
    staleTime: 30_000,
  });

  const settings = settingsData?.settings ?? {};

  const [supertonicSteps, setSupertonicSteps] = useState(8);
  const [supertonicSpeed, setSupertonicSpeed] = useState(1.05);
  const [useGpu, setUseGpu] = useState(true);
  const [kokoroSpeed, setKokoroSpeed] = useState(1.0);
  const [extraParams, setExtraParams] = useState<Record<string, unknown>>({});
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open || !settingsData?.settings) return;
    setSupertonicSteps(
      typeof settings.supertonic_total_steps === "number"
        ? settings.supertonic_total_steps
        : 8
    );
    setSupertonicSpeed(
      typeof settings.supertonic_speed === "number" ? settings.supertonic_speed : 1.05
    );
    setUseGpu(typeof settings.use_gpu === "boolean" ? settings.use_gpu : true);
    setKokoroSpeed(typeof settings.speed === "number" ? settings.speed : 1.0);
    const initialExtra: Record<string, unknown> = {};
    for (const param of provider?.parameters ?? []) {
      const pKey = String(param.id || param.name || "");
      if (!pKey) continue;
      initialExtra[pKey] = settings[pKey] ?? param.default ?? "";
    }
    setExtraParams(initialExtra);
  }, [
    open,
    provider,
    settingsData?.settings,
    settings.supertonic_total_steps,
    settings.supertonic_speed,
    settings.use_gpu,
    settings.speed,
  ]);

  if (!provider) return null;

  const isSupertonic = provider.id === "supertonic";
  const isKokoro = provider.id === "kokoro";
  const displayName = formatProviderName(provider);
  const providerParams = provider.parameters ?? [];

  const handleSave = async () => {
    setSaving(true);
    try {
      const patch: Record<string, unknown> = {};
      if (isSupertonic) {
        patch.supertonic_total_steps = supertonicSteps;
        patch.supertonic_speed = supertonicSpeed;
      } else if (isKokoro) {
        patch.use_gpu = useGpu;
        patch.speed = kokoroSpeed;
      } else if (providerParams.length > 0) {
        for (const param of providerParams) {
          const pKey = String(param.id || param.name || "");
          if (pKey && pKey in extraParams) {
            patch[pKey] = extraParams[pKey];
          }
        }
      }
      if (Object.keys(patch).length > 0) {
        await api.patchSettings(patch);
        await queryClient.invalidateQueries({ queryKey: ["settings"] });
      }
      success(`${displayName} settings saved.`);
      onClose();
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to save provider settings");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={`${displayName} Settings`}
      subtitle={provider.description}
      maxWidth="max-w-lg"
    >
      <div className="space-y-5">
        {isSupertonic && (
          <>
            <div className="space-y-2">
              <div className="flex items-center justify-between text-xs">
                <span className="font-medium text-[var(--c-ink)]">Quality Steps</span>
                <span className="font-mono text-[var(--c-accent)]">{supertonicSteps} steps</span>
              </div>
              <input
                type="range"
                min={2}
                max={15}
                step={1}
                value={supertonicSteps}
                onChange={(e) => setSupertonicSteps(Number(e.target.value))}
                className="w-full accent-[var(--c-accent)]"
              />
              <div className="flex gap-1.5">
                {[4, 6, 8, 12].map((preset) => (
                  <button
                    key={preset}
                    type="button"
                    onClick={() => setSupertonicSteps(preset)}
                    className={cn(
                      "flex-1 rounded-lg py-1 font-mono text-[11px] transition-colors cursor-pointer",
                      supertonicSteps === preset
                        ? "bg-[var(--c-accent)] text-white"
                        : "bg-[var(--c-elevated)] text-[var(--c-ink-2)] hover:text-[var(--c-ink)]"
                    )}
                  >
                    {preset}
                  </button>
                ))}
              </div>
              <p className="text-xs text-[var(--c-ink-3)]">
                Denoising steps for Supertonic 3 (8 is recommended for natural 44.1 kHz speech).
              </p>
            </div>

            <div className="space-y-2 border-t border-[var(--c-border)] pt-4">
              <div className="flex items-center justify-between text-xs">
                <span className="font-medium text-[var(--c-ink)]">Default Speed</span>
                <span className="font-mono text-[var(--c-accent)]">
                  {supertonicSpeed.toFixed(2)}x
                </span>
              </div>
              <input
                type="range"
                min={0.7}
                max={2.0}
                step={0.05}
                value={supertonicSpeed}
                onChange={(e) => setSupertonicSpeed(Number(e.target.value))}
                className="w-full accent-[var(--c-accent)]"
              />
              <p className="text-xs text-[var(--c-ink-3)]">
                Recommended range is 0.90x to 1.50x. Supports 31 languages plus language-agnostic mode.
              </p>
            </div>
          </>
        )}

        {isKokoro && (
          <>
            <div className="flex items-center justify-between gap-4">
              <div>
                <div className="text-sm font-medium text-[var(--c-ink)]">
                  Use GPU Acceleration
                </div>
                <div className="text-xs text-[var(--c-ink-3)]">
                  Use CUDA or MPS hardware acceleration when detected.
                </div>
              </div>
              <Switch
                checked={useGpu}
                onChange={setUseGpu}
                label="Use GPU Acceleration"
              />
            </div>

            <div className="space-y-2 border-t border-[var(--c-border)] pt-4">
              <div className="flex items-center justify-between text-xs">
                <span className="font-medium text-[var(--c-ink)]">Default Speed</span>
                <span className="font-mono text-[var(--c-accent)]">
                  {kokoroSpeed.toFixed(2)}x
                </span>
              </div>
              <input
                type="range"
                min={0.5}
                max={2.5}
                step={0.05}
                value={kokoroSpeed}
                onChange={(e) => setKokoroSpeed(Number(e.target.value))}
                className="w-full accent-[var(--c-accent)]"
              />
            </div>

            {onOpenVoiceMixer && (
              <div className="border-t border-[var(--c-border)] pt-4">
                <Button
                  variant="secondary"
                  onClick={() => {
                    onClose();
                    onOpenVoiceMixer();
                  }}
                >
                  <SlidersHorizontal className="h-3.5 w-3.5 text-[var(--c-accent)]" />
                  Open Kokoro Voice Mixer
                </Button>
              </div>
            )}
          </>
        )}

        {!isSupertonic && !isKokoro && (
          <div className="space-y-4">
            <div className="space-y-1 text-xs text-[var(--c-ink-2)]">
              <p>Provider ID: <span className="font-mono">{provider.id}</span></p>
              <p>Version: <span className="font-mono">{provider.version}</span></p>
              <p>Voices: {provider.voices.length}</p>
            </div>
            {providerParams.length > 0 && (
              <div className="space-y-3 border-t border-[var(--c-border)] pt-3">
                {providerParams.map((param) => {
                  const pKey = String(param.id || param.name || "");
                  if (!pKey) return null;
                  const pLabel = String(param.name || param.id);
                  const pHelp = param.description || "";
                  const pType = String(param.type || typeof param.default || "string").toLowerCase();
                  const isBool = pType === "boolean" || pType === "bool";
                  const val = extraParams[pKey] ?? param.default ?? "";
                  const options = Array.isArray(param.options) && param.options.length > 0
                    ? param.options
                    : null;

                  return (
                    <div key={pKey} className="space-y-1">
                      <div className="flex items-center justify-between gap-3">
                        <span className="text-xs font-medium text-[var(--c-ink)]">{pLabel}</span>
                        {isBool && (
                          <Switch
                            checked={Boolean(val)}
                            onChange={(checked) =>
                              setExtraParams((prev) => ({ ...prev, [pKey]: checked }))
                            }
                          />
                        )}
                      </div>
                      {pHelp && <p className="text-[11px] text-[var(--c-ink-3)]">{pHelp}</p>}
                      {!isBool && options && (
                        <Select
                          value={String(val)}
                          onChange={(e) =>
                            setExtraParams((prev) => ({ ...prev, [pKey]: e.target.value }))
                          }
                        >
                          {options.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label || opt.value}
                            </option>
                          ))}
                        </Select>
                      )}
                      {!isBool && !options && (
                        <Input
                          type={pType === "int" || pType === "float" ? "number" : "text"}
                          min={param.min ?? undefined}
                          max={param.max ?? undefined}
                          step={param.step ?? (pType === "float" ? "0.05" : undefined)}
                          value={String(val)}
                          onChange={(e) => {
                            const raw = e.target.value;
                            const parsed =
                              pType === "int"
                                ? parseInt(raw || "0", 10)
                                : pType === "float"
                                  ? Number(raw || 0)
                                  : raw;
                            setExtraParams((prev) => ({ ...prev, [pKey]: parsed }));
                          }}
                        />
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}

        <div className="flex justify-end gap-2 border-t border-[var(--c-border)] pt-3">
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          {(isSupertonic || isKokoro || providerParams.length > 0) && (
            <Button variant="primary" disabled={saving} onClick={() => void handleSave()}>
              {saving ? "Saving..." : "Save Changes"}
            </Button>
          )}
        </div>
      </div>
    </Modal>
  );
}
