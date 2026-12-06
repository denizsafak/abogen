import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useAbogenEvents } from "./api/sse";
import { AppShell } from "./components/layout/AppShell";
import { AudioDockProvider } from "./lib/audio";
import { ThemeProvider } from "./lib/theme";
import { FindBooksPage } from "./pages/FindBooksPage";
import { JobDetailPage } from "./pages/JobDetailPage";
import { ModelsPage } from "./pages/ModelsPage";
import { OverridesPage } from "./pages/OverridesPage";
import { QueuePage } from "./pages/QueuePage";
import { QuickConvertPage } from "./pages/QuickConvertPage";
import { ReaderPage } from "./pages/ReaderPage";
import { SettingsPage } from "./pages/SettingsPage";
import { StudioPage } from "./pages/StudioPage";
import { VoicesPage } from "./pages/VoicesPage";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      retry: 1,
    },
  },
});

function AppRoutes() {
  const { connected, modelNotice } = useAbogenEvents(queryClient);

  return (
    <AppShell sseConnected={connected}>
      <Routes>
        <Route path="/" element={<QuickConvertPage />} />
        <Route path="/studio/:draftId" element={<StudioPage />} />
        <Route path="/queue" element={<QueuePage />} />
        <Route path="/jobs/:jobId" element={<JobDetailPage />} />
        <Route path="/jobs/:jobId/reader" element={<ReaderPage />} />
        <Route path="/voices" element={<VoicesPage />} />
        <Route path="/overrides" element={<OverridesPage />} />
        <Route path="/books" element={<FindBooksPage />} />
        <Route path="/models" element={<ModelsPage modelNotice={modelNotice} />} />
        <Route path="/settings" element={<SettingsPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </AppShell>
  );
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <AudioDockProvider>
          <BrowserRouter>
            <AppRoutes />
          </BrowserRouter>
        </AudioDockProvider>
      </ThemeProvider>
    </QueryClientProvider>
  );
}
export default App;
