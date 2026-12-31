import { useState } from "react";
import { Cpu, Database, Layers, Search, SlidersHorizontal, Sparkles } from "lucide-react";
import { useWorkspace } from "../context/WorkspaceContext";
import { runRetrievalDiagnostics } from "../services/api";

const TABS = [
  { key: "selected_context", label: "Selected Context" },
  { key: "reranked_results", label: "Reranked" },
  { key: "rrf_results", label: "RRF Fused" },
  { key: "dense_results", label: "Dense (Qdrant)" },
  { key: "bm25_results", label: "BM25 (PG)" },
];

export default function RetrievalLabPage() {
  const { activeWorkspace } = useWorkspace();
  const [query, setQuery] = useState("");
  const [denseTopK, setDenseTopK] = useState(20);
  const [bm25TopK, setBm25TopK] = useState(20);
  const [rrfK, setRrfK] = useState(60);
  const [finalCount, setFinalCount] = useState(5);
  const [rerankEnabled, setRerankEnabled] = useState(true);
  const [useLlmRewrite, setUseLlmRewrite] = useState(false);
  const [activeTab, setActiveTab] = useState("selected_context");
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  const onSearch = async (e) => {
    e.preventDefault();
    if (!activeWorkspace || !query.trim()) return;
    setLoading(true);
    setError(null);
    try {
      const data = await runRetrievalDiagnostics(activeWorkspace.id, {
        query: query.trim(),
        dense_top_k: Number(denseTopK),
        bm25_top_k: Number(bm25TopK),
        rrf_k: Number(rrfK),
        final_context_count: Number(finalCount),
        rerank_enabled: rerankEnabled,
        use_llm_rewrite: useLlmRewrite,
      });
      setResult(data);
      setActiveTab("selected_context");
    } catch (err) {
      setError(err?.response?.data?.detail || err.message || "Retrieval failed");
    } finally {
      setLoading(false);
    }
  };

  if (!activeWorkspace) {
    return (
      <div className="mx-auto max-w-3xl card-surface p-8 text-center">
        <h2 className="text-lg font-semibold text-slate-100">No Workspace Selected</h2>
        <p className="mt-2 text-sm text-slate-400">
          Select a workspace containing indexed documents to run hybrid retrieval diagnostics.
        </p>
      </div>
    );
  }

  const items = result ? result[activeTab] || [] : [];

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div>
        <h2 className="text-xl font-semibold text-slate-100">Retrieval Diagnostics Lab</h2>
        <p className="text-sm text-slate-400">
          Inspect dense (Qdrant), lexical (PG-backed BM25), RRF fusion, local CrossEncoder reranking, and final context selection independently of LLM generation.
        </p>
      </div>

      <form onSubmit={onSearch} className="card-surface space-y-4 p-5">
        <div className="flex flex-wrap gap-3">
          <div className="relative min-w-[260px] flex-1">
            <Search className="absolute left-3 top-2.5 h-4 w-4 text-slate-500" />
            <input
              type="text"
              required
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Ask a factual question or search exact identifier (e.g. XKCD-9042-BETA)…"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 py-2 pl-9 pr-3 text-sm text-slate-100 outline-none focus:border-indigo-500"
            />
          </div>
          <button
            type="submit"
            disabled={loading}
            className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-5 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
          >
            <Sparkles className="h-4 w-4" />
            {loading ? "Retrieving…" : "Run Hybrid Retrieval"}
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-4 border-t border-slate-800 pt-3 text-xs text-slate-300">
          <span className="inline-flex items-center gap-1.5 text-slate-400">
            <SlidersHorizontal className="h-3.5 w-3.5" /> Controls:
          </span>
          <label className="flex items-center gap-1.5">
            Dense K
            <input
              type="number"
              min={1}
              max={100}
              value={denseTopK}
              onChange={(e) => setDenseTopK(e.target.value)}
              className="w-16 rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono"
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
              className="w-16 rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono"
            />
          </label>
          <label className="flex items-center gap-1.5">
            RRF k
            <input
              type="number"
              min={1}
              max={200}
              value={rrfK}
              onChange={(e) => setRrfK(e.target.value)}
              className="w-16 rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono"
            />
          </label>
          <label className="flex items-center gap-1.5">
            Final N
            <input
              type="number"
              min={1}
              max={20}
              value={finalCount}
              onChange={(e) => setFinalCount(e.target.value)}
              className="w-14 rounded border border-slate-700 bg-slate-950 px-2 py-1 font-mono"
            />
          </label>
          <label className="flex cursor-pointer items-center gap-1.5">
            <input
              type="checkbox"
              checked={rerankEnabled}
              onChange={(e) => setRerankEnabled(e.target.checked)}
              className="rounded border-slate-600 bg-slate-900"
            />
            CrossEncoder Rerank
          </label>
          <label className="flex cursor-pointer items-center gap-1.5">
            <input
              type="checkbox"
              checked={useLlmRewrite}
              onChange={(e) => setUseLlmRewrite(e.target.checked)}
              className="rounded border-slate-600 bg-slate-900"
            />
            Qwen3 Query Rewrite
          </label>
        </div>
      </form>

      {error && (
        <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200">
          {error}
        </div>
      )}

      {result && (
        <>
          <section className="grid grid-cols-1 gap-3 md:grid-cols-4">
            <div className="card-surface p-4 text-xs">
              <div className="flex items-center gap-1.5 text-slate-400">
                <Layers className="h-3.5 w-3.5 text-indigo-400" /> Pipeline Counts
              </div>
              <div className="mt-2 font-mono text-slate-100">
                D:{result.counts.dense} • B:{result.counts.bm25} • RRF:{result.counts.rrf} • Sel:{result.counts.selected}
              </div>
            </div>
            <div className="card-surface p-4 text-xs">
              <div className="flex items-center gap-1.5 text-slate-400">
                <Database className="h-3.5 w-3.5 text-emerald-400" /> BM25 Index State
              </div>
              <div className="mt-2 font-mono text-slate-100">
                gen #{result.bm25_meta.index_generation} • {result.bm25_meta.corpus_size} chunks
              </div>
              <div className="mt-0.5 text-[11px] text-slate-400">
                {result.bm25_meta.rebuilt ? "rebuilt from PG" : result.bm25_meta.reconciled_from_pg ? "cache hit (PG reconciled)" : "cache hit (Memurai)"}
              </div>
            </div>
            <div className="card-surface p-4 text-xs">
              <div className="flex items-center gap-1.5 text-slate-400">
                <Cpu className="h-3.5 w-3.5 text-amber-400" /> Reranker Device
              </div>
              <div className="mt-2 font-mono text-slate-100 uppercase">{result.reranker_device}</div>
              <div className="mt-0.5 truncate text-[11px] text-slate-400" title={result.reranker_reason}>
                {result.reranker_reason}
              </div>
            </div>
            <div className="card-surface p-4 text-xs">
              <div className="text-slate-400">Total Latency</div>
              <div className="mt-2 font-mono text-lg font-semibold text-indigo-300">
                {result.timings_ms.total} ms
              </div>
              <div className="text-[11px] text-slate-400">
                dense {result.timings_ms.dense} • bm25 {result.timings_ms.bm25} • rerank {result.timings_ms.rerank_total}
              </div>
            </div>
          </section>

          <section className="card-surface p-5">
            <div className="mb-4 flex flex-wrap gap-2 border-b border-slate-800 pb-3">
              {TABS.map((t) => (
                <button
                  key={t.key}
                  type="button"
                  onClick={() => setActiveTab(t.key)}
                  className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-colors ${
                    activeTab === t.key
                      ? "bg-indigo-600/25 text-indigo-200 ring-1 ring-indigo-500/40"
                      : "text-slate-400 hover:bg-slate-800 hover:text-slate-100"
                  }`}
                >
                  {t.label} ({(result[t.key] || []).length})
                </button>
              ))}
            </div>

            {items.length === 0 ? (
              <p className="py-8 text-center text-sm text-slate-400">
                No matching evidence chunks for this stage.
              </p>
            ) : (
              <div className="space-y-3">
                {items.map((c, idx) => (
                  <div
                    key={`${c.chunk_id}-${idx}`}
                    className="rounded-lg border border-slate-800 bg-slate-950/60 p-4"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                      <div className="flex flex-wrap items-center gap-2">
                        {c.citation_id && (
                          <span className="rounded bg-indigo-600/30 px-2 py-0.5 font-mono font-semibold text-indigo-200">
                            {c.citation_id}
                          </span>
                        )}
                        <span className="font-medium text-slate-100">{c.document_name}</span>
                        <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[11px] text-slate-300">
                          p.{c.page_number ?? "—"}
                        </span>
                        {c.section_heading && (
                          <span className="text-slate-400">• {c.section_heading}</span>
                        )}
                        {c.visibility === "restricted" && (
                          <span className="rounded bg-amber-500/15 px-2 py-0.5 font-mono text-[11px] text-amber-300">
                            restricted
                          </span>
                        )}
                      </div>
                      <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] text-slate-300">
                        {c.dense_score !== null && <span>dense={c.dense_score}</span>}
                        {c.bm25_score !== null && <span>bm25={c.bm25_score}</span>}
                        {c.rrf_score !== null && <span className="text-indigo-300">rrf={c.rrf_score}</span>}
                        {c.rerank_score !== null && (
                          <span className="text-emerald-300">rerank={c.rerank_score}</span>
                        )}
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 text-slate-400">
                          {c.sources.join("+")}
                        </span>
                      </div>
                    </div>
                    <p className="mt-2 whitespace-pre-wrap text-xs leading-relaxed text-slate-300">
                      {c.extracted_text}
                    </p>
                  </div>
                ))}
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
