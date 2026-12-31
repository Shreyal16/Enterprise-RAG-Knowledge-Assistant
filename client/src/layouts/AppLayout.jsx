import { NavLink, Outlet } from "react-router-dom";
import {
  Activity,
  BarChart3,
  FileText,
  FolderKanban,
  LayoutDashboard,
  LogOut,
  MessageSquareText,
  Search,
  ShieldCheck,
} from "lucide-react";
import { useAuth } from "../context/AuthContext";
import { useWorkspace } from "../context/WorkspaceContext";

const navItems = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard },
  { to: "/chat", label: "Knowledge Chat", icon: MessageSquareText },
  { to: "/retrieval", label: "Retrieval Lab", icon: Search },
  { to: "/documents", label: "Documents", icon: FileText },
  { to: "/workspaces", label: "Workspaces", icon: FolderKanban },
  { to: "/evaluation", label: "RAG Evaluation", icon: BarChart3 },
  { to: "/diagnostics", label: "Diagnostics", icon: Activity },
];

export default function AppLayout() {
  const { user, logout } = useAuth();
  const { workspaces, activeWorkspaceId, selectWorkspace } = useWorkspace();

  return (
    <div className="flex h-screen w-full overflow-hidden bg-slate-950 text-slate-100">
      <aside className="flex w-64 shrink-0 flex-col border-r border-slate-800 bg-slate-900/90">
        <div className="flex items-center gap-3 border-b border-slate-800 px-5 py-4">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-indigo-600/20 text-indigo-400 ring-1 ring-indigo-500/40">
            <ShieldCheck className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-sm font-semibold tracking-tight text-slate-100">Enterprise RAG</h1>
            <p className="text-[11px] text-emerald-400">100% Local • Offline</p>
          </div>
        </div>

        <div className="border-b border-slate-800 p-3">
          <label className="mb-1 block px-1 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
            Active Workspace
          </label>
          <select
            value={activeWorkspaceId || ""}
            onChange={(e) => selectWorkspace(e.target.value)}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-200 outline-none focus:border-indigo-500"
          >
            {workspaces.length === 0 && <option value="">No workspace yet</option>}
            {workspaces.map((ws) => (
              <option key={ws.id} value={ws.id}>
                {ws.name} ({ws.role})
              </option>
            ))}
          </select>
        </div>

        <nav className="flex-1 space-y-1 p-3">
          {navItems.map(({ to, label, icon: Icon }) => (
            <NavLink
              key={to}
              to={to}
              end={to === "/"}
              className={({ isActive }) =>
                `flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
                  isActive
                    ? "bg-indigo-600/20 text-indigo-300 ring-1 ring-indigo-500/30"
                    : "text-slate-400 hover:bg-slate-800/70 hover:text-slate-100"
                }`
              }
            >
              <Icon className="h-4 w-4 shrink-0" />
              {label}
            </NavLink>
          ))}
        </nav>

        <div className="border-t border-slate-800 p-4 text-xs text-slate-400">
          <div className="flex items-center justify-between">
            <span>LLM</span>
            <span className="font-mono text-slate-200">qwen3-4b-q3</span>
          </div>
          <div className="mt-1 flex items-center justify-between">
            <span>Storage</span>
            <span className="font-mono text-emerald-400">D:\rag\storage</span>
          </div>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center justify-between border-b border-slate-800 bg-slate-900/50 px-6">
          <div className="flex items-center gap-3">
            <span className="text-sm font-medium text-slate-300">Enterprise AI Knowledge Assistant</span>
            <span className="hidden items-center gap-1.5 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300 sm:inline-flex">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
              Zero Cloud AI APIs
            </span>
          </div>
          <div className="flex items-center gap-3">
            <span className="text-xs text-slate-400">{user?.email}</span>
            <button
              type="button"
              onClick={logout}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-700"
            >
              <LogOut className="h-3.5 w-3.5" /> Sign Out
            </button>
          </div>
        </header>

        <main className="flex-1 overflow-y-auto p-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
