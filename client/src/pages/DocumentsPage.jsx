import { useCallback, useEffect, useRef, useState } from "react";
import { Eye, Lock, RefreshCw, Search, Trash2, Unlock, UploadCloud, X } from "lucide-react";
import { useWorkspace } from "../context/WorkspaceContext";
import {
  deleteDocument,
  fetchDocuments,
  getDocumentFileUrl,
  reindexDocument,
  retryDocument,
  updateDocumentVisibility,
  uploadDocuments,
} from "../services/api";

const IN_FLIGHT_STATES = new Set(["QUEUED", "PARSING", "CHUNKING", "EMBEDDING", "INDEXING"]);

function statusBadgeClass(status) {
  if (status === "INDEXED") return "bg-emerald-500/15 text-emerald-300 ring-1 ring-emerald-500/30";
  if (status === "FAILED") return "bg-rose-500/15 text-rose-300 ring-1 ring-rose-500/30";
  if (IN_FLIGHT_STATES.has(status)) return "bg-amber-500/15 text-amber-300 ring-1 ring-amber-500/30";
  return "bg-slate-800 text-indigo-300";
}

function formatBytes(bytes) {
  if (!bytes) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export default function DocumentsPage() {
  const { activeWorkspace, reloadWorkspaces } = useWorkspace();
  const [docs, setDocs] = useState([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [visibilityFilter, setVisibilityFilter] = useState("");
  const [uploadVisibility, setUploadVisibility] = useState("workspace");
  const [dragging, setDragging] = useState(false);
  const [uploadPct, setUploadPct] = useState(null);
  const [uploadResults, setUploadResults] = useState(null);
  const [previewDoc, setPreviewDoc] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(false);
  const inputRef = useRef(null);

  const canWrite = activeWorkspace?.role === "admin" || activeWorkspace?.role === "editor";

  const loadDocs = useCallback(async () => {
    if (!activeWorkspace) {
      setDocs([]);
      setTotal(0);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const data = await fetchDocuments(activeWorkspace.id, {
        search: search || undefined,
        status: statusFilter || undefined,
        visibility: visibilityFilter || undefined,
        page,
        page_size: pageSize,
      });
      setDocs(data.items);
      setTotal(data.total);
    } catch (e) {
      setError(e?.response?.data?.detail || "Failed to load documents");
    } finally {
      setLoading(false);
    }
  }, [activeWorkspace, search, statusFilter, visibilityFilter, page, pageSize]);

  useEffect(() => {
    setPage(1);
  }, [activeWorkspace?.id, search, statusFilter, visibilityFilter, pageSize]);

  useEffect(() => {
    loadDocs();
  }, [loadDocs]);

  // Auto-poll every 2.5s while any document is actively ingesting
  useEffect(() => {
    const hasInFlight = docs.some((d) => IN_FLIGHT_STATES.has(d.status));
    if (!hasInFlight || !activeWorkspace) return undefined;
    const timer = setInterval(() => {
      loadDocs();
      reloadWorkspaces();
    }, 2500);
    return () => clearInterval(timer);
  }, [docs, activeWorkspace, loadDocs, reloadWorkspaces]);

  const onReindexOrRetry = async (doc) => {
    if (!activeWorkspace) return;
    setError(null);
    try {
      if (doc.status === "FAILED") {
        await retryDocument(activeWorkspace.id, doc.id);
      } else {
        await reindexDocument(activeWorkspace.id, doc.id);
      }
      await loadDocs();
    } catch (e) {
      setError(e?.response?.data?.detail || "Failed to queue ingestion");
    }
  };

  const handleFiles = async (fileList) => {
    if (!activeWorkspace || !fileList?.length) return;
    setError(null);
    setUploadResults(null);
    setUploadPct(0);
    try {
      const res = await uploadDocuments(
        activeWorkspace.id,
        Array.from(fileList),
        uploadVisibility,
        (ev) => {
          if (ev.total) setUploadPct(Math.round((ev.loaded / ev.total) * 100));
        }
      );
      setUploadResults(res);
      await loadDocs();
      await reloadWorkspaces();
    } catch (e) {
      setError(e?.response?.data?.detail || "Upload failed");
    } finally {
      setUploadPct(null);
    }
  };

  const onToggleVisibility = async (doc) => {
    if (!activeWorkspace) return;
    const next = doc.visibility === "workspace" ? "restricted" : "workspace";
    try {
      await updateDocumentVisibility(activeWorkspace.id, doc.id, next);
      await loadDocs();
    } catch (e) {
      setError(e?.response?.data?.detail || "Failed to update visibility");
    }
  };

  const onDelete = async (doc) => {
    if (!activeWorkspace || !window.confirm(`Delete "${doc.filename}" and remove stored files?`)) return;
    try {
      await deleteDocument(activeWorkspace.id, doc.id);
      await loadDocs();
      await reloadWorkspaces();
    } catch (e) {
      setError(e?.response?.data?.detail || "Failed to delete document");
    }
  };

  if (!activeWorkspace) {
    return (
      <div className="mx-auto max-w-3xl card-surface p-8 text-center">
        <h2 className="text-lg font-semibold text-slate-100">No Workspace Selected</h2>
        <p className="mt-2 text-sm text-slate-400">
          Create or select a workspace in the Workspaces page to upload and manage documents.
        </p>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold text-slate-100">Document Library</h2>
          <p className="text-sm text-slate-400">
            Workspace: <span className="text-slate-200">{activeWorkspace.name}</span> • {total} document(s) • Stored on <span className="font-mono text-emerald-400">D:\rag\storage\documents</span>
          </p>
        </div>
      </div>

      {error && <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200">{error}</div>}

      {canWrite && (
        <section
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            handleFiles(e.dataTransfer.files);
          }}
          className={`card-surface border-2 border-dashed p-6 text-center transition-colors ${
            dragging ? "border-indigo-400 bg-indigo-500/10" : "border-slate-700"
          }`}
        >
          <UploadCloud className="mx-auto h-8 w-8 text-indigo-400" />
          <p className="mt-2 text-sm font-medium text-slate-200">
            Drag & drop PDF, DOCX, PPTX, TXT, or Markdown files here
          </p>
          <p className="mt-1 text-xs text-slate-400">
            Magic-byte validated • SHA-256 duplicate detection • Max 50 MB per file
          </p>
          <div className="mt-4 flex flex-wrap items-center justify-center gap-3">
            <select
              value={uploadVisibility}
              onChange={(e) => setUploadVisibility(e.target.value)}
              className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-slate-200"
            >
              <option value="workspace">Visibility: Workspace</option>
              <option value="restricted">Visibility: Restricted (Owner + Admin)</option>
            </select>
            <button
              type="button"
              onClick={() => inputRef.current?.click()}
              className="rounded-lg bg-indigo-600 px-4 py-1.5 text-xs font-medium text-white hover:bg-indigo-500"
            >
              Choose Files
            </button>
            <input
              ref={inputRef}
              type="file"
              multiple
              accept=".pdf,.docx,.pptx,.txt,.md"
              className="hidden"
              onChange={(e) => {
                handleFiles(e.target.files);
                e.target.value = "";
              }}
            />
          </div>
          {uploadPct !== null && (
            <div className="mx-auto mt-4 max-w-sm">
              <div className="h-2 overflow-hidden rounded-full bg-slate-800">
                <div className="h-full bg-indigo-500 transition-all" style={{ width: `${uploadPct}%` }} />
              </div>
              <p className="mt-1 text-xs text-slate-400">Uploading… {uploadPct}%</p>
            </div>
          )}
        </section>
      )}

      {uploadResults && (
        <section className="card-surface p-4 text-xs">
          <div className="mb-2 flex items-center justify-between">
            <span className="font-medium text-slate-200">
              Upload summary: {uploadResults.uploaded_count} uploaded, {uploadResults.duplicate_count} duplicate(s), {uploadResults.rejected_count} rejected
            </span>
            <button type="button" onClick={() => setUploadResults(null)} className="text-slate-400 hover:text-slate-200">
              <X className="h-4 w-4" />
            </button>
          </div>
          <div className="space-y-1">
            {uploadResults.results.map((r, i) => (
              <div key={i} className="flex items-center justify-between rounded bg-slate-950/60 px-3 py-1.5">
                <span className="font-mono text-slate-200">{r.filename}</span>
                <span
                  className={
                    r.status === "uploaded"
                      ? "text-emerald-400"
                      : r.status === "duplicate"
                        ? "text-amber-300"
                        : "text-rose-300"
                  }
                >
                  {r.status}
                  {r.detail ? ` — ${r.detail}` : ""}
                </span>
              </div>
            ))}
          </div>
        </section>
      )}

      <section className="card-surface p-5">
        <div className="mb-4 flex flex-wrap gap-3">
          <div className="relative min-w-[220px] flex-1">
            <Search className="absolute left-3 top-2.5 h-4 w-4 text-slate-500" />
            <input
              type="text"
              placeholder="Search filename…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 py-2 pl-9 pr-3 text-sm text-slate-100 outline-none focus:border-indigo-500"
            />
          </div>
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-200"
          >
            <option value="">All statuses</option>
            {["UPLOADED", "QUEUED", "PARSING", "CHUNKING", "EMBEDDING", "INDEXING", "INDEXED", "FAILED"].map((st) => (
              <option key={st} value={st}>{st}</option>
            ))}
          </select>
          <select
            value={visibilityFilter}
            onChange={(e) => setVisibilityFilter(e.target.value)}
            className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-200"
          >
            <option value="">All visibility</option>
            <option value="workspace">workspace</option>
            <option value="restricted">restricted</option>
          </select>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-800 text-slate-400">
              <tr>
                <th className="py-2 pr-4">Filename</th>
                <th className="py-2 pr-4">Status / Progress</th>
                <th className="py-2 pr-4">Pages</th>
                <th className="py-2 pr-4">Visibility</th>
                <th className="py-2 pr-4">Size</th>
                <th className="py-2 pr-4">Uploaded</th>
                <th className="py-2">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-800/60">
              {loading ? (
                <tr><td colSpan={7} className="py-6 text-center text-slate-400">Loading documents…</td></tr>
              ) : docs.length === 0 ? (
                <tr><td colSpan={7} className="py-6 text-center text-slate-400">No documents found in this workspace.</td></tr>
              ) : (
                docs.map((d) => (
                  <tr key={d.id}>
                    <td className="py-2.5 pr-4">
                      <div className="font-medium text-slate-100">{d.filename}</div>
                      {d.error_message && (
                        <div className="mt-0.5 max-w-xs truncate text-[11px] text-rose-300" title={d.error_message}>
                          {d.error_message}
                        </div>
                      )}
                    </td>
                    <td className="py-2.5 pr-4">
                      <div className="flex items-center gap-2">
                        <span className={`rounded-full px-2.5 py-0.5 font-mono text-[11px] ${statusBadgeClass(d.status)}`}>
                          {d.status}
                        </span>
                        {IN_FLIGHT_STATES.has(d.status) && (
                          <span className="font-mono text-[11px] text-slate-400">{d.progress_pct}%</span>
                        )}
                      </div>
                      {IN_FLIGHT_STATES.has(d.status) && (
                        <div className="mt-1 h-1.5 w-28 overflow-hidden rounded-full bg-slate-800">
                          <div className="h-full bg-amber-400 transition-all" style={{ width: `${d.progress_pct}%` }} />
                        </div>
                      )}
                    </td>
                    <td className="py-2.5 pr-4 font-mono text-slate-400">{d.page_count ?? "—"}</td>
                    <td className="py-2.5 pr-4">
                      <span className={`inline-flex items-center gap-1 font-mono text-[11px] ${d.visibility === "restricted" ? "text-amber-300" : "text-slate-300"}`}>
                        {d.visibility === "restricted" ? <Lock className="h-3 w-3" /> : <Unlock className="h-3 w-3" />}
                        {d.visibility}
                      </span>
                    </td>
                    <td className="py-2.5 pr-4 font-mono text-slate-400">{formatBytes(d.file_size)}</td>
                    <td className="py-2.5 pr-4 text-slate-400">{new Date(d.created_at).toLocaleString()}</td>
                    <td className="py-2.5">
                      <div className="flex items-center gap-1">
                        <button
                          type="button"
                          onClick={() => setPreviewDoc(d)}
                          className="rounded p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
                          title="Preview"
                        >
                          <Eye className="h-4 w-4" />
                        </button>
                        {canWrite && (
                          <>
                            <button
                              type="button"
                              onClick={() => onReindexOrRetry(d)}
                              disabled={IN_FLIGHT_STATES.has(d.status)}
                              className="rounded p-1.5 text-slate-400 hover:bg-slate-800 hover:text-indigo-300 disabled:opacity-40"
                              title={d.status === "FAILED" ? "Retry ingestion" : "Re-index document"}
                            >
                              <RefreshCw className="h-4 w-4" />
                            </button>
                            <button
                              type="button"
                              onClick={() => onToggleVisibility(d)}
                              className="rounded p-1.5 text-slate-400 hover:bg-slate-800 hover:text-amber-300"
                              title="Toggle visibility"
                            >
                              {d.visibility === "restricted" ? <Unlock className="h-4 w-4" /> : <Lock className="h-4 w-4" />}
                            </button>
                            <button
                              type="button"
                              onClick={() => onDelete(d)}
                              className="rounded p-1.5 text-slate-400 hover:bg-rose-500/20 hover:text-rose-300"
                              title="Delete"
                            >
                              <Trash2 className="h-4 w-4" />
                            </button>
                          </>
                        )}
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-slate-800 pt-3 text-xs text-slate-400">
          <div className="flex items-center gap-2">
            <span>Rows per page:</span>
            <select
              value={pageSize}
              onChange={(e) => setPageSize(Number(e.target.value))}
              className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200"
            >
              <option value={2}>2</option>
              <option value={10}>10</option>
              <option value={25}>25</option>
              <option value={50}>50</option>
            </select>
            <span>
              Total: <strong className="text-slate-200">{total}</strong>
            </span>
          </div>
          <div className="flex items-center gap-2">
            <span>
              Page <strong className="text-slate-200">{page}</strong> of{" "}
              <strong className="text-slate-200">{Math.max(1, Math.ceil(total / pageSize))}</strong>
            </span>
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-slate-200 hover:bg-slate-700 disabled:opacity-40"
            >
              Prev
            </button>
            <button
              type="button"
              disabled={page >= Math.max(1, Math.ceil(total / pageSize))}
              onClick={() => setPage((p) => p + 1)}
              className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-slate-200 hover:bg-slate-700 disabled:opacity-40"
            >
              Next
            </button>
          </div>
        </div>
      </section>

      {previewDoc && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4">
          <div className="flex h-[85vh] w-full max-w-4xl flex-col overflow-hidden rounded-xl border border-slate-700 bg-slate-900">
            <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
              <div className="text-sm font-medium text-slate-100">{previewDoc.filename}</div>
              <button type="button" onClick={() => setPreviewDoc(null)} className="text-slate-400 hover:text-white">
                <X className="h-5 w-5" />
              </button>
            </div>
            <iframe
              title={previewDoc.filename}
              src={getDocumentFileUrl(activeWorkspace.id, previewDoc.id)}
              className="flex-1 bg-slate-950"
            />
          </div>
        </div>
      )}
    </div>
  );
}
