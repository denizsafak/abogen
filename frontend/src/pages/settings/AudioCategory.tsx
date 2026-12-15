import { LlmSetupGuide } from "../../components/settings/LlmSetupGuide";

/**
 * Audio category: the registry fields render above this panel; the optional
 * AI cleanup setup lives here so the category route owns its custom controls.
 */
export function AudioCategory(props: {
  baseUrl: string;
  status?: { state: string; label: string; message: string } | null;
  fetching: boolean;
  testing: boolean;
  onFetch: () => void;
  sample: string;
  onSampleChange: (value: string) => void;
  onTest: () => void;
  testDisabled: boolean;
  output: string | null;
}) {
  return <LlmSetupGuide {...props} />;
}
