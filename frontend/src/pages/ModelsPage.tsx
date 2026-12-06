import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, CircleDashed, Download, Square } from "lucide-react";
import { api } from "../api/client";
import type { ModelDownloadNotice } from "../api/sse";
import { Badge, Button, Card, ProgressBar } from "../components/ui";

export function ModelsPage({ modelNotice }: { modelNotice: ModelDownloadNotice | null }) {
  const queryClient = useQueryClient();

  const { data, isLoading } = useQuery({
    queryKey: ["models-status"],
    queryFn: api.getModelsStatus,
  });

  const voicesInstalled = (data?.kokoro_voices ?? []).filter((v) => v.installed).length;
  const voicesTotal = data?.kokoro_voices.length ?? 0;

  return (
    <div className="mx-auto max-w-4xl space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Offline Models</h1>
          <p className="text-sm text-[var(--text-muted)]">
            Pre-download Kokoro weights, voice tensors, and spaCy models for offline use.
          </p>
        </div>

        <div className="flex gap-2">
          {data?.downloading ? (
            <Button
              variant="danger"
              onClick={async () => {
                await api.cancelModelDownload();
                await queryClient.invalidateQueries({ queryKey: ["models-status"] });
              }}
            >
              <Square className="h-4 w-4" />
              Cancel Download
            </Button>
          ) : (
            <Button
              variant="primary"
              onClick={async () => {
                await api.startModelDownload();
                await queryClient.invalidateQueries({ queryKey: ["models-status"] });
              }}
            >
              <Download className="h-4 w-4" />
              Download All Missing
            </Button>
          )}
        </div>
      </div>

      {modelNotice && (
        <Card className="p-4 space-y-2">
          <div className="flex items-center justify-between text-xs">
            <span className="font-medium">{modelNotice.message}</span>
            <Badge tone="accent">{modelNotice.status}</Badge>
          </div>
          {modelNotice.progress !== null && <ProgressBar value={modelNotice.progress} />}
        </Card>
      )}

      {isLoading || !data ? (
        <Card className="p-8 text-center text-sm text-[var(--text-muted)]">
          Checking local model cache...
        </Card>
      ) : (
        <div className="space-y-4">
          <Card className="p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold">Kokoro Model Files</h2>
              <Button
                size="sm"
                disabled={data.downloading}
                onClick={() => void api.startModelDownload(["model"])}
              >
                Download Model
              </Button>
            </div>
            <div className="divide-y divide-[var(--border)] rounded-lg border border-[var(--border)]">
              {data.kokoro_model.map((item) => (
                <div key={item.id} className="flex items-center justify-between px-3 py-2 text-sm">
                  <span className="font-mono text-xs">{item.label}</span>
                  {item.installed ? (
                    <Badge tone="success">
                      <CheckCircle2 className="h-3 w-3" /> Installed
                    </Badge>
                  ) : (
                    <Badge>
                      <CircleDashed className="h-3 w-3" /> Missing
                    </Badge>
                  )}
                </div>
              ))}
            </div>
          </Card>

          <Card className="p-4 space-y-3">
            <div className="flex items-center justify-between">
              <div>
                <h2 className="text-sm font-semibold">Kokoro Voices</h2>
                <p className="text-xs text-[var(--text-muted)]">
                  {voicesInstalled} / {voicesTotal} cached locally
                </p>
              </div>
              <Button
                size="sm"
                disabled={data.downloading}
                onClick={() => void api.startModelDownload(["voices"])}
              >
                Download Voices
              </Button>
            </div>
            <ProgressBar value={voicesTotal > 0 ? voicesInstalled / voicesTotal : 0} />
          </Card>

          <Card className="p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold">spaCy Language Models</h2>
              <Button
                size="sm"
                disabled={data.downloading}
                onClick={() => void api.startModelDownload(["spacy"])}
              >
                Download spaCy
              </Button>
            </div>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {data.spacy_models.map((item) => (
                <div
                  key={item.id}
                  className="flex items-center justify-between rounded-lg border border-[var(--border)] px-3 py-2 text-xs"
                >
                  <span className="font-mono">{item.label}</span>
                  {item.installed ? (
                    <Badge tone="success">Installed</Badge>
                  ) : (
                    <Badge>Missing</Badge>
                  )}
                </div>
              ))}
            </div>
          </Card>
        </div>
      )}
    </div>
  );
}
