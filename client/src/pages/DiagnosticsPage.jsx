import { useCallback, useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Cpu, HardDrive, RefreshCw, XCircle } from "lucide-react";
import {
  fetchGpuHealth,
  fetchHealthSummary,
  fetchStorageDiagnostic,
} from "../services/api";

function StatusBadge({ status }) {
  if (status === "ok") {
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/10 px-2.5 py-0.5 text-xs font-medium text-emerald-300 ring-1 ring-emerald-500/30">
        <CheckCircle2 className="h-3.5 w-3.5" /> ok
      </span>
    );
  }
  if (status === "degraded") {
    return (
      <span className="inline-flex items-center gap-1 rounded-full bg-amber-500/10 px-2.5 py-0.5 text-xs font-medium text-amber-300 ring-1 ring-amber-500/30">
        <AlertTriangle className="h-3.5 w-3.5" /> degraded
      </span>
    );
  }
  return (
    <span className="inline-flex items-center gap-1 rounded-full bg-rose-500/10 px-2.5 py-0.5 text-xs font-medium text-rose-300 ring-1 ring-rose-500/30">
      <XCircle className="h-3.5 w-3.5" /> unavailable
    </span>
  );
}

export default function DiagnosticsPage() {
  const [summary, setSummary] = useState(null);
  const [storage, setStorage] = useState(null);
  const [gpu, setGpu] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const loadDiagnostics = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [sumData, storData, gpuData] = await Promise.all([
        fetchHealthSummary(),
        fetchStorageDiagnostic(),
        fetchGpuHealth(),
      ]);
      setSummary(sumData);
      setStorage(storData);
      setGpu(gpuData);
    } catch (err) {
      setError(err?.response?.data?.detail || err.message || "Failed to reach local FastAPI backend");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadDiagnostics();
  }, [loadDiagnostics]);

  const gpuInfo = gpu?.gpu;

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-xl font-semibold text-slate-100">System Diagnostics</h2>
          <p className="text-sm text-slate-400">
            Live local service health, RTX 3050 VRAM/offload allocation, and D: drive storage checks.
          </p>
        </div>
        <button
          type="button"
          onClick={loadDiagnostics}
          disabled={loading}
          className="inline-flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-sm font-medium text-slate-100 hover:bg-slate-700 disabled:opacity-50"
        >
          <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/40 bg-rose-500/10 p-4 text-sm text-rose-200">
          {error}
        </div>
      )}

      {summary && (
        <section className="card-surface p-5">
          <div className="mb-4 flex items-center justify-between">
            <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-300">
              Service Health
            </h3>
            <StatusBadge status={summary.status} />
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {summary.components.map((comp) => (
              <div
                key={comp.service}
                className="rounded-lg border border-slate-800 bg-slate-950/60 p-3.5"
              >
                <div className="flex items-center justify-between">
                  <span className="font-mono text-xs text-slate-300">{comp.service}</span>
                  <StatusBadge status={comp.status} />
                </div>
                {comp.detail && (
                  <p className="mt-2 truncate text-xs text-slate-400" title={comp.detail}>
                    {comp.detail}
                  </p>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      {gpuInfo && (
        <section className="card-surface p-5">
          <div className="mb-4 flex items-center gap-2">
            <Cpu className="h-4 w-4 text-indigo-400" />
            <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-300">
              GPU & Active Model Allocation
            </h3>
          </div>
          {gpuInfo.available ? (
            <div className="grid grid-cols-2 gap-4 md:grid-cols-4">
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                <p className="text-xs text-slate-400">Device</p>
                <p className="mt-1 text-sm font-medium text-slate-100">{gpuInfo.name}</p>
              </div>
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                <p className="text-xs text-slate-400">VRAM Used / Total</p>
                <p className="mt-1 font-mono text-sm text-slate-100">
                  {gpuInfo.memory_used_mib} / {gpuInfo.memory_total_mib} MiB
                </p>
              </div>
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                <p className="text-xs text-slate-400">VRAM Free</p>
                <p className="mt-1 font-mono text-sm text-emerald-300">
                  {gpuInfo.memory_free_mib} MiB
                </p>
              </div>
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                <p className="text-xs text-slate-400">Utilization / Temp</p>
                <p className="mt-1 font-mono text-sm text-slate-100">
                  {gpuInfo.utilization_gpu_pct}% / {gpuInfo.temperature_c}°C
                </p>
              </div>
            </div>
          ) : (
            <p className="text-sm text-amber-300">GPU unavailable: {gpuInfo.error}</p>
          )}
          {gpu?.loaded_ollama_models?.length > 0 && (
            <div className="mt-4 overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-slate-800 text-slate-400">
                  <tr>
                    <th className="py-2 pr-4">Model</th>
                    <th className="py-2 pr-4">Quant</th>
                    <th className="py-2 pr-4">Context</th>
                    <th className="py-2 pr-4">GPU / CPU Split</th>
                    <th className="py-2">VRAM / Total</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/60 font-mono">
                  {gpu.loaded_ollama_models.map((m) => (
                    <tr key={m.name}>
                      <td className="py-2 pr-4 text-slate-100">{m.name}</td>
                      <td className="py-2 pr-4 text-slate-300">{m.quantization_level || "—"}</td>
                      <td className="py-2 pr-4 text-slate-300">{m.context_length || "—"}</td>
                      <td className="py-2 pr-4 text-amber-300">
                        {m.gpu_pct}% GPU / {m.cpu_pct}% CPU
                        {m.partial_cpu_offload ? " (partial offload)" : m.cpu_only ? " (CPU-only)" : ""}
                      </td>
                      <td className="py-2 text-slate-300">
                        {m.size_vram_mib} / {m.size_mib} MiB
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {storage && (
        <section className="card-surface p-5">
          <div className="mb-4 flex items-center justify-between">
            <div className="flex items-center gap-2">
              <HardDrive className="h-4 w-4 text-emerald-400" />
              <h3 className="text-sm font-semibold uppercase tracking-wider text-slate-300">
                D: Drive Storage Locations
              </h3>
            </div>
            <StatusBadge status={storage.all_paths_on_required_drive ? "ok" : "degraded"} />
          </div>

          <div className="mb-4 grid grid-cols-1 gap-3 sm:grid-cols-2">
            {Object.entries(storage.drives || {}).map(([drive, info]) => (
              <div
                key={drive}
                className="rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs"
              >
                <span className="font-mono font-semibold text-slate-200">{drive}</span>{" "}
                {info.accessible ? (
                  <span className="text-slate-400">
                    {info.free_gib} GiB free / {info.total_gib} GiB total
                  </span>
                ) : (
                  <span className="text-rose-300">inaccessible</span>
                )}
              </div>
            ))}
          </div>

          {storage.warnings?.length > 0 && (
            <div className="mb-4 rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-200">
              {storage.warnings.map((w, i) => (
                <div key={i}>• {w}</div>
              ))}
            </div>
          )}

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-800 text-slate-400">
                <tr>
                  <th className="py-2 pr-4">Variable</th>
                  <th className="py-2 pr-4">Resolved Path</th>
                  <th className="py-2 pr-4">Source</th>
                  <th className="py-2">On {storage.required_drive}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 font-mono">
                {storage.paths.map((p) => (
                  <tr key={p.key}>
                    <td className="py-1.5 pr-4 text-slate-200">{p.key}</td>
                    <td className="py-1.5 pr-4 text-slate-400">{p.resolved_path}</td>
                    <td className="py-1.5 pr-4 text-slate-400">{p.source}</td>
                    <td className={`py-1.5 ${p.on_required_drive ? "text-emerald-400" : "text-rose-400"}`}>
                      {p.on_required_drive ? "YES" : "NO"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
