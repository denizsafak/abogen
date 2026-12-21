import { Globe } from "lucide-react";
import { Dropdown } from "../ui";
import {
  compareLanguagesByPopularity,
  languageSearchText,
  resolveLanguageOptionCode,
} from "../../lib/languageSystem";
import { LanguageFlagIcon } from "./VoiceIcons";

export interface LanguageSelectOption {
  code: string;
  label: string;
  nativeName?: string;
}

export interface LanguageSelectProps {
  value: string;
  onChange: (value: string) => void;
  options: LanguageSelectOption[];
  ariaLabel?: string;
  /** Id of a visible label element for the trigger button. */
  ariaLabelledBy?: string;
  /** Id of a visible description element for the trigger button. */
  ariaDescribedBy?: string;
  /** Id for the trigger button, so a visible label can point at it. */
  id?: string;
  disabled?: boolean;
  className?: string;
  menuClassName?: string;
}

function OptionIcon({ code, label }: { code: string; label: string }) {
  if (code.toLowerCase() === "all") {
    return <Globe className="h-3.5 w-3.5 shrink-0 text-[var(--c-ink-3)]" aria-hidden="true" />;
  }
  return <LanguageFlagIcon code={code} label={label} decorative />;
}

/**
 * Language dropdown with flag icons, built on the shared {@link Dropdown}
 * so it inherits the same height, focus, keyboard, portal and animation
 * behaviour as every other dropdown in the app.
 */
export function LanguageSelect({
  value,
  onChange,
  options,
  ariaLabel = "Select language",
  ariaLabelledBy,
  ariaDescribedBy,
  id,
  disabled,
  className,
  menuClassName,
}: LanguageSelectProps) {
  // Display the equivalent supported code when a stale value arrives (for
  // example an old regional code) before the shared settings sync writes it.
  const resolvedValue =
    options.length > 0 ? resolveLanguageOptionCode(options, value) : value;
  const orderedOptions =
    options.length > 50 ? [...options].sort(compareLanguagesByPopularity) : options;
  return (
    <Dropdown
      value={resolvedValue}
      onValueChange={onChange}
      searchable={orderedOptions.length >= 25}
      searchPlaceholder="Search languages..."
      ariaLabel={ariaLabel}
      ariaLabelledBy={ariaLabelledBy}
      ariaDescribedBy={ariaDescribedBy}
      id={id}
      disabled={disabled}
      className={className}
      menuClassName={menuClassName}
      options={orderedOptions.map((opt) => ({
        value: opt.code,
        label: opt.label,
        searchText: languageSearchText(opt.code, opt.label, opt.nativeName),
        icon: <OptionIcon code={opt.code} label={opt.label} />,
      }))}
    />
  );
}
