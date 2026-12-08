import { useEffect, useState } from "react";
import { SlidersHorizontal } from "lucide-react";
import type { ProviderDescriptor } from "../../api/types";
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";
import { Button, Input, Modal, ModalFooter, SegmentedControl, Select, Switch } from "../ui";
import { CommitSlider } from "../settings/CommitSlider";
import { formatProviderName } from "./voiceUtils";

export interface ProviderSettingsModalProps {
  provider: ProviderDescriptor | null;
  open: boolean;
  onClose: () => void;
  onOpenVoiceMixer?: () => void;
}

/**
 * Provider-specific configuration modal launched from a provider's gear
 * icon. Built-in engine parameters (Kokoro speed/GPU, Supertonic steps
 * and speed) are global settings, so they read and write the shared
 * settings store and apply instantly - sliders commit once when the
 * adjustment ends, like every other persisted slider. Only generic
 * plugin parameters that are not global settings keep a local draft
 * with an explicit Save in the footer.
 */
export function ProviderSettingsModal({
  provider,
  open,
  onClose,
  onOpenVoiceMixer,
}: ProviderSettingsModalProps) {
  const { values: settingValues, setValue: setSetting, setValues: setSettings } = useSettings();
  const { success, error: toastError } = useToast();

  const [extraParams, setExtraParams] = useState<Record<string, unknown>>({});
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open || !provider) return;
    const initialExtra: Record<string, unknown> = {};
    for (const param of provider.parameters ?? []) {
      const pKey = String(param.id || param.name || "");
      if (!pKey) continue;
      initialExtra[pKey] = settingValues[pKey] ?? param.default ?? "";
    }
    setExtraParams(initialExtra);
    // Re-seed only when the popup opens or the provider changes; typing
    // in extra params is local draft state until Save.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, provider]);

  if (!provider) return null;

  const isSupertonic = provider.id === "supertonic";
  const isKokoro = provider.id === "kokoro";
  const displayName = formatProviderName(provider);
  const providerParams = provider.parameters ?? [];
  const isBuiltIn = isSupertonic || isKokoro;

  const supertonicSteps =
    typeof settingValues.supertonic_total_steps === "number"
      ? settingValues.supertonic_total_steps
      : 8;
  const supertonicSpeed =
    typeof settingValues.supertonic_speed === "number" ? settingValues.supertonic_speed : 1.05;
  const useGpu = settingValues.use_gpu !== false;
  const kokoroSpeed = typeof settingValues.speed === "number" ? settingValues.speed : 1.0;

  const handleSaveExtra = async () => {
    setSaving(true);
    try {
      const patch: Record<string, unknown> = {};
      for (const param of providerParams) {
        const pKey = String(param.id || param.name || "");
        if (pKey && pKey in extraParams) patch[pKey] = extraParams[pKey];
      }
      if (Object.keys(patch).length > 0) {
        const ok = await setSettings(patch, { notify: false });
        if (!ok) throw new Error("Provider settings were not saved.");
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
              <CommitSlider
                min={2}
                max={15}
                step={1}
                value={supertonicSteps}
                onCommit={(v) => void setSetting("supertonic_total_steps", v)}
                ariaLabel="Quality Steps"
                className="w-full"
              />
              <SegmentedControl
                ariaLabel="Quality steps presets"
                size="sm"
                value={String(supertonicSteps)}
                onChange={(v) => void setSetting("supertonic_total_steps", Number(v))}
                options={[4, 6, 8, 12].map((preset) => ({
                  value: String(preset),
                  label: <span className="font-mono">{preset}</span>,
                }))}
              />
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
              <CommitSlider
                min={0.7}
                max={2.0}
                step={0.05}
                value={supertonicSpeed}
                onCommit={(v) => void setSetting("supertonic_speed", v)}
                ariaLabel="Default Speed"
                className="w-full"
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
                onChange={(v) => void setSetting("use_gpu", v)}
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
              <CommitSlider
                min={0.5}
                max={2.5}
                step={0.05}
                value={kokoroSpeed}
                onCommit={(v) => void setSetting("speed", v)}
                ariaLabel="Default Speed"
                className="w-full"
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

        {!isBuiltIn && (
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

        <div className="border-t border-[var(--c-border)] pt-3">
          <ModalFooter>
            {!isBuiltIn && providerParams.length > 0 ? (
              <>
                <Button variant="ghost" onClick={onClose}>
                  Cancel
                </Button>
                <Button variant="primary" disabled={saving} onClick={() => void handleSaveExtra()}>
                  {saving ? "Saving..." : "Save Changes"}
                </Button>
              </>
            ) : (
              <Button variant="secondary" onClick={onClose}>
                Close
              </Button>
            )}
          </ModalFooter>
        </div>
      </div>
    </Modal>
  );
}
