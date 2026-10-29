import { NavLink, Route, Routes } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { getGmailSync, getHealth, queryKeys } from "./lib/api";
import PipelinePage from "./pages/PipelinePage";
import OpportunityDetailPage from "./pages/OpportunityDetailPage";
import SyncPage from "./pages/SyncPage";
import MailPage from "./pages/MailPage";
import ChatPage from "./pages/ChatPage";
import AgentPage from "./pages/AgentPage";

// App shell — FROZEN by WP0.2 so three frontend agents don't collide here.
// The route table and the nav are the contract:
//
//   /                     PipelinePage           WP2.1  funnel + grid + create
//   /opportunities/:id    OpportunityDetailPage  WP2.2  the tracker page
//   /sync                 SyncPage               WP2.3  Granola inbox
//   /mail                 MailPage               Ingest I3b, Gmail triage
//   /chat                 ChatPage               Phase C, Commit 3
//   /agent                AgentPage              Phase E, Commit 1b
//
// Each agent owns exactly one file under src/pages/. Shared widgets go in
// src/components/ as NEW small files — do not create a shared "everything" file.

const navClass = ({ isActive }: { isActive: boolean }) =>
  `px-3 py-1.5 rounded-md text-sm font-medium ${
    isActive ? "bg-slate-900 text-white" : "text-slate-600 hover:bg-slate-200"
  }`;

/** Mail waiting in triage. Hidden at zero, and while Gmail isn't connected. */
function TriageCount() {
  const { data } = useQuery({ queryKey: queryKeys.gmailSync, queryFn: getGmailSync });
  if (!data?.connected || data.unrouted === 0) return null;
  return (
    <span className="ml-1.5 rounded-full bg-amber-400 px-1.5 text-[11px] font-semibold text-slate-900">
      {data.unrouted}
    </span>
  );
}

function HealthBadge() {
  const { data } = useQuery({ queryKey: queryKeys.health, queryFn: getHealth });
  if (!data) return null;
  const ok = data.db_connected;
  return (
    <span
      className={`text-xs px-2 py-1 rounded-full ${
        ok ? "bg-emerald-100 text-emerald-800" : "bg-red-100 text-red-800"
      }`}
      title={`${data.db} · granola ${data.granola_configured ? "configured" : "not configured"}`}
    >
      {ok ? "db connected" : "db down"}
    </span>
  );
}

export default function App() {
  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl items-center gap-4 px-6 py-3">
          <span className="font-semibold">Job Tracker</span>
          <nav className="flex gap-1">
            <NavLink to="/" end className={navClass}>
              Pipeline
            </NavLink>
            <NavLink to="/sync" className={navClass}>
              Sync
            </NavLink>
            <NavLink to="/mail" className={navClass}>
              Mail
              <TriageCount />
            </NavLink>
            <NavLink to="/chat" className={navClass}>
              Chat
            </NavLink>
            <NavLink to="/agent" className={navClass}>
              Agent
            </NavLink>
          </nav>
          <div className="ml-auto">
            <HealthBadge />
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-6 py-6">
        <Routes>
          <Route path="/" element={<PipelinePage />} />
          <Route path="/opportunities/:id" element={<OpportunityDetailPage />} />
          <Route path="/sync" element={<SyncPage />} />
          <Route path="/mail" element={<MailPage />} />
          <Route path="/chat" element={<ChatPage />} />
          <Route path="/agent" element={<AgentPage />} />
          <Route path="*" element={<p className="text-slate-500">Not found.</p>} />
        </Routes>
      </main>
    </div>
  );
}
