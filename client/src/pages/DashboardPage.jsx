import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  Cpu,
  Database,
  FileCheck2,
  FileText,
  MessageSquareText,
  RefreshCw,
  ShieldCheck,
  ThumbsUp,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { useWorkspace } from "../context/WorkspaceContext";
import {
  fetchAnalyticsSummary,
  fetchQueryStats,
  fetchWorkspaceActivity,
} from "../services/api";

const STATUS_COLORS = {
  INDEXED: "#10b981",
  FAILED: "#f43f5e",
  PROCESSING: "#6366f1",
  UPLOADED: "#f59e0b",
};

function pct(val) {
  if (val === null || val === undefined) return "—";
  return `${Math.round(val * 100)}%`;
}

export default function DashboardPage() {
  const { activeWorkspace } = useWorkspace();
  const [summary, setSummary] = useState(null);
  const [queryStats, setQueryStats] = useState([]);
  const [activity, setActivity] = useState({ items: [], total: 0, event_types: [] });
  const [eventFilter, setEventFilter] = useState("");
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  const loadDashboard = useCallback(async () => {
    if (!activeWorkspace?.id) return;
    setLoading(true);
    setError(null);
    try {
      const [sum, qStats, act] = await Promise.all([
        fetchAnalyticsSummary(activeWorkspace.id),
        fetchQueryStats(activeWorkspace.id, 14),
        fetchWorkspaceActivity(activeWorkspace.id, {
          event_type: eventFilter || undefined,
          page,
          page_size: 10,
        }),
      ]);
      setSummary(sum);
      setQueryStats(qStats.series || []);
      setActivity(act);
    } catch (err) {
      setError(err?.response?.data?.detail || "Failed to load dashboard metrics.");
    } finally {
      setLoading(false);
    }
  }, [activeWorkspace?.id, eventFilter, page]);

  useEffect(() => {
    setPage(1);
  }, [activeWorkspace?.id, eventFilter]);

  useEffect(() => {
    loadDashboard();
  }, [loadDashboard]);

  const docChartData = useMemo(() => {
    const d = summary?.documents;
    if (!d) return [];
    return [
      { status: "INDEXED", count: d.indexed || 0 },
      { status: "PROCESSING", count: d.processing || 0 },
      { status: "UPLOADED", count: d.uploaded || 0 },
      { status: "FAILED", count: d.failed || 0 },
    ];
  }, [summary]);

  if (!activeWorkspace) {
    return (
      <div className="mx-auto max-w-3xl card-surface p-8 text-center">
        <h2 className="text-lg font-semibold text-slate-100">Welcome to Enterprise AI Knowledge Assistant</h2>
        <p className="mt-2 text-sm text-slate-400">
          Create or select a workspace to view real-time document, query, evaluation, and GPU analytics.
        </p>
        <Link
          to="/workspaces"
          className="mt-4 inline-flex rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-500"
        >
          Go to Workspaces
        </Link>
      </div>
    );
  }

  const docs = summary?.documents || {};
  const chat = summary?.chat || {};
  const gpu = summary?.gpu || {};
  const models = summary?.models || {};
  const evalSnap = summary?.latest_evaluation || null;
  const vramPct =
    gpu.available && gpu.memory_total_mib
      ? Math.min(100, Math.round((gpu.memory_used_mib / gpu.memory_total_mib) * 100))
      : 0;
  const totalPages = Math.max(1, Math.ceil((activity.total || 0) / 10));

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold text-slate-100">
            Analytics Dashboard — {activeWorkspace.name}
          </h2>
          <p className="text-sm text-slate-400">
            Live PostgreSQL, ingestion, chat latency, evaluation, audit log, and RTX GPU telemetry. Zero hardcoded metrics.
          </p>
        </div>
        <button
          type="button"
          onClick={loadDashboard}
          disabled={loading}
          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-slate-200 hover:bg-slate-800 disabled:opacity-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {error && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-2 text-xs text-rose-200">
          {error}
        </div>
      )}

      {/* Primary KPI Strip */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
        {[
          { label: "Total Documents", value: docs.total ?? "—", icon: FileText, sub: `BM25 gen #${docs.index_generation ?? 0}` },
          { label: "Indexed Docs", value: docs.indexed ?? "—", icon: FileCheck2, sub: `${docs.processing ?? 0} processing • ${docs.failed ?? 0} failed` },
          { label: "Total Chunks", value: docs.total_chunks ?? "—", icon: Database, sub: docs.avg_ingestion_ms != null ? `avg ingest ${docs.avg_ingestion_ms} ms` : "no ingest timings" },
          { label: "Conversations / Queries", value: `${chat.total_conversations ?? 0} / ${chat.total_queries ?? 0}`, icon: MessageSquareText, sub: chat.avg_query_latency_ms != null ? `avg ${chat.avg_query_latency_ms} ms` : "no queries yet" },
          { label: "Feedback Satisfaction", value: pct(chat.satisfaction_rate), icon: ThumbsUp, sub: `+${chat.feedback_positive ?? 0} / -${chat.feedback_negative ?? 0}` },
        ].map(({ label, value, icon: Icon, sub }) => (
          <div key={label} className="card-surface p-4">
            <div className="flex items-center justify-between text-[10px] font-medium uppercase tracking-wider text-slate-400">
              <span>{label}</span>
              <Icon className="h-3.5 w-3.5 text-indigo-400" />
            </div>
            <div className="mt-1.5 font-mono text-xl font-semibold text-slate-100">{value}</div>
            <div className="mt-1 text-[10px] text-slate-500">{sub}</div>
          </div>
        ))}
      </div>

      {/* Charts Row */}
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="card-surface p-4">
          <h3 className="mb-3 flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
            <BarChart3 className="h-3.5 w-3.5 text-indigo-400" />
            Document Status Breakdown
          </h3>
          <div className="h-56 w-full">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={docChartData} margin={{ top: 8, right: 12, left: -16, bottom: 4 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                <XAxis dataKey="status" tick={{ fill: "#94a3b8", fontSize: 10 }} />
                <YAxis allowDecimals={false} tick={{ fill: "#94a3b8", fontSize: 10 }} />
                <Tooltip contentStyle={{ background: "#0f172a", border: "1px solid #334155", fontSize: 12 }} />
                <Bar dataKey="count" name="Documents" radius={[4, 4, 0, 0]}>
                  {docChartData.map((entry) => (
                    <Cell key={entry.status} fill={STATUS_COLORS[entry.status] || "#6366f1"} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="card-surface p-4">
          <h3 className="mb-3 flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
            <Activity className="h-3.5 w-3.5 text-emerald-400" />
            Query Activity (Last 14 Days)
          </h3>
          {queryStats.length === 0 ? (
            <div className="flex h-56 items-center justify-center text-xs text-slate-500">
              No queries recorded in this workspace yet. Ask a question in Knowledge Chat to populate this chart.
            </div>
          ) : (
            <div className="h-56 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={queryStats} margin={{ top: 8, right: 12, left: -16, bottom: 4 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="date" tick={{ fill: "#94a3b8", fontSize: 10 }} />
                  <YAxis allowDecimals={false} tick={{ fill: "#94a3b8", fontSize: 10 }} />
                  <Tooltip contentStyle={{ background: "#0f172a", border: "1px solid #334155", fontSize: 12 }} />
                  <Bar dataKey="queries" name="Total Queries" fill="#6366f1" radius={[3, 3, 0, 0]} />
                  <Bar dataKey="abstained" name="Abstained" fill="#f59e0b" radius={[3, 3, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>
      </div>

      {/* Hardware/Models + Latest Eval Snapshot */}
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="card-surface space-y-3 p-4">
          <h3 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
            <Cpu className="h-3.5 w-3.5 text-emerald-400" />
            Local Models & GPU Telemetry
          </h3>
          {gpu.available ? (
            <div className="space-y-2 text-xs">
              <div className="flex items-center justify-between text-slate-200">
                <span className="font-medium">{gpu.name}</span>
                <span className="font-mono text-[11px] text-emerald-300">
                  {gpu.utilization_gpu_pct}% util • {gpu.temperature_c}°C
                </span>
              </div>
              <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-800">
                <div
                  className={`h-full transition-all ${vramPct > 85 ? "bg-amber-400" : "bg-emerald-500"}`}
                  style={{ width: `${vramPct}%` }}
                />
              </div>
              <div className="flex justify-between font-mono text-[10px] text-slate-400">
                <span>VRAM Used: {gpu.memory_used_mib} MiB ({vramPct}%)</span>
                <span>Free: {gpu.memory_free_mib} / {gpu.memory_total_mib} MiB</span>
              </div>
            </div>
          ) : (
            <div className="text-xs text-amber-300">GPU telemetry unavailable: {gpu.error || "nvidia-smi not found"}</div>
          )}

          <div className="grid grid-cols-2 gap-2 border-t border-slate-800 pt-2.5 text-[11px]">
            <div>
              <span className="text-slate-500">Primary LLM:</span>{" "}
              <span className="font-mono text-slate-200">{models.llm_model}</span>
            </div>
            <div>
              <span className="text-slate-500">Context:</span>{" "}
              <span className="font-mono text-slate-200">{models.llm_context_size}</span>
            </div>
            <div>
              <span className="text-slate-500">Embeddings:</span>{" "}
              <span className="font-mono text-slate-200">{models.embedding_model} ({models.embedding_dimensions}d)</span>
            </div>
            <div>
              <span className="text-slate-500">OCR Engine:</span>{" "}
              <span className="font-mono text-slate-200">{models.ocr_engine}</span>
            </div>
            <div className="col-span-2">
              <span className="text-slate-500">Reranker:</span>{" "}
              <span className="font-mono text-slate-200">{models.reranker_model}</span>
            </div>
            {chat.avg_tok_per_s != null && (
              <div className="col-span-2 text-emerald-300">
                Measured Avg Generation Speed: <span className="font-mono">{chat.avg_tok_per_s} tok/s</span>
                {chat.avg_llm_latency_ms != null ? ` • Avg LLM Latency: ${chat.avg_llm_latency_ms} ms` : ""}
              </div>
            )}
          </div>

          {models.loaded_ollama_models?.length > 0 && (
            <div className="border-t border-slate-800 pt-2 text-[10px]">
              <div className="mb-1 uppercase tracking-wider text-slate-500">Currently Loaded in Ollama</div>
              {models.loaded_ollama_models.map((lm) => (
                <div key={lm.name} className="flex justify-between font-mono text-slate-300">
                  <span>{lm.name}</span>
                  <span>{lm.gpu_pct}% GPU / {lm.cpu_pct}% CPU ({lm.size_vram_mib} MiB)</span>
                </div>
              ))}
            </div>
          )}
        </div>

        <div className="card-surface flex flex-col justify-between p-4">
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
                <ShieldCheck className="h-3.5 w-3.5 text-indigo-400" />
                Latest Evaluation Metrics
              </h3>
              <Link to="/evaluation" className="text-[11px] text-indigo-300 hover:underline">
                Open Evaluation →
              </Link>
            </div>
            {evalSnap ? (
              <div className="space-y-3">
                <div className="text-xs text-slate-300">
                  <span className="font-medium text-slate-100">{evalSnap.label || "Run"}</span>
                  <span className="ml-2 text-[11px] text-slate-500">({evalSnap.dataset_name})</span>
                </div>
                <div className="grid grid-cols-3 gap-2">
                  {[
                    { k: "Pass Rate", v: pct(evalSnap.metrics?.pass_rate) },
                    { k: "Faithfulness", v: evalSnap.use_llm_judge ? pct(evalSnap.metrics?.faithfulness) : "—" },
                    { k: "Ctx Recall", v: pct(evalSnap.metrics?.context_recall) },
                    { k: "Ctx Precision", v: pct(evalSnap.metrics?.context_precision) },
                    { k: "MRR", v: evalSnap.metrics?.mrr != null ? evalSnap.metrics.mrr.toFixed(3) : "—" },
                    { k: "Cite Valid", v: pct(evalSnap.metrics?.citation_validity) },
                  ].map((item) => (
                    <div key={item.k} className="rounded-lg border border-slate-800 bg-slate-950/60 p-2.5">
                      <div className="text-[10px] text-slate-400">{item.k}</div>
                      <div className="mt-0.5 font-mono text-sm font-semibold text-slate-100">{item.v}</div>
                    </div>
                  ))}
                </div>
              </div>
            ) : (
              <div className="py-6 text-center text-xs text-slate-500">
                No completed evaluation runs yet. Run the 7-category benchmark on the Evaluation page.
              </div>
            )}
          </div>
          {summary?.failed_jobs?.length > 0 && (
            <div className="mt-4 rounded-lg border border-rose-500/30 bg-rose-500/5 p-3">
              <div className="mb-1.5 flex items-center justify-between text-[11px] font-semibold text-rose-300">
                <span className="flex items-center gap-1">
                  <AlertTriangle className="h-3.5 w-3.5" /> Failed Ingestion Jobs ({summary.failed_jobs.length})
                </span>
                <Link to="/documents" className="text-[10px] underline">
                  Retry in Documents
                </Link>
              </div>
              <ul className="space-y-1 text-[10px] text-slate-300">
                {summary.failed_jobs.slice(0, 4).map((fj) => (
                  <li key={fj.document_id} className="truncate">
                    <span className="font-mono text-rose-200">{fj.filename}:</span> {fj.error_message}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>

      {/* Audit / Activity Log */}
      <div className="card-surface overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-4 py-3">
          <span className="text-xs font-semibold uppercase tracking-wider text-slate-300">
            Recent Activity & Audit Log ({activity.total || 0})
          </span>
          <select
            value={eventFilter}
            onChange={(e) => setEventFilter(e.target.value)}
            className="rounded border border-slate-700 bg-slate-950 px-2.5 py-1 text-[11px] text-slate-200"
          >
            <option value="">All events</option>
            {(activity.event_types || []).map((t) => (
              <option key={t} value={t}>
                {t}
              </option>
            ))}
          </select>
        </div>
        {activity.items?.length === 0 ? (
          <div className="p-6 text-center text-xs text-slate-500">No audit events recorded yet.</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-900/70 text-[10px] uppercase text-slate-400">
                <tr>
                  <th className="px-4 py-2">Timestamp</th>
                  <th className="px-3 py-2">Event</th>
                  <th className="px-3 py-2">User</th>
                  <th className="px-3 py-2">Resource</th>
                  <th className="px-3 py-2">Details</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {activity.items.map((ev) => (
                  <tr key={ev.id} className="hover:bg-slate-800/40">
                    <td className="px-4 py-2 font-mono text-[10px] text-slate-400">
                      {new Date(ev.created_at).toLocaleString()}
                    </td>
                    <td className="px-3 py-2 font-mono text-[11px] text-indigo-300">{ev.event_type}</td>
                    <td className="px-3 py-2 text-[11px] text-slate-300">{ev.user_email || "system"}</td>
                    <td className="px-3 py-2 font-mono text-[10px] text-slate-400">
                      {ev.resource_type || "—"}
                    </td>
                    <td className="max-w-xs truncate px-3 py-2 font-mono text-[10px] text-slate-400">
                      {JSON.stringify(ev.metadata || {})}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {activity.total > 10 && (
          <div className="flex items-center justify-between border-t border-slate-800 px-4 py-2 text-[11px] text-slate-400">
            <span>
              Page {page} / {totalPages}
            </span>
            <div className="flex gap-1.5">
              <button
                type="button"
                disabled={page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                className="rounded border border-slate-700 px-2 py-0.5 hover:bg-slate-800 disabled:opacity-40"
              >
                Prev
              </button>
              <button
                type="button"
                disabled={page >= totalPages}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                className="rounded border border-slate-700 px-2 py-0.5 hover:bg-slate-800 disabled:opacity-40"
              >
                Next
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
