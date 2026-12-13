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
  className?: string;
}

/**
 * Inline text action for the notice. Deliberately plain: no card, border,
 * fill or icon, only underlined accent text with a 44px touch target on
 * small screens.
 */
const TEXT_ACTION =
  "ds-focus inline-flex min-h-11 cursor-pointer items-center px-0.5 font-medium text-[var(--c-accent)] underline underline-offset-2 transition-colors hover:text-[var(--c-ink)] sm:min-h-0";

/**
 * One shared, minimal notice for models that ship no built in preset voices:
 * the engine either still needs setup, or is ready and only needs a cloned
 * reference voice. Renders as plain prose plus one text button.
 */
export function NoPresetVoicesNotice({
  engineName,
  isSetUp,
  onSetUp,
  onCloneVoice,
  className,
}: NoPresetVoicesNoticeProps) {
  const target = engineName?.trim() || "this model";
  return (
    <p className={cn("text-xs leading-relaxed text-[var(--c-ink-2)]", className)}>
      {isSetUp ? (
        <>
          This model has no built in voices. Clone a voice to use it.{" "}
          <button
            type="button"
            onClick={onCloneVoice}
            title={`Clone a voice for ${target}`}
            className={TEXT_ACTION}
          >
            Clone a voice
          </button>
        </>
      ) : (
        <>
          This model has no built in voices. Set it up, then clone a voice to
          use it.{" "}
          <button
            type="button"
            onClick={onSetUp}
            title={`Set up ${target}`}
            className={TEXT_ACTION}
          >
            Set up
          </button>
        </>
      )}
    </p>
  );
}
