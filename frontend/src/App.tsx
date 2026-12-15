import { lazy, Suspense } from "react";
import { BrowserRouter, Navigate, Route, Routes, useParams } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ModelDownloadNotice } from "./api/sse";
import { AppShell } from "./components/layout/AppShell";
import { ScrollManager } from "./components/layout/ScrollManager";
import { ConnectionGate } from "./components/layout/ConnectionGate";
import { ModelSetupProvider } from "./components/models/ModelSetupProvider";
import { DialogProvider, LoadingState, ToastContainer } from "./components/ui";
import { BookPlayerProvider } from "./lib/bookPlayer";
import { SettingsProvider } from "./lib/settings";
import { ThemeProvider } from "./lib/theme";
import { ToastProvider } from "./lib/toast";

const ActivityPage = lazy(() =>
  import("./pages/ActivityPage").then((m) => ({ default: m.ActivityPage })),
);
const BookDetailPage = lazy(() =>
  import("./pages/BookDetailPage").then((m) => ({ default: m.BookDetailPage })),
);
const LibraryPage = lazy(() =>
  import("./pages/LibraryPage").then((m) => ({ default: m.LibraryPage })),
);
const ModelsPage = lazy(() =>
  import("./pages/ModelsPage").then((m) => ({ default: m.ModelsPage })),
);
const NewAudiobookPage = lazy(() =>
  import("./pages/NewAudiobookPage").then((m) => ({ default: m.NewAudiobookPage })),
);
const ReaderPage = lazy(() =>
  import("./pages/ReaderPage").then((m) => ({ default: m.ReaderPage })),
);
const SettingsPage = lazy(() =>
  import("./pages/SettingsPage").then((m) => ({ default: m.SettingsPage })),
);
const VoicesPage = lazy(() =>
  import("./pages/VoicesPage").then((m) => ({ default: m.VoicesPage })),
);

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      retry: 1,
    },
  },
});

function LegacyStudioRedirect() {
  const { draftId } = useParams<{ draftId: string }>();
  return <Navigate to={draftId ? `/new/${encodeURIComponent(draftId)}` : "/new"} replace />;
}

function LegacyJobRedirect({ reader = false }: { reader?: boolean }) {
  const { jobId } = useParams<{ jobId: string }>();
  if (!jobId) return <Navigate to="/library" replace />;
  const base = `/books/${encodeURIComponent(jobId)}`;
  return <Navigate to={reader ? `${base}/reader` : base} replace />;
}

function RouteLoadingFallback() {
  return <LoadingState label="Loading page..." className="py-16" />;
}

function AppRoutes({
  connected,
  modelNotice,
}: {
  connected: boolean;
  modelNotice: ModelDownloadNotice | null;
}) {
  return (
    <AppShell sseConnected={connected}>
      <ScrollManager />
      <Suspense fallback={<RouteLoadingFallback />}>
        <Routes>
          <Route path="/" element={<NewAudiobookPage />} />
          {/* Routes render only behind the connection gate (see App). */}
          <Route path="/new" element={<NewAudiobookPage />} />
          <Route path="/new/:draftId" element={<NewAudiobookPage />} />
          <Route path="/library" element={<LibraryPage />} />
          <Route path="/library/reader" element={<ReaderPage />} />
          <Route path="/listen/:sessionId" element={<ReaderPage mode="listen-only" />} />
          <Route path="/books/:jobId" element={<BookDetailPage />} />
          <Route path="/books/:jobId/reader" element={<ReaderPage />} />
          <Route path="/voices" element={<VoicesPage />} />
          <Route path="/activity" element={<ActivityPage />} />
          <Route path="/models" element={<ModelsPage modelNotice={modelNotice} />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/settings/:section" element={<SettingsPage />} />

          {/* Backward-compatible legacy route redirects */}
          <Route path="/queue" element={<Navigate to="/library" replace />} />
          <Route path="/studio/:draftId" element={<LegacyStudioRedirect />} />
          <Route path="/jobs/:jobId" element={<LegacyJobRedirect />} />
          <Route path="/jobs/:jobId/reader" element={<LegacyJobRedirect reader />} />
          <Route path="/overrides" element={<Navigate to="/settings?section=pronunciations" replace />} />
          <Route path="/books" element={<Navigate to="/new?source=calibre" replace />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Suspense>
    </AppShell>
  );
}

/**
 * Root application component providing the query cache, the one shared
 * settings store, backend-synced theme, swipeable toast notifications,
 * the shared in-app dialog system, persistent book playback state, and
 * the router. Provider order matters: settings writes notify through
 * toasts, and the theme provider reads the `theme` setting from the
 * shared store.
 *
 * The connection gate wraps the router: until the backend answers an
 * authorized probe (and whenever it later stays unreachable or rejects
 * this browser's sign-in), the gate shows a landing / connection-lost /
 * sign-in screen instead of the app shell - never a bare data-less UI.
 * Providers above the gate stay mounted across reconnects so theme,
 * settings and the book player survive a dropped connection.
 */
export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <SettingsProvider>
          <ThemeProvider>
            <DialogProvider>
              <BookPlayerProvider>
                <ConnectionGate>
                  {({ connected, modelNotice }) => (
                    <BrowserRouter>
                      <ModelSetupProvider>
                        <AppRoutes connected={connected} modelNotice={modelNotice} />
                      </ModelSetupProvider>
                    </BrowserRouter>
                  )}
                </ConnectionGate>
                <ToastContainer />
              </BookPlayerProvider>
            </DialogProvider>
          </ThemeProvider>
        </SettingsProvider>
      </ToastProvider>
    </QueryClientProvider>
  );
}

export default App;
