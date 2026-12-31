import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Bot,
  Check,
  Copy,
  Cpu,
  FileText,
  GitCompareArrows,
  Loader2,
  MessageSquarePlus,
  Send,
  ShieldAlert,
  SlidersHorizontal,
  Sparkles,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  User,
} from "lucide-react";
import MarkdownMessage from "../components/MarkdownMessage";
import PdfCitationViewer from "../components/PdfCitationViewer";
import { useWorkspace } from "../context/WorkspaceContext";
import {
  createConversation,
  deleteConversation,
  fetchConversationDetail,
  fetchConversations,
  fetchDocuments,
  streamChatMessage,
  submitMessageFeedback,
} from "../services/api";

const STARTER_PROMPTS = [
  "Compare the employee leave policies in the 2024, 2025 and 2026 handbooks.",
  "Identify contradictions between the uploaded documents.",
  "How many paid vacation days do full-time staff receive?",
  "What is the secret launch code for Project Mars Colony?",
];

const INTENT_LABELS = {
  comparison: "Multi-Doc Comparison",
  version_diff: "Version / Policy Diff",
  conflict_detection: "Conflict Detection",
  synthesis: "Cross-Doc Synthesis",
};

function formatGpuBadge(meta) {
  if (!meta) return null;
  if (meta.skipped_llm) return "LLM skipped (0 evidence)";
  const alloc = meta.allocation;
  if (!alloc) return "Allocation unknown";
  if (alloc.cpu_only) return "0% GPU / 100% CPU";
  if (alloc.partial_cpu_offload) return `${alloc.gpu_pct}% GPU / ${alloc.cpu_pct}% CPU`;
  return `${alloc.gpu_pct}% GPU`;
}

export default function ChatPage() {
  const { activeWorkspace } = useWorkspace();
  const [conversations, setConversations] = useState([]);
  const [activeConvId, setActiveConvId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [loadingList, setLoadingList] = useState(false);
  const [streaming, setStreaming] = useState(false);
  const [statusNote, setStatusNote] = useState(null);
  const [error, setError] = useState(null);
  const [copiedId, setCopiedId] = useState(null);
  const [selectedCitation, setSelectedCitation] = useState(null);

  // Compact retrieval/generation settings
  const [showSettings, setShowSettings] = useState(false);
  const [rerankEnabled, setRerankEnabled] = useState(true);
  const [useLlmRewrite, setUseLlmRewrite] = useState(false);
  const [maxSources, setMaxSources] = useState(5);
  const [reasoningMode, setReasoningMode] = useState("auto"); // auto | multi | single
  const [workspaceDocs, setWorkspaceDocs] = useState([]);
  const [selectedDocIds, setSelectedDocIds] = useState([]);

  const endRef = useRef(null);
  const abortRef = useRef(null);

  const loadConversations = useCallback(async () => {
    if (!activeWorkspace?.id) {
      setConversations([]);
      setActiveConvId(null);
      setMessages([]);
      return;
    }
    setLoadingList(true);
    try {
      const data = await fetchConversations(activeWorkspace.id);
      setConversations(data.items || []);
    } catch (err) {
      setError(err?.response?.data?.detail || "Failed to load conversations.");
    } finally {
      setLoadingList(false);
    }
  }, [activeWorkspace?.id]);

  useEffect(() => {
    setSelectedCitation(null);
    setActiveConvId(null);
    setMessages([]);
    setSelectedDocIds([]);
    setError(null);
    loadConversations();
    if (activeWorkspace?.id) {
      fetchDocuments(activeWorkspace.id, { status: "INDEXED", page: 1, page_size: 100 })
        .then((res) => setWorkspaceDocs(res.items || []))
        .catch(() => setWorkspaceDocs([]));
    } else {
      setWorkspaceDocs([]);
    }
  }, [activeWorkspace?.id, loadConversations]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, statusNote]);

  const openConversation = async (convId) => {
    if (!activeWorkspace?.id || streaming) return;
    setError(null);
    setSelectedCitation(null);
    setActiveConvId(convId);
    try {
      const detail = await fetchConversationDetail(activeWorkspace.id, convId);
      setMessages(detail.messages || []);
    } catch (err) {
      setError(err?.response?.data?.detail || "Failed to load conversation history.");
    }
  };

  const handleNewConversation = async () => {
    if (!activeWorkspace?.id || streaming) return;
    setError(null);
    setSelectedCitation(null);
    setActiveConvId(null);
    setMessages([]);
  };

  const handleDeleteConversation = async (e, convId) => {
    e.stopPropagation();
    if (!activeWorkspace?.id || streaming) return;
    try {
      await deleteConversation(activeWorkspace.id, convId);
      setConversations((prev) => prev.filter((c) => c.id !== convId));
      if (activeConvId === convId) {
        setActiveConvId(null);
        setMessages([]);
        setSelectedCitation(null);
      }
    } catch (err) {
      setError(err?.response?.data?.detail || "Failed to delete conversation.");
    }
  };

  const sendQuestion = async (rawText) => {
    const question = (rawText ?? input).trim();
    if (!activeWorkspace?.id || !question || streaming) return;

    setError(null);
    setInput("");
    setStreaming(true);
    setStatusNote("Preparing conversation…");

    const tempUserId = `tmp-u-${Date.now()}`;
    const tempAsstId = `tmp-a-${Date.now()}`;

    setMessages((prev) => [
      ...prev,
      { id: tempUserId, role: "user", content: question, created_at: new Date().toISOString() },
      {
        id: tempAsstId,
        role: "assistant",
        content: "",
        citations: [],
        model_meta: {},
        abstained: false,
        streaming: true,
        retrieved_preview: [],
      },
    ]);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      let convId = activeConvId;
      if (!convId) {
        const created = await createConversation(activeWorkspace.id);
        convId = created.id;
        setActiveConvId(convId);
        setConversations((prev) => [created, ...prev]);
      }

      await streamChatMessage(
        activeWorkspace.id,
        convId,
        {
          question,
          rerank_enabled: rerankEnabled,
          use_llm_rewrite: useLlmRewrite,
          final_context_count: Number(maxSources),
          reasoning_mode: reasoningMode,
          document_ids: selectedDocIds.length > 0 ? selectedDocIds : null,
        },
        (eventName, data) => {
          if (eventName === "status") {
            setStatusNote(data.message || "Working…");
            if (data.title) {
              setConversations((prev) =>
                prev.map((c) => (c.id === convId ? { ...c, title: data.title } : c))
              );
            }
            if (data.user_message_id) {
              setMessages((prev) =>
                prev.map((m) => (m.id === tempUserId ? { ...m, id: data.user_message_id } : m))
              );
            }
          } else if (eventName === "reasoning") {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAsstId
                  ? { ...m, model_meta: { ...(m.model_meta || {}), multi_doc: data } }
                  : m
              )
            );
          } else if (eventName === "retrieval") {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAsstId
                  ? { ...m, retrieved_preview: data.selected_context || [] }
                  : m
              )
            );
          } else if (eventName === "token") {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAsstId ? { ...m, content: (m.content || "") + (data.text || "") } : m
              )
            );
          } else if (eventName === "citations") {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAsstId
                  ? {
                      ...m,
                      content: data.cleaned_answer ?? m.content,
                      citations: data.citations || [],
                      abstained: Boolean(data.abstained),
                      invalid_citation_ids: data.invalid_citation_ids || [],
                    }
                  : m
              )
            );
          } else if (eventName === "meta") {
            setMessages((prev) =>
              prev.map((m) => (m.id === tempAsstId ? { ...m, model_meta: data } : m))
            );
          } else if (eventName === "done") {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAsstId
                  ? {
                      ...m,
                      id: data.message_id || m.id,
                      streaming: false,
                      abstained: Boolean(data.abstained ?? m.abstained),
                    }
                  : m
              )
            );
            setStatusNote(null);
            loadConversations();
          } else if (eventName === "error") {
            setError(data.detail || "Generation error.");
            setStatusNote(null);
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAsstId
                  ? { ...m, streaming: false, content: m.content || "Error generating answer." }
                  : m
              )
            );
          }
        },
        controller.signal
      );
    } catch (err) {
      if (err?.name !== "AbortError") {
        setError(err?.message || "Failed to stream answer.");
        setMessages((prev) =>
          prev.map((m) => (m.id === tempAsstId ? { ...m, streaming: false } : m))
        );
      }
    } finally {
      abortRef.current = null;
      setStreaming(false);
      setStatusNote(null);
    }
  };

  const handleCopy = async (msg) => {
    try {
      await navigator.clipboard.writeText(msg.content || "");
      setCopiedId(msg.id);
      setTimeout(() => setCopiedId((prev) => (prev === msg.id ? null : prev)), 1800);
    } catch {
      setError("Clipboard copy failed.");
    }
  };

  const handleFeedback = async (msg, rating) => {
    if (!activeWorkspace?.id || msg.streaming || String(msg.id).startsWith("tmp-")) return;
    try {
      await submitMessageFeedback(activeWorkspace.id, msg.id, rating);
      setMessages((prev) =>
        prev.map((m) => (m.id === msg.id ? { ...m, feedback: { rating, comment: null } } : m))
      );
    } catch (err) {
      setError(err?.response?.data?.detail || "Failed to save feedback.");
    }
  };

  if (!activeWorkspace) {
    return (
      <div className="mx-auto max-w-3xl card-surface p-8 text-center">
        <h2 className="text-lg font-semibold text-slate-100">No Workspace Selected</h2>
        <p className="mt-2 text-sm text-slate-400">
          Create or select a workspace with indexed documents to start grounded chat.
        </p>
      </div>
    );
  }

  return (
    <div className="-m-6 flex h-[calc(100vh-3.5rem)] overflow-hidden">
      {/* Left Conversations Sidebar */}
      <aside className="flex w-64 shrink-0 flex-col border-r border-slate-800 bg-slate-900/60">
        <div className="border-b border-slate-800 p-3">
          <button
            type="button"
            onClick={handleNewConversation}
            disabled={streaming}
            className="flex w-full items-center justify-center gap-2 rounded-lg bg-indigo-600 px-3 py-2 text-xs font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
          >
            <MessageSquarePlus className="h-4 w-4" /> New Conversation
          </button>
        </div>
        <div className="flex-1 overflow-y-auto p-2 space-y-1">
          {loadingList && conversations.length === 0 && (
            <div className="px-2 py-4 text-center text-xs text-slate-500">Loading history…</div>
          )}
          {!loadingList && conversations.length === 0 && (
            <div className="px-3 py-6 text-center text-xs text-slate-500">
              No conversations yet in this workspace.
            </div>
          )}
          {conversations.map((conv) => {
            const active = conv.id === activeConvId;
            return (
              <div
                key={conv.id}
                onClick={() => openConversation(conv.id)}
                className={`group flex cursor-pointer items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-xs transition ${
                  active
                    ? "bg-indigo-600/20 text-indigo-200 ring-1 ring-indigo-500/30"
                    : "text-slate-300 hover:bg-slate-800/70"
                }`}
              >
                <div className="min-w-0 flex-1">
                  <div className="truncate font-medium">{conv.title}</div>
                  {typeof conv.message_count === "number" && (
                    <div className="text-[10px] text-slate-500">
                      {conv.message_count} {conv.message_count === 1 ? "msg" : "msgs"}
                    </div>
                  )}
                </div>
                <button
                  type="button"
                  onClick={(e) => handleDeleteConversation(e, conv.id)}
                  title="Delete conversation"
                  className="rounded p-1 text-slate-500 opacity-0 transition hover:bg-slate-700 hover:text-rose-300 group-hover:opacity-100"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            );
          })}
        </div>
      </aside>

      {/* Center Chat Column */}
      <section className="flex min-w-0 flex-1 flex-col bg-slate-950">
        {/* Top bar */}
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-2.5">
          <div className="flex items-center gap-2 text-xs text-slate-300">
            <Sparkles className="h-4 w-4 text-indigo-400" />
            <span className="font-semibold text-slate-100">Grounded Knowledge Chat</span>
            <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-slate-400">
              qwen3-4b-q3 • local
            </span>
          </div>
          <button
            type="button"
            onClick={() => setShowSettings((s) => !s)}
            className="inline-flex items-center gap-1.5 rounded-md border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] text-slate-300 hover:bg-slate-800"
          >
            <SlidersHorizontal className="h-3.5 w-3.5" /> Retrieval Settings
          </button>
        </div>

        {showSettings && (
          <div className="space-y-2.5 border-b border-slate-800 bg-slate-900/60 px-5 py-3 text-xs text-slate-300">
            <div className="flex flex-wrap items-center gap-5">
              <label className="flex items-center gap-2">
                Mode
                <select
                  value={reasoningMode}
                  onChange={(e) => setReasoningMode(e.target.value)}
                  className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-xs text-slate-200"
                >
                  <option value="auto">Auto (detect comparison)</option>
                  <option value="multi">Multi-Doc Reasoning</option>
                  <option value="single">Standard Single-Pass</option>
                </select>
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={rerankEnabled}
                  onChange={(e) => setRerankEnabled(e.target.checked)}
                  className="accent-indigo-500"
                />
                CrossEncoder Rerank (CUDA-first)
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={useLlmRewrite}
                  onChange={(e) => setUseLlmRewrite(e.target.checked)}
                  className="accent-indigo-500"
                />
                Qwen3 Query Rewrite
              </label>
              <label className="flex items-center gap-2">
                Max Sources
                <input
                  type="number"
                  min={1}
                  max={12}
                  value={maxSources}
                  onChange={(e) => setMaxSources(e.target.value)}
                  className="w-14 rounded border border-slate-700 bg-slate-950 px-2 py-0.5 font-mono"
                />
              </label>
            </div>
            {workspaceDocs.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="mr-1 text-[11px] text-slate-400">
                  Document Scope ({selectedDocIds.length ? `${selectedDocIds.length} selected` : "all indexed"}):
                </span>
                {workspaceDocs.map((d) => {
                  const checked = selectedDocIds.includes(d.id);
                  return (
                    <button
                      key={d.id}
                      type="button"
                      onClick={() =>
                        setSelectedDocIds((prev) =>
                          prev.includes(d.id) ? prev.filter((x) => x !== d.id) : [...prev, d.id]
                        )
                      }
                      className={`rounded-full px-2.5 py-0.5 text-[11px] transition ${
                        checked
                          ? "bg-indigo-600/30 text-indigo-200 ring-1 ring-indigo-500/60"
                          : "bg-slate-800/80 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      {d.filename}
                    </button>
                  );
                })}
                {selectedDocIds.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setSelectedDocIds([])}
                    className="ml-1 text-[11px] text-slate-400 underline hover:text-slate-200"
                  >
                    Clear
                  </button>
                )}
              </div>
            )}
          </div>
        )}

        {/* Messages Area */}
        <div className="flex-1 overflow-y-auto px-5 py-6">
          {messages.length === 0 ? (
            <div className="mx-auto mt-10 max-w-2xl space-y-6 text-center">
              <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-indigo-600/20 text-indigo-400 ring-1 ring-indigo-500/30">
                <Bot className="h-6 w-6" />
              </div>
              <div>
                <h2 className="text-xl font-semibold text-slate-100">
                  Ask {activeWorkspace.name}
                </h2>
                <p className="mt-1.5 text-sm text-slate-400">
                  Every answer runs hybrid retrieval (Qdrant + BM25 + RRF + CrossEncoder), streams from local Qwen3 4B Q3_K_M, and validates every citation on the backend.
                </p>
              </div>
              <div className="grid gap-2 sm:grid-cols-2">
                {STARTER_PROMPTS.map((prompt) => (
                  <button
                    key={prompt}
                    type="button"
                    onClick={() => sendQuestion(prompt)}
                    className="rounded-xl border border-slate-800 bg-slate-900/70 p-3 text-left text-xs text-slate-300 transition hover:border-indigo-500/50 hover:bg-slate-900"
                  >
                    {prompt}
                  </button>
                ))}
              </div>
            </div>
          ) : (
            <div className="mx-auto max-w-3xl space-y-6">
              {messages.map((msg) => {
                const isUser = msg.role === "user";
                if (isUser) {
                  return (
                    <div key={msg.id} className="flex items-start justify-end gap-3">
                      <div className="max-w-[85%] rounded-2xl rounded-tr-sm bg-indigo-600 px-4 py-2.5 text-sm text-white shadow">
                        {msg.content}
                      </div>
                      <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-slate-800 text-slate-300">
                        <User className="h-4 w-4" />
                      </div>
                    </div>
                  );
                }

                const meta = msg.model_meta || {};
                const multiDoc = meta.multi_doc || null;
                const gpuLabel = formatGpuBadge(meta);
                const invalidIds = msg.invalid_citation_ids || meta.invalid_citation_ids || [];

                return (
                  <div key={msg.id} className="flex items-start gap-3">
                    <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-indigo-600/20 text-indigo-300 ring-1 ring-indigo-500/30">
                      <Bot className="h-4 w-4" />
                    </div>
                    <div className="min-w-0 flex-1 space-y-3">
                      {multiDoc && multiDoc.enabled && (() => {
                        const cov = multiDoc.coverage || {};
                        const numericDiffs =
                          multiDoc.potential_numeric_differences || multiDoc.potential_conflicts || [];
                        const reqCount = cov.requested_documents?.length ?? multiDoc.covered_document_names?.length ?? 0;
                        const availCount = cov.available_count ?? multiDoc.accessible_document_count ?? 0;
                        const idxCount = cov.indexed_count ?? multiDoc.accessible_document_count ?? 0;
                        const retList = cov.retrieved_documents || multiDoc.covered_document_names || [];
                        const supList = cov.supported_documents || null;
                        return (
                          <div
                            data-multidoc-card="true"
                            className="space-y-2 rounded-xl border border-indigo-500/30 bg-indigo-950/25 px-3.5 py-2.5 text-[11px] text-slate-300"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <span className="inline-flex items-center gap-1.5 font-semibold text-indigo-200">
                                <GitCompareArrows className="h-3.5 w-3.5 text-indigo-400" />
                                {INTENT_LABELS[multiDoc.intent] || "Multi-Doc Reasoning"}
                              </span>
                              <span
                                className={`rounded-full px-2 py-0.5 font-mono text-[10px] ${
                                  multiDoc.coverage_complete
                                    ? "bg-emerald-500/15 text-emerald-300 ring-1 ring-emerald-500/35"
                                    : "bg-amber-500/15 text-amber-300 ring-1 ring-amber-500/35"
                                }`}
                              >
                                {multiDoc.coverage_complete ? "Complete Coverage" : "Partial Coverage"}
                              </span>
                            </div>

                            {/* 5-stage coverage strip: Requested -> Available -> Indexed -> Retrieved -> Supported */}
                            <div
                              data-coverage-strip="true"
                              className="flex flex-wrap items-center gap-1.5 font-mono text-[10px] text-slate-300"
                            >
                              <span className="rounded bg-slate-900/90 px-1.5 py-0.5 ring-1 ring-slate-700">
                                Req:{reqCount}
                              </span>
                              <span className="rounded bg-slate-900/90 px-1.5 py-0.5 ring-1 ring-slate-700">
                                Avail:{availCount}
                              </span>
                              <span className="rounded bg-slate-900/90 px-1.5 py-0.5 ring-1 ring-slate-700">
                                Idx:{idxCount}
                              </span>
                              <span className="rounded bg-indigo-500/15 px-1.5 py-0.5 text-indigo-200 ring-1 ring-indigo-500/35">
                                Ret:{retList.length}
                              </span>
                              {supList !== null && (
                                <span
                                  className={`rounded px-1.5 py-0.5 ring-1 ${
                                    supList.length >= retList.length && retList.length > 0
                                      ? "bg-emerald-500/15 text-emerald-300 ring-emerald-500/35"
                                      : "bg-amber-500/15 text-amber-200 ring-amber-500/35"
                                  }`}
                                >
                                  Sup:{supList.length}
                                </span>
                              )}
                            </div>

                            {retList.length > 0 && (
                              <div className="flex flex-wrap gap-1.5">
                                {retList.map((dname) => {
                                  const isSup = supList === null || supList.includes(dname);
                                  return (
                                    <span
                                      key={dname}
                                      title={isSup ? "Retrieved and cited in answer" : "Retrieved, not cited in answer"}
                                      className={`rounded px-2 py-0.5 font-mono text-[10px] ring-1 ${
                                        isSup
                                          ? "bg-slate-900/90 text-emerald-200 ring-emerald-500/30"
                                          : "bg-slate-900/70 text-slate-400 ring-slate-700"
                                      }`}
                                    >
                                      {dname}
                                    </span>
                                  );
                                })}
                              </div>
                            )}

                            {(cov.missing_years?.length > 0 ||
                              cov.unindexed_documents?.length > 0 ||
                              cov.not_retrieved_documents?.length > 0 ||
                              cov.inaccessible_requested_count > 0) && (
                              <div className="space-y-0.5 text-[10px] text-amber-300">
                                {cov.missing_years?.length > 0 && (
                                  <div>Missing requested year(s): {cov.missing_years.join(", ")}</div>
                                )}
                                {cov.unindexed_documents?.length > 0 && (
                                  <div>Unindexed (not searchable): {cov.unindexed_documents.join(", ")}</div>
                                )}
                                {cov.not_retrieved_documents?.length > 0 && (
                                  <div>Not retrieved: {cov.not_retrieved_documents.join(", ")}</div>
                                )}
                                {cov.inaccessible_requested_count > 0 && (
                                  <div>Requested document(s) unavailable or inaccessible.</div>
                                )}
                              </div>
                            )}

                            {numericDiffs.length > 0 && (
                              <div
                                data-numeric-diffs="true"
                                className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-2 text-[10px] text-amber-100"
                              >
                                <div className="mb-1.5 flex items-center gap-1 font-semibold text-amber-300">
                                  <AlertTriangle className="h-3 w-3" />
                                  {numericDiffs.length} Potential Numeric Difference
                                  {numericDiffs.length > 1 ? "s" : ""}
                                </div>
                                <ul className="space-y-1.5">
                                  {numericDiffs.map((diff, ci) => {
                                    const isVersionChange = diff.classification === "version_change";
                                    return (
                                      <li key={ci} className="rounded bg-slate-950/50 p-2 ring-1 ring-slate-800">
                                        <div className="mb-1 flex flex-wrap items-center gap-1.5">
                                          <span className="font-mono font-semibold text-amber-200">
                                            {diff.topic_term}
                                          </span>
                                          <span
                                            className={`rounded-full px-1.5 py-0.5 text-[9px] font-medium ${
                                              isVersionChange
                                                ? "bg-sky-500/15 text-sky-300 ring-1 ring-sky-500/35"
                                                : "bg-rose-500/15 text-rose-300 ring-1 ring-rose-500/35"
                                            }`}
                                          >
                                            {isVersionChange ? "Version Change" : "Potential Contradiction"}
                                          </span>
                                        </div>
                                        <div className="space-y-0.5 text-[10px] text-slate-300">
                                          {diff.values_by_doc.map((v, vi) => (
                                            <div key={vi}>
                                              <span className="font-mono text-indigo-300">[{v.citation_id}]</span>{" "}
                                              <span className="font-medium text-slate-100">{v.document_name}</span>
                                              {v.page_number ? ` p.${v.page_number}` : ""}
                                              {v.effective_period ? ` (${v.effective_period})` : ""}:{" "}
                                              <span className="font-semibold text-amber-200">{v.value}</span>
                                              {v.evidence_excerpt && (
                                                <div className="ml-4 text-[9px] text-slate-400">
                                                  “{v.evidence_excerpt}”
                                                </div>
                                              )}
                                            </div>
                                          ))}
                                        </div>
                                      </li>
                                    );
                                  })}
                                </ul>
                              </div>
                            )}
                          </div>
                        );
                      })()}

                      <div className="rounded-2xl rounded-tl-sm border border-slate-800 bg-slate-900/80 px-4 py-3 text-sm leading-relaxed text-slate-100">
                        {/* Badges */}
                        {(msg.abstained || invalidIds.length > 0) && (
                          <div className="mb-2 flex flex-wrap gap-2">
                            {msg.abstained && (
                              <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-500/10 px-2.5 py-0.5 text-[11px] font-medium text-amber-300">
                                <AlertTriangle className="h-3 w-3" /> Insufficient Evidence
                              </span>
                            )}
                            {invalidIds.length > 0 && (
                              <span
                                title={`Backend stripped unsupported tags: ${invalidIds.join(", ")}`}
                                className="inline-flex items-center gap-1 rounded-full border border-rose-500/40 bg-rose-500/10 px-2.5 py-0.5 text-[11px] font-medium text-rose-300"
                              >
                                <ShieldAlert className="h-3 w-3" />
                                Stripped {invalidIds.length} invalid tag{invalidIds.length > 1 ? "s" : ""}
                              </span>
                            )}
                          </div>
                        )}

                        {msg.content ? (
                          <MarkdownMessage
                            content={msg.content}
                            citations={msg.citations}
                            onOpenCitation={setSelectedCitation}
                          />
                        ) : (
                          <div className="flex items-center gap-2 text-xs text-slate-400">
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                            {statusNote || "Thinking…"}
                          </div>
                        )}

                        {/* Actions & Telemetry Footer */}
                        {!msg.streaming && msg.content && (
                          <div className="mt-3 flex flex-wrap items-center justify-between gap-2 border-t border-slate-800 pt-2.5 text-[11px] text-slate-400">
                            <div className="flex items-center gap-1">
                              <button
                                type="button"
                                onClick={() => handleCopy(msg)}
                                className="inline-flex items-center gap-1 rounded px-2 py-1 hover:bg-slate-800 hover:text-slate-200"
                                title="Copy answer"
                              >
                                {copiedId === msg.id ? (
                                  <>
                                    <Check className="h-3 w-3 text-emerald-400" /> Copied
                                  </>
                                ) : (
                                  <>
                                    <Copy className="h-3 w-3" /> Copy
                                  </>
                                )}
                              </button>
                              <button
                                type="button"
                                onClick={() => handleFeedback(msg, 1)}
                                aria-label="Thumbs up"
                                className={`rounded p-1 hover:bg-slate-800 ${
                                  msg.feedback?.rating === 1 ? "text-emerald-400" : "text-slate-400"
                                }`}
                              >
                                <ThumbsUp className="h-3.5 w-3.5" />
                              </button>
                              <button
                                type="button"
                                onClick={() => handleFeedback(msg, -1)}
                                aria-label="Thumbs down"
                                className={`rounded p-1 hover:bg-slate-800 ${
                                  msg.feedback?.rating === -1 ? "text-rose-400" : "text-slate-400"
                                }`}
                              >
                                <ThumbsDown className="h-3.5 w-3.5" />
                              </button>
                            </div>

                            <div className="flex flex-wrap items-center gap-2 font-mono text-[10px] text-slate-400">
                              {meta.model && <span>{meta.model}</span>}
                              {meta.eval_tok_per_s != null && <span>• {meta.eval_tok_per_s} tok/s</span>}
                              {gpuLabel && (
                                <span className="inline-flex items-center gap-1 text-emerald-300/90">
                                  <Cpu className="h-3 w-3" /> {gpuLabel}
                                </span>
                              )}
                              {meta.reranker_device && <span>• rerank:{meta.reranker_device}</span>}
                              {meta.total_ms != null && <span>• {meta.total_ms} ms</span>}
                            </div>
                          </div>
                        )}
                      </div>

                      {/* Source Evidence Cards */}
                      {msg.citations && msg.citations.length > 0 && (
                        <div className="grid gap-2 sm:grid-cols-2">
                          {msg.citations.map((cite) => {
                            const isActive =
                              selectedCitation?.chunk_id === cite.chunk_id &&
                              selectedCitation?.citation_id === cite.citation_id;
                            return (
                              <button
                                key={`${msg.id}-${cite.citation_id}`}
                                type="button"
                                onClick={() => setSelectedCitation(cite)}
                                className={`rounded-xl border p-2.5 text-left transition ${
                                  isActive
                                    ? "border-indigo-500 bg-indigo-500/10"
                                    : "border-slate-800 bg-slate-900/50 hover:border-slate-600"
                                }`}
                              >
                                <div className="flex items-center justify-between gap-2">
                                  <div className="flex min-w-0 items-center gap-1.5">
                                    <span className="rounded bg-indigo-500/20 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-indigo-300">
                                      {cite.citation_id}
                                    </span>
                                    <span className="truncate text-xs font-medium text-slate-200">
                                      {cite.document_name}
                                    </span>
                                  </div>
                                  {cite.page_number && (
                                    <span className="shrink-0 rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-300">
                                      p.{cite.page_number}
                                    </span>
                                  )}
                                </div>
                                {cite.quoted_excerpt && (
                                  <p className="mt-1.5 line-clamp-2 text-[11px] leading-snug text-slate-400">
                                    {cite.quoted_excerpt}
                                  </p>
                                )}
                                <div className="mt-1.5 flex items-center gap-1 text-[10px] text-indigo-300">
                                  <FileText className="h-3 w-3" /> Open cited source
                                </div>
                              </button>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
              <div ref={endRef} />
            </div>
          )}
        </div>

        {/* Status / Error banner */}
        {error && (
          <div className="mx-5 mb-2 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
            {error}
          </div>
        )}
        {streaming && statusNote && (
          <div className="mx-5 mb-2 flex items-center gap-2 text-[11px] text-indigo-300">
            <Loader2 className="h-3 w-3 animate-spin" />
            <span>{statusNote}</span>
          </div>
        )}

        {/* Composer */}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            sendQuestion();
          }}
          className="border-t border-slate-800 bg-slate-900/50 px-5 py-3"
        >
          <div className="mx-auto flex max-w-3xl items-end gap-2">
            <textarea
              rows={2}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  sendQuestion();
                }
              }}
              placeholder="Ask a question grounded in your workspace documents… (Enter to send, Shift+Enter for newline)"
              className="flex-1 resize-none rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2.5 text-sm text-slate-100 outline-none focus:border-indigo-500"
            />
            <button
              type="submit"
              disabled={streaming || !input.trim()}
              aria-label="Send message"
              className="inline-flex h-11 items-center gap-2 rounded-xl bg-indigo-600 px-4 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              <Send className="h-4 w-4" /> Send
            </button>
          </div>
        </form>
      </section>

      {/* Right Citation Viewer Panel */}
      {selectedCitation && (
        <div className="w-[440px] shrink-0 xl:w-[520px]">
          <PdfCitationViewer
            workspaceId={activeWorkspace.id}
            citation={selectedCitation}
            onClose={() => setSelectedCitation(null)}
          />
        </div>
      )}
    </div>
  );
}
