import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import "./index.css";
import App from "./App.tsx";

// TanStack Query owns all server state (fetching, caching, loading/error).
// One client for the whole app. Query KEYS are frozen in lib/api.ts so the
// three screen agents invalidate each other's caches consistently.
const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // Local single-user app: refetching on every window focus is noise.
      refetchOnWindowFocus: false,
      retry: 1,
    },
  },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
