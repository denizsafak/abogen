import { useEffect, useRef, useState } from "react";
import type { ProviderDescriptor } from "../../api/types";
import { useSettings } from "../../lib/settings";
import { useToast } from "../../lib/toast";
import { Button, Dropdown, Input, Modal, ModalFooter, Slider, Switch } from "../ui";
import { SettingsField, SettingsGroup } from "../settings/SettingsField";
import { formatProviderName } from "./voiceUtils";

export interface ProviderSettingsModalProps {
  provider: ProviderDescriptor | null;
  open: boolean;
  onClose: () => void;
}

/**
 * Direction parameters belong to each voice (clones and designs save their own
 * direction; preset voices edit theirs on the voice row), so they never appear
 * as one model-wide control that would override every voice.
 */
const PER_VOICE_DIRECTION_PARAMS = new Set(["instruct", "emo_text"]);

function modelLevelParams(provider: ProviderDescriptor) {
  return (provider.parameters ?? []).filter((param) => {
    const id = String(param.id || param.name || "").trim().toLowerCase();
    if (!id || id === "speed") return false;
    if (PER_VOICE_DIRECTION_PARAMS.has(id)) return false;
    return true;
  });
}

/**
 * Provider-specific configuration modal launched from a provider's Settings button.
 * Reads and persists per-engine parameters under `provider_params[provider.id]` in
 * the shared settings registry (Supertonic quality steps use `supertonic_total_steps`
 * directly). Global Speed and GPU remain unified in Audio / System Settings.
 */
export function ProviderSettingsModal({
  provider: providerProp,
  open,
  onClose,
}: ProviderSettingsModalProps) {
  const { values: settingValues, setValue: setSetting, schemaByKey } = useSettings();
  const { success, error: toastError } = useToast();

  const [extraParams, setExtraParams] = useState<Record<string, unknown>>({});
  const [saving, setSaving] = useState(false);
  const providerRef = useRef<ProviderDescriptor | null>(providerProp);
  if (providerProp) providerRef.current = providerProp;
  const provider = providerProp ?? providerRef.current;

  useEffect(() => {
    if (!open || !provider) return;
    const savedAll =
      settingValues.provider_params && typeof settingValues.provider_params === "object"
        ? (settingValues.provider_params as Record<string, Record<string, unknown>>)
        : {};
    const savedForProvider = savedAll[provider.id] ?? {};
    const initialExtra: Record<string, unknown> = {};
    for (const param of modelLevelParams(provider)) {
      const pKey = String(param.id || param.name || "");
      if (!pKey) continue;
      if (pKey in savedForProvider) {
        initialExtra[pKey] = savedForProvider[pKey];
      } else {
        initialExtra[pKey] = param.default ?? "";
      }
    }
    setExtraParams(initialExtra);
    // Re-seed only when the dialog opens or provider changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, provider]);

  if (!provider || provider.id === "kokoro") return null;

  const isSupertonic = provider.id === "supertonic";
  const displayName = formatProviderName(provider);
  const providerParams = modelLevelParams(provider);
  const isBuiltIn = isSupertonic;
  const hasPerVoiceDirections =
    Boolean(provider.supports_voice_direction) ||
    (provider.parameters ?? []).some((param) =>
      PER_VOICE_DIRECTION_PARAMS.has(
        String(param.id || param.name || "").trim().toLowerCase(),
      ),
    );

  const handleResetDefaults = () => {
    const defaults: Record<string, unknown> = {};
    for (const param of providerParams) {
      const pKey = String(param.id || param.name || "");
      if (pKey) defaults[pKey] = param.default ?? "";
    }
    setExtraParams(defaults);
  };

  const handleSaveExtra = async () => {
    setSaving(true);
    try {
      const cleaned: Record<string, unknown> = {};
      for (const param of providerParams) {
        const pKey = String(param.id || param.name || "");
        if (pKey && pKey in extraParams) {
          cleaned[pKey] = extraParams[pKey];
        }
      }
      const existingAll =
        settingValues.provider_params && typeof settingValues.provider_params === "object"
          ? { ...(settingValues.provider_params as Record<string, Record<string, unknown>>) }
          : {};
      existingAll[provider.id] = cleaned;
      const ok = await setSetting("provider_params", existingAll, { notify: false });
      if (!ok) throw new Error("Provider settings could not be saved.");
      success(`${displayName} settings saved.`);
      onClose();
    } catch (err) {
      toastError(err instanceof Error ? err.message : "Failed to save provider settings");
    } finally {
      setSaving(false);
    }
  };

  // The footer belongs to the modal container, not to the scrollable body,
  // so its divider spans the full panel width and never doubles the last
  // settings separator.
  const footer =
    !isBuiltIn && providerParams.length > 0 ? (
      <ModalFooter
        start={
          <Button variant="ghost" size="sm" onClick={handleResetDefaults}>
            Reset defaults
          </Button>
        }
      >
        <Button variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button variant="primary" disabled={saving} onClick={() => void handleSaveExtra()}>
          {saving ? "Saving..." : "Save Changes"}
        </Button>
      </ModalFooter>
    ) : (
      <ModalFooter>
        <Button variant="secondary" onClick={onClose}>
          Close
        </Button>
      </ModalFooter>
    );

  return (
    <Modal
      open={open}
      onClose={onClose}
      title={`${displayName} Settings`}
      subtitle={provider.description}
      maxWidth="max-w-lg"
      footer={footer}
    >
      <div className="space-y-5">
        {isSupertonic && schemaByKey.get("supertonic_total_steps") && (
          <SettingsGroup>
            <SettingsField item={schemaByKey.get("supertonic_total_steps")!} />
          </SettingsGroup>
        )}

        {!isBuiltIn && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-[var(--c-ink-3)] tabular-nums">
              <span>
                Engine ID: <span className="font-mono text-[var(--c-ink-2)]">{provider.id}</span>
              </span>
              <span>
                Version: <span className="font-mono text-[var(--c-ink-2)]">{provider.version}</span>
              </span>
              <span>{provider.voices.length} voices</span>
            </div>

            {providerParams.length > 0 ? (
              <div className="space-y-4 border-t border-[var(--c-border)] pt-4">
                {providerParams.map((param) => {
                  const pKey = String(param.id || param.name || "");
                  if (!pKey) return null;
                  const pLabel = String(param.name || param.id);
                  const pHelp = param.description || "";
                  const pType = String(param.type || typeof param.default || "string").toLowerCase();
                  const isBool = pType === "boolean" || pType === "bool";
                  const isNumeric = pType === "int" || pType === "float";
                  const val = extraParams[pKey] ?? param.default ?? "";
                  const hasRange = isNumeric && param.min !== null && param.min !== undefined && param.max !== null && param.max !== undefined;
                  const options =
                    Array.isArray(param.options) && param.options.length > 0
                      ? param.options
                      : null;

                  return (
                    <div key={pKey} className="space-y-1.5">
                      <div className="flex items-center justify-between gap-3">
                        <span className="text-[13px] font-medium text-[var(--c-ink)]">{pLabel}</span>
                        {isBool && (
                          <Switch
                            checked={Boolean(val)}
                            onChange={(checked) =>
                              setExtraParams((prev) => ({ ...prev, [pKey]: checked }))
                            }
                            label={pLabel}
                          />
                        )}
                        {hasRange && (
                          <span className="font-mono text-xs tabular-nums text-[var(--c-ink-2)]">
                            {pType === "int" ? Math.round(Number(val)) : Number(val).toFixed(2)}
                          </span>
                        )}
                      </div>
                      {pHelp && <p className="text-[11px] leading-relaxed text-[var(--c-ink-3)]">{pHelp}</p>}

                      {!isBool && options && (
                        <Dropdown
                          value={String(val)}
                          onValueChange={(nextVal) =>
                            setExtraParams((prev) => ({ ...prev, [pKey]: nextVal }))
                          }
                          ariaLabel={pLabel}
                          options={options.map((opt) => ({
                            value: String(opt.value),
                            label: String(opt.label || opt.value),
                          }))}
                        />
                      )}

                      {!isBool && !options && hasRange && (
                        <Slider
                          min={Number(param.min)}
                          max={Number(param.max)}
                          step={param.step ?? (pType === "int" ? 1 : 0.05)}
                          value={Number(val)}
                          label={pLabel}
                          onChange={(e) => {
                            const num = Number(e.target.value);
                            setExtraParams((prev) => ({
                              ...prev,
                              [pKey]: pType === "int" ? Math.round(num) : num,
                            }));
                          }}
                        />
                      )}

                      {!isBool && !options && !hasRange && (
                        <Input
                          type={isNumeric ? "number" : "text"}
                          min={param.min ?? undefined}
                          max={param.max ?? undefined}
                          step={param.step ?? (pType === "float" ? "0.05" : undefined)}
                          value={String(val)}
                          aria-label={pLabel}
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
            ) : (
              <p className="text-xs text-[var(--c-ink-3)] border-t border-[var(--c-border)] pt-3">
                This engine uses the global Speech Speed, Language, and Hardware Acceleration settings.
              </p>
            )}
            {hasPerVoiceDirections && (
              <p className="border-t border-[var(--c-border)] pt-3 text-[11px] leading-relaxed text-[var(--c-ink-3)]">
                Voice direction is set per voice. Edit a cloned or designed
                voice in its studio, or use the voice row menu in Voices to set
                a preset voice's direction.
              </p>
            )}
          </div>
        )}
      </div>
    </Modal>
  );
}
