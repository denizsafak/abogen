import { BrowserRouter, Navigate, Route, Routes, useParams } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useAbogenEvents } from "./api/sse";
import { AppShell } from "./components/layout/AppShell";
import { ToastContainer } from "./components/ui";
import { BookPlayerProvider } from "./lib/bookPlayer";
import { ThemeProvider } from "./lib/theme";
import { ToastProvider } from "./lib/toast";
import { BookDetailPage } from "./pages/BookDetailPage";
import { LibraryPage } from "./pages/LibraryPage";
import { NewAudiobookPage } from "./pages/NewAudiobookPage";
import { ReaderPage } from "./pages/ReaderPage";
import { SettingsPage } from "./pages/SettingsPage";
import { VoicesPage } from "./pages/VoicesPage";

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

function AppRoutes() {
  const { connected, modelNotice } = useAbogenEvents(queryClient);

  return (
    <AppShell sseConnected={connected}>
      <Routes>
        <Route path="/" element={<NewAudiobookPage />} />
        <Route path="/new" element={<NewAudiobookPage />} />
        <Route path="/new/:draftId" element={<NewAudiobookPage />} />
        <Route path="/library" element={<LibraryPage />} />
        <Route path="/library/reader" element={<ReaderPage />} />
        <Route path="/listen/:sessionId" element={<ReaderPage mode="listen-only" />} />
        <Route path="/books/:jobId" element={<BookDetailPage />} />
        <Route path="/books/:jobId/reader" element={<ReaderPage />} />
        <Route path="/voices" element={<VoicesPage />} />
        <Route path="/settings" element={<SettingsPage modelNotice={modelNotice} />} />

        {/* Backward-compatible legacy route redirects */}
        <Route path="/queue" element={<Navigate to="/library" replace />} />
        <Route path="/studio/:draftId" element={<LegacyStudioRedirect />} />
        <Route path="/jobs/:jobId" element={<LegacyJobRedirect />} />
        <Route path="/jobs/:jobId/reader" element={<LegacyJobRedirect reader />} />
        <Route path="/models" element={<Navigate to="/settings?section=providers" replace />} />
        <Route path="/overrides" element={<Navigate to="/settings?section=pronunciations" replace />} />
        <Route path="/books" element={<Navigate to="/new?source=calibre" replace />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
      <ToastContainer />
    </AppShell>
  );
}

/**
 * Root application component providing query cache, backend-synced theme,
 * swipeable toast notifications, persistent book playback state, and router.
 */
export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <ToastProvider>
          <BookPlayerProvider>
            <BrowserRouter>
              <AppRoutes />
            </BrowserRouter>
          </BookPlayerProvider>
        </ToastProvider>
      </ThemeProvider>
    </QueryClientProvider>
  );
}

export default App;
