import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Database,
  Loader2,
  Play,
  ShieldCheck,
  Sparkles,
  XCircle,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { useWorkspace } from "../context/WorkspaceContext";
import {
  executeEvalRun,
  fetchEvalCapabilities,
  fetchEvalDatasets,
  fetchEvalRunDetail,
  fetchEvalRuns,
  seedSampleEvalCorpus,
} from "../services/api";

function pct(val) {
  if (val === null || val === undefined) return "—";
  return `${Math.round(val * 100)}%`;
}

export default function EvaluationPage() {
  const { activeWorkspace } = useWorkspace();
  const canEdit = activeWorkspace?.role === "admin" || activeWorkspace?.role === "editor";

  const [capabilities, setCapabilities] = useState(null);
  const [datasets, setDatasets] = useState([]);
  const [runs, setRuns] = useState([]);
  const [selectedRun, setSelectedRun] = useState(null);
  const [selectedDatasetId, setSelectedDatasetId] = useState("");

  // Run configuration
  const [runLabel, setRunLabel] = useState("");
  const [rerankEnabled, setRerankEnabled] = useState(true);
  const [useLlmJudge, setUseLlmJudge] = useState(true);
  const [denseTopK, setDenseTopK] = useState(20);
  const [bm25TopK, setBm25TopK] = useState(20);
  const [finalCount, setFinalCount] = useState(5);

  const [showFailedOnly, setShowFailedOnly] = useState(false);
  const [loading, setLoading] = useState(false);
  const [seeding, setSeeding] = useState(false);
  const [running, setRunning] = useState(false);
  const [notice, setNotice] = useState(null);
  const [error, setError] = useState(null);

  const loadAll = useCallback(async () => {
    if (!activeWorkspace?.id) return;
    setLoading(true);
    setError(null);
    try {
      const [caps, dsRes, runsRes] = await Promise.all([
        fetchEvalCapabilities(activeWorkspace.id),
        fetchEvalDatasets(activeWorkspace.id),
        fetchEvalRuns(activeWorkspace.id),
      ]);
      setCapabilities(caps);
      const dsList = dsRes.items || [];
      setDatasets(dsList);
      setSelectedDatasetId((prev) => prev || dsList[0]?.id || "");
      const runList = runsRes.items || [];
      setRuns(runList);
      if (runList.length > 0) {
        const detail = await fetchEvalRunDetail(activeWorkspace.id, runList[0].id);
        setSelectedRun(detail);
      } else {
        setSelectedRun(null);
      }
    } catch (err) {
      setError(err?.response?.data?.detail || "Failed to load evaluation dashboard.");
    } finally {
      setLoading(false);
    }
  }, [activeWorkspace?.id]);

  useEffect(() => {
    setSelectedRun(null);
    setSelectedDatasetId("");
    setNotice(null);
    loadAll();
  }, [activeWorkspace?.id, loadAll]);

  const handleSeed = async () => {
    if (!activeWorkspace?.id || !canEdit) return;
    setSeeding(true);
    setError(null);
    setNotice(null);
    try {
      const res = await seedSampleEvalCorpus(activeWorkspace.id);
      setNotice(
        `Seeded ${res.seeded_documents.length} new sample doc(s) (${res.reused_documents.length} reused) and dataset "${res.dataset.name}" (${res.dataset.item_count} cases).`
      );
      await loadAll();
      setSelectedDatasetId(res.dataset.id);
    } catch (err) {
      setError(err?.response?.data?.detail || "Failed to seed sample corpus.");
    } finally {
      setSeeding(false);
    }
  };

  const handleRun = async (e) => {
    e.preventDefault();
    if (!activeWorkspace?.id || !selectedDatasetId || !canEdit) return;
    setRunning(true);
    setError(null);
    setNotice(null);
    try {
      const detail = await executeEvalRun(activeWorkspace.id, {
        dataset_id: selectedDatasetId,
        label: runLabel.trim() || null,
        rerank_enabled: rerankEnabled,
        use_llm_judge: useLlmJudge,
        dense_top_k: Number(denseTopK),
        bm25_top_k: Number(bm25TopK),
        final_context_count: Number(finalCount),
        reasoning_mode: "auto",
      });
      setSelectedRun(detail);
      setRunLabel("");
      setNotice(
        `Completed "${detail.config?.label}" — Pass rate ${pct(detail.metrics?.pass_rate)}, avg latency ${detail.avg_latency_ms} ms.`
      );
      const runsRes = await fetchEvalRuns(activeWorkspace.id);
      setRuns(runsRes.items || []);
    } catch (err) {
      setError(err?.response?.data?.detail || "Evaluation run failed.");
    } finally {
      setRunning(false);
    }
  };

  const handleInspectRun = async (runId) => {
    if (!activeWorkspace?.id) return;
    try {
      const detail = await fetchEvalRunDetail(activeWorkspace.id, runId);
      setSelectedRun(detail);
    } catch (err) {
      setError(err?.response?.data?.detail || "Failed to load run details.");
    }
  };

  const metricBarData = useMemo(() => {
    const m = selectedRun?.metrics;
    if (!m) return [];
    return [
      { metric: "Faithfulness", score: m.faithfulness != null ? Number((m.faithfulness * 100).toFixed(1)) : 0 },
      { metric: "Ctx Precision", score: m.context_precision != null ? Number((m.context_precision * 100).toFixed(1)) : 0 },
      { metric: "Ctx Recall", score: m.context_recall != null ? Number((m.context_recall * 100).toFixed(1)) : 0 },
      { metric: "Relevancy", score: m.response_relevancy != null ? Number((m.response_relevancy * 100).toFixed(1)) : 0 },
      { metric: "Factual", score: m.factual_correctness != null ? Number((m.factual_correctness * 100).toFixed(1)) : 0 },
      { metric: "Citation Valid", score: m.citation_validity != null ? Number((m.citation_validity * 100).toFixed(1)) : 0 },
      { metric: "MRR", score: m.mrr != null ? Number((m.mrr * 100).toFixed(1)) : 0 },
      { metric: "NDCG@K", score: m.ndcg_at_k != null ? Number((m.ndcg_at_k * 100).toFixed(1)) : 0 },
    ];
  }, [selectedRun]);

  const compareChartData = useMemo(() => {
    return [...runs]
      .filter((r) => r.status === "COMPLETED")
      .slice(0, 6)
      .reverse()
      .map((r, idx) => ({
        name: r.config?.label || `Run #${idx + 1}`,
        PassRate: Math.round((r.metrics?.pass_rate ?? 0) * 100),
        Faithfulness: Math.round((r.metrics?.faithfulness ?? 0) * 100),
        CtxRecall: Math.round((r.metrics?.context_recall ?? 0) * 100),
        MRR: Math.round((r.metrics?.mrr ?? 0) * 100),
      }));
  }, [runs]);

  const displayedCases = useMemo(() => {
    const all = selectedRun?.case_results || [];
    return showFailedOnly ? all.filter((c) => !c.passed) : all;
  }, [selectedRun, showFailedOnly]);

  if (!activeWorkspace) {
    return (
      <div className="mx-auto max-w-3xl card-surface p-8 text-center">
        <h2 className="text-lg font-semibold text-slate-100">No Workspace Selected</h2>
        <p className="mt-2 text-sm text-slate-400">
          Select a workspace to seed the benchmark corpus and run local RAG evaluations.
        </p>
      </div>
    );
  }

  const m = selectedRun?.metrics || {};

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h2 className="text-xl font-semibold text-slate-100">Local RAG Evaluation</h2>
          <p className="text-sm text-slate-400">
            Measure Faithfulness, Context Precision/Recall, Relevancy, Factual Correctness, MRR, NDCG@K, and Citation Validity — 100% locally.
          </p>
        </div>
        {canEdit && (
          <button
            type="button"
            onClick={handleSeed}
            disabled={seeding || running}
            className="inline-flex items-center gap-2 rounded-lg border border-indigo-500/40 bg-indigo-600/20 px-4 py-2 text-xs font-medium text-indigo-200 hover:bg-indigo-600/30 disabled:opacity-50"
          >
            {seeding ? <Loader2 className="h-4 w-4 animate-spin" /> : <Database className="h-4 w-4" />}
            {seeding ? "Seeding & Indexing…" : "Seed 7-Category Benchmark"}
          </button>
        )}
      </div>

      {/* Honest Capabilities & Limitations Banner */}
      {capabilities && (
        <div className="flex items-start gap-3 rounded-xl border border-emerald-500/30 bg-emerald-500/5 px-4 py-3 text-xs text-slate-300">
          <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
          <div className="space-y-1">
            <div className="font-semibold text-emerald-300">
              Engine: {capabilities.evaluator_engine} • LLM Judge: {capabilities.llm_judge_model} • Embeddings: {capabilities.embedding_model} • Zero Hosted APIs
            </div>
            <ul className="list-disc space-y-0.5 pl-4 text-[11px] text-slate-400">
              {(capabilities.limitations || []).map((lim, i) => (
                <li key={i}>{lim}</li>
              ))}
            </ul>
          </div>
        </div>
      )}

      {notice && (
        <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-4 py-2 text-xs text-emerald-200">
          {notice}
        </div>
      )}
      {error && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-4 py-2 text-xs text-rose-200">
          {error}
        </div>
      )}

      {/* Run Evaluation Form */}
      {canEdit && (
        <form onSubmit={handleRun} className="card-surface space-y-3 p-4">
          <div className="flex flex-wrap items-center gap-3">
            <select
              value={selectedDatasetId}
              onChange={(e) => setSelectedDatasetId(e.target.value)}
              className="min-w-[240px] flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-200"
            >
              {datasets.length === 0 && <option value="">No datasets yet — click Seed 7-Category Benchmark</option>}
              {datasets.map((ds) => (
                <option key={ds.id} value={ds.id}>
                  {ds.name} ({ds.item_count} cases)
                </option>
              ))}
            </select>
            <input
              type="text"
              value={runLabel}
              onChange={(e) => setRunLabel(e.target.value)}
              placeholder="Optional label (e.g. Rerank ON baseline)"
              className="w-60 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-200"
            />
            <button
              type="submit"
              disabled={running || seeding || !selectedDatasetId}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              {running ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
              {running ? "Evaluating Locally…" : "Run Evaluation"}
            </button>
          </div>
          <div className="flex flex-wrap items-center gap-5 border-t border-slate-800 pt-2.5 text-xs text-slate-300">
            <label className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={rerankEnabled}
                onChange={(e) => setRerankEnabled(e.target.checked)}
                className="accent-indigo-500"
              />
              CrossEncoder Rerank
            </label>
            <label className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={useLlmJudge}
                onChange={(e) => setUseLlmJudge(e.target.checked)}
                className="accent-indigo-500"
              />
              Local Qwen3 Judge (Faithfulness / Factual)
            </label>
            <label className="flex items-center gap-1.5">
              Dense K
              <input
                type="number"
                min={1}
                max={100}
                value={denseTopK}
                onChange={(e) => setDenseTopK(e.target.value)}
                className="w-14 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 font-mono"
              />
            </label>
            <label className="flex items-center gap-1.5">
              BM25 K
              <input
                type="number"
                min={1}
                max={100}
                value={bm25TopK}
                onChange={(e) => setBm25TopK(e.target.value)}
                className="w-14 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 font-mono"
              />
            </label>
            <label className="flex items-center gap-1.5">
              Final N
              <input
                type="number"
                min={1}
                max={15}
                value={finalCount}
                onChange={(e) => setFinalCount(e.target.value)}
                className="w-14 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 font-mono"
              />
            </label>
          </div>
        </form>
      )}

      {/* KPI Cards */}
      {selectedRun && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
          {[
            { label: "Pass Rate", val: `${pct(m.pass_rate)} (${m.passed_cases ?? 0}/${m.total_cases ?? 0})` },
            { label: "Faithfulness", val: selectedRun.config?.use_llm_judge === false ? "—" : pct(m.faithfulness) },
            { label: "Context Precision", val: pct(m.context_precision) },
            { label: "Context Recall", val: pct(m.context_recall) },
            { label: "Answer Relevancy", val: pct(m.response_relevancy) },
            { label: "Factual Correctness", val: pct(m.factual_correctness) },
            { label: "MRR", val: m.mrr != null ? m.mrr.toFixed(3) : "—" },
            { label: "NDCG@K", val: m.ndcg_at_k != null ? m.ndcg_at_k.toFixed(3) : "—" },
            { label: "Citation Validity", val: pct(m.citation_validity) },
            { label: "Avg Latency", val: selectedRun.avg_latency_ms != null ? `${selectedRun.avg_latency_ms} ms` : "—" },
          ].map((kpi) => (
            <div key={kpi.label} className="card-surface p-3.5">
              <div className="text-[10px] font-medium uppercase tracking-wider text-slate-400">
                {kpi.label}
              </div>
              <div className="mt-1 font-mono text-lg font-semibold text-slate-100">{kpi.val}</div>
            </div>
          ))}
        </div>
      )}

      {/* Recharts Visualizations */}
      {selectedRun && (
        <div className="grid gap-4 lg:grid-cols-2">
          <div className="card-surface p-4">
            <h3 className="mb-3 flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-300">
              <Sparkles className="h-3.5 w-3.5 text-indigo-400" />
              Selected Run Metrics — {selectedRun.config?.label || "Run"}
            </h3>
            <div className="h-64 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={metricBarData} margin={{ top: 8, right: 12, left: -12, bottom: 20 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="metric" tick={{ fill: "#94a3b8", fontSize: 10 }} angle={-20} textAnchor="end" />
                  <YAxis domain={[0, 100]} tick={{ fill: "#94a3b8", fontSize: 10 }} unit="%" />
                  <Tooltip contentStyle={{ background: "#0f172a", border: "1px solid #334155", fontSize: 12 }} />
                  <Bar dataKey="score" name="Score (%)" fill="#6366f1" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="card-surface p-4">
            <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-slate-300">
              Configuration Comparison Across Runs
            </h3>
            <div className="h-64 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={compareChartData} margin={{ top: 8, right: 12, left: -12, bottom: 20 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="name" tick={{ fill: "#94a3b8", fontSize: 10 }} angle={-12} textAnchor="end" />
                  <YAxis domain={[0, 100]} tick={{ fill: "#94a3b8", fontSize: 10 }} unit="%" />
                  <Tooltip contentStyle={{ background: "#0f172a", border: "1px solid #334155", fontSize: 12 }} />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  <Bar dataKey="PassRate" fill="#10b981" radius={[3, 3, 0, 0]} />
                  <Bar dataKey="Faithfulness" fill="#6366f1" radius={[3, 3, 0, 0]} />
                  <Bar dataKey="CtxRecall" fill="#f59e0b" radius={[3, 3, 0, 0]} />
                  <Bar dataKey="MRR" fill="#38bdf8" radius={[3, 3, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
        </div>
      )}

      {/* Run History Table */}
      <div className="card-surface overflow-hidden">
        <div className="border-b border-slate-800 px-4 py-3 text-xs font-semibold uppercase tracking-wider text-slate-300">
          Evaluation Run History ({runs.length})
        </div>
        {loading && runs.length === 0 ? (
          <div className="p-6 text-center text-xs text-slate-500">Loading runs…</div>
        ) : runs.length === 0 ? (
          <div className="p-6 text-center text-xs text-slate-500">
            No evaluation runs yet. Click &ldquo;Seed 7-Category Benchmark&rdquo; and run your first local evaluation.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-900/70 text-[11px] uppercase text-slate-400">
                <tr>
                  <th className="px-4 py-2">Label / Config</th>
                  <th className="px-3 py-2">Status</th>
                  <th className="px-3 py-2">Pass</th>
                  <th className="px-3 py-2">Faithfulness</th>
                  <th className="px-3 py-2">Ctx Recall</th>
                  <th className="px-3 py-2">MRR</th>
                  <th className="px-3 py-2">Cite Valid</th>
                  <th className="px-3 py-2">Avg Latency</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {runs.map((r) => {
                  const active = selectedRun?.id === r.id;
                  return (
                    <tr
                      key={r.id}
                      onClick={() => handleInspectRun(r.id)}
                      className={`cursor-pointer transition ${
                        active ? "bg-indigo-600/15" : "hover:bg-slate-800/50"
                      }`}
                    >
                      <td className="px-4 py-2 font-medium text-slate-100">
                        <div>{r.config?.label || "Run"}</div>
                        <div className="text-[10px] text-slate-400">{r.dataset_name}</div>
                      </td>
                      <td className="px-3 py-2 font-mono text-[10px] text-emerald-300">{r.status}</td>
                      <td className="px-3 py-2 font-mono">{pct(r.metrics?.pass_rate)}</td>
                      <td className="px-3 py-2 font-mono">{r.config?.use_llm_judge === false ? "—" : pct(r.metrics?.faithfulness)}</td>
                      <td className="px-3 py-2 font-mono">{pct(r.metrics?.context_recall)}</td>
                      <td className="px-3 py-2 font-mono">{r.metrics?.mrr != null ? r.metrics.mrr.toFixed(3) : "—"}</td>
                      <td className="px-3 py-2 font-mono">{pct(r.metrics?.citation_validity)}</td>
                      <td className="px-3 py-2 font-mono">{r.avg_latency_ms != null ? `${r.avg_latency_ms} ms` : "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Per-Case Breakdown */}
      {selectedRun && (
        <div className="card-surface overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-4 py-3">
            <span className="text-xs font-semibold uppercase tracking-wider text-slate-300">
              Case Results ({displayedCases.length}/{(selectedRun.case_results || []).length})
            </span>
            <label className="flex items-center gap-1.5 text-xs text-slate-300">
              <input
                type="checkbox"
                checked={showFailedOnly}
                onChange={(e) => setShowFailedOnly(e.target.checked)}
                className="accent-rose-500"
              />
              Show Failed Only
            </label>
          </div>
          <div className="divide-y divide-slate-800">
            {displayedCases.length === 0 ? (
              <div className="p-6 text-center text-xs text-slate-500">
                {showFailedOnly ? "No failed cases in this run." : "No cases recorded."}
              </div>
            ) : (
              displayedCases.map((c) => (
                <div key={c.case_index} className="space-y-1.5 p-4 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      {c.passed ? (
                        <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
                      ) : (
                        <XCircle className="h-4 w-4 shrink-0 text-rose-400" />
                      )}
                      <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-indigo-300">
                        {c.category}
                      </span>
                      <span className="font-medium text-slate-100">{c.question}</span>
                    </div>
                    <span className="font-mono text-[10px] text-slate-400">
                      {c.timings_ms?.total_ms} ms • {c.citation_count} cite(s)
                    </span>
                  </div>
                  <p className="pl-6 text-[11px] leading-relaxed text-slate-300">{c.answer_preview}</p>
                  <div className="flex flex-wrap gap-3 pl-6 font-mono text-[10px] text-slate-400">
                    <span>faith:{pct(c.metrics?.faithfulness)}</span>
                    <span>recall:{pct(c.metrics?.context_recall)}</span>
                    <span>prec:{pct(c.metrics?.context_precision)}</span>
                    <span>rel:{pct(c.metrics?.response_relevancy)}</span>
                    <span>fact:{pct(c.metrics?.factual_correctness)}</span>
                    <span>mrr:{c.metrics?.mrr ?? "—"}</span>
                    <span>docs:[{(c.retrieved_documents || []).join(", ")}]</span>
                  </div>
                  {c.judge_rationale && (
                    <div className="flex items-center gap-1.5 pl-6 text-[10px] italic text-slate-400">
                      <AlertTriangle className="h-3 w-3 shrink-0 text-amber-400/70" />
                      {c.judge_rationale}
                    </div>
                  )}
                </div>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  );
}
