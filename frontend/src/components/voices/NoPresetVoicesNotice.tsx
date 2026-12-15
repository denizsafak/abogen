import { cn } from "../ui";

export interface NoPresetVoicesNoticeProps {
  /** Engine or model label used in the action's accessible title. */
  engineName?: string;
  /** True when the engine, its weights and its runtime are ready to speak. */
  isSetUp: boolean;
  /** Opens the engine setup flow (install weights, prepare the runtime). */
  onSetUp?: () => void;
  /** Opens the voice cloner for this engine. */
  onCloneVoice?: () => void;
  /** Opens the voice designer for this engine. */
  onDesignVoice?: () => void;
  /**
   * Present when built-in preset rows exist for this model but their weights
   * are not installed yet. Renders the preset requirement notice instead of
   * the no-built-in-voices copy.
   */
  missingPresetName?: string;
  /** Opens the model setup pop-up for the missing preset weights. */
  onInstallPreset?: () => void;
  className?: string;
}

/**
 * Inline text action for the notice. Deliberately plain: no card, border,
 * fill or icon, only underlined accent text with a 44px touch target on
 * small screens.
 */
const TEXT_ACTION =
  "ds-focus inline-flex min-h-11 cursor-pointer items-center px-0.5 font-medium text-[var(--c-accent)] underline underline-offset-2 transition-colors motion-reduce:transition-none hover:text-[var(--c-ink)] sm:min-h-0";

/**
 * One shared, minimal notice for models that ship no built in preset voices
 * or whose preset weights are not installed yet. It describes the voice paths
 * that are actually available (design, clone, or both), and renders as plain
 * prose with inline text actions instead of a card.
 */
export function NoPresetVoicesNotice({
  engineName,
  isSetUp,
  onSetUp,
  onCloneVoice,
  onDesignVoice,
  missingPresetName,
  onInstallPreset,
  className,
}: NoPresetVoicesNoticeProps) {
  const target = engineName?.trim() || "this model";
  const paragraphClass = cn(
    "text-xs leading-relaxed text-[var(--c-ink-2)]",
    className,
  );

  if (missingPresetName) {
    const canInstall = Boolean(onInstallPreset);
    const canDesign = Boolean(onDesignVoice);
    const canClone = Boolean(onCloneVoice);
    return (
      <p className={paragraphClass}>
        Built-in preset voices require{" "}
        <span className="font-medium text-[var(--c-ink)]">{missingPresetName}</span>.{" "}
        {canInstall && (
          <button
            type="button"
            onClick={onInstallPreset}
            title={`Install ${missingPresetName} for ${target}`}
            className={TEXT_ACTION}
          >
            Install model
          </button>
        )}
        {canInstall && (canDesign || canClone) ? " or " : null}
        {canDesign && (
          <button
            type="button"
            onClick={onDesignVoice}
            title={`Design a voice for ${target}`}
            className={TEXT_ACTION}
          >
            Design a voice
          </button>
        )}
        {canDesign && canClone ? " or " : null}
        {canClone && (
          <button
            type="button"
            onClick={onCloneVoice}
            title={`Clone a voice for ${target}`}
            className={TEXT_ACTION}
          >
            Clone a voice
          </button>
        )}
        .
      </p>
    );
  }

  const canDesign = Boolean(onDesignVoice);
  const canClone = Boolean(onCloneVoice);

  if (!isSetUp) {
    if (canDesign && canClone) {
      return (
        <p className={paragraphClass}>
          This model has no built in voices. Set it up, then design or clone a voice to use it.{" "}
          <button
            type="button"
            onClick={onSetUp}
            title={`Set up ${target}`}
            className={TEXT_ACTION}
          >
            Set up
          </button>
        </p>
      );
    }
    if (canDesign) {
      return (
        <p className={paragraphClass}>
          This model has no built in voices. Set it up, then design a voice to use it.{" "}
          <button
            type="button"
            onClick={onSetUp}
            title={`Set up ${target}`}
            className={TEXT_ACTION}
          >
            Set up
          </button>
        </p>
      );
    }
    return (
      <p className={paragraphClass}>
        This model has no built in voices. Set it up, then clone a voice to use it.{" "}
        <button
          type="button"
          onClick={onSetUp}
          title={`Set up ${target}`}
          className={TEXT_ACTION}
        >
          Set up
        </button>
      </p>
    );
  }

  if (canDesign && canClone) {
    return (
      <p className={paragraphClass}>
        This model has no built in voices. Design or clone one to use it.{" "}
        <button
          type="button"
          onClick={onDesignVoice}
          title={`Design a voice for ${target}`}
          className={TEXT_ACTION}
        >
          Design a voice
        </button>{" "}
        or{" "}
        <button
          type="button"
          onClick={onCloneVoice}
          title={`Clone a voice for ${target}`}
          className={TEXT_ACTION}
        >
          Clone a voice
        </button>
        .
      </p>
    );
  }

  if (canDesign) {
    return (
      <p className={paragraphClass}>
        This model has no built in voices. Design a voice to use it.{" "}
        <button
          type="button"
          onClick={onDesignVoice}
          title={`Design a voice for ${target}`}
          className={TEXT_ACTION}
        >
          Design a voice
        </button>
      </p>
    );
  }

  return (
    <p className={paragraphClass}>
      This model has no built in voices. Clone a voice to use it.{" "}
      <button
        type="button"
        onClick={onCloneVoice}
        title={`Clone a voice for ${target}`}
        className={TEXT_ACTION}
      >
        Clone a voice
      </button>
    </p>
  );
}
