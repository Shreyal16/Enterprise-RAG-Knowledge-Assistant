import axios from "axios";

const api = axios.create({
  baseURL: "/api",
  withCredentials: true,
  headers: { "Content-Type": "application/json" },
  timeout: 30000,
});

function readCookie(name) {
  const match = document.cookie.match(new RegExp(`(?:^|; )${name}=([^;]*)`));
  return match ? decodeURIComponent(match[1]) : null;
}

const MUTATING_METHODS = new Set(["post", "put", "patch", "delete"]);

api.interceptors.request.use((config) => {
  const method = (config.method || "get").toLowerCase();
  if (MUTATING_METHODS.has(method)) {
    const csrf = readCookie("rag_csrf_token");
    if (csrf) {
      config.headers = config.headers || {};
      config.headers["X-CSRF-Token"] = csrf;
    }
  }
  return config;
});

// Silent refresh interceptor on 401 (skips auth endpoints to avoid loops)
let refreshing = null;
api.interceptors.response.use(
  (res) => res,
  async (err) => {
    const original = err.config;
    const url = original?.url || "";
    const skipRefresh =
      url.includes("/auth/login") ||
      url.includes("/auth/register") ||
      url.includes("/auth/refresh") ||
      url.includes("/auth/logout") ||
      url.includes("/auth/me");

    if (err.response?.status === 401 && !original?._retry && !skipRefresh) {
      original._retry = true;
      try {
        if (!refreshing) {
          refreshing = api.post("/auth/refresh").finally(() => {
            refreshing = null;
          });
        }
        await refreshing;
        return api(original);
      } catch {
        return Promise.reject(err);
      }
    }
    return Promise.reject(err);
  }
);

// Health / Diagnostics
export const fetchHealthSummary = () => api.get("/health/summary").then((r) => r.data);
export const fetchStorageDiagnostic = () => api.get("/health/storage").then((r) => r.data);
export const fetchGpuHealth = () => api.get("/health/gpu").then((r) => r.data);

// Auth
export const registerUser = (payload) => api.post("/auth/register", payload).then((r) => r.data);
export const loginUser = (payload) => api.post("/auth/login", payload).then((r) => r.data);
export const logoutUser = () => api.post("/auth/logout").then((r) => r.data);
export const fetchCurrentUser = () => api.get("/auth/me").then((r) => r.data);

// Workspaces
export const fetchWorkspaces = () => api.get("/workspaces").then((r) => r.data);
export const createWorkspace = (payload) => api.post("/workspaces", payload).then((r) => r.data);
export const updateWorkspace = (wsId, payload) => api.patch(`/workspaces/${wsId}`, payload).then((r) => r.data);
export const fetchMembers = (wsId) => api.get(`/workspaces/${wsId}/members`).then((r) => r.data);
export const addMember = (wsId, payload) => api.post(`/workspaces/${wsId}/members`, payload).then((r) => r.data);
export const updateMemberRole = (wsId, userId, role) =>
  api.patch(`/workspaces/${wsId}/members/${userId}`, { role }).then((r) => r.data);
export const removeMember = (wsId, userId) =>
  api.delete(`/workspaces/${wsId}/members/${userId}`).then((r) => r.data);

// Documents
export const fetchDocuments = (wsId, params = {}) =>
  api.get(`/workspaces/${wsId}/documents`, { params }).then((r) => r.data);

export const uploadDocuments = (wsId, files, visibility = "workspace", onUploadProgress) => {
  const form = new FormData();
  files.forEach((f) => form.append("files", f));
  form.append("visibility", visibility);
  return api
    .post(`/workspaces/${wsId}/documents/upload`, form, {
      headers: { "Content-Type": "multipart/form-data" },
      onUploadProgress,
    })
    .then((r) => r.data);
};

export const updateDocumentVisibility = (wsId, docId, visibility) =>
  api.patch(`/workspaces/${wsId}/documents/${docId}`, { visibility }).then((r) => r.data);

export const deleteDocument = (wsId, docId) =>
  api.delete(`/workspaces/${wsId}/documents/${docId}`);

export const reindexDocument = (wsId, docId) =>
  api.post(`/workspaces/${wsId}/documents/${docId}/reindex`).then((r) => r.data);

export const retryDocument = (wsId, docId) =>
  api.post(`/workspaces/${wsId}/documents/${docId}/retry`).then((r) => r.data);

export const fetchIndexConsistency = (wsId) =>
  api.get(`/workspaces/${wsId}/documents/index-consistency`).then((r) => r.data);

export const getDocumentFileUrl = (wsId, docId) =>
  `/api/workspaces/${wsId}/documents/${docId}/file`;

// RAG Retrieval Diagnostics
export const runRetrievalDiagnostics = (wsId, payload) =>
  api.post(`/workspaces/${wsId}/rag/diagnostics`, payload).then((r) => r.data);

// Chat & Grounded Generation
export const fetchConversations = (wsId) =>
  api.get(`/workspaces/${wsId}/conversations`).then((r) => r.data);

export const createConversation = (wsId, title = null) =>
  api.post(`/workspaces/${wsId}/conversations`, title ? { title } : {}).then((r) => r.data);

export const fetchConversationDetail = (wsId, convId) =>
  api.get(`/workspaces/${wsId}/conversations/${convId}`).then((r) => r.data);

export const deleteConversation = (wsId, convId) =>
  api.delete(`/workspaces/${wsId}/conversations/${convId}`);

export const submitMessageFeedback = (wsId, messageId, rating, comment = null) =>
  api
    .post(`/workspaces/${wsId}/messages/${messageId}/feedback`, { rating, comment })
    .then((r) => r.data);

// RAG Evaluation (Phase 8 — 100% local)
export const fetchEvalCapabilities = (wsId) =>
  api.get(`/workspaces/${wsId}/evaluation/capabilities`).then((r) => r.data);

export const seedSampleEvalCorpus = (wsId) =>
  api.post(`/workspaces/${wsId}/evaluation/seed-sample`, {}, { timeout: 180000 }).then((r) => r.data);

export const fetchEvalDatasets = (wsId) =>
  api.get(`/workspaces/${wsId}/evaluation/datasets`).then((r) => r.data);

export const createEvalDataset = (wsId, payload) =>
  api.post(`/workspaces/${wsId}/evaluation/datasets`, payload).then((r) => r.data);

export const deleteEvalDataset = (wsId, datasetId) =>
  api.delete(`/workspaces/${wsId}/evaluation/datasets/${datasetId}`);

export const fetchEvalRuns = (wsId) =>
  api.get(`/workspaces/${wsId}/evaluation/runs`).then((r) => r.data);

export const fetchEvalRunDetail = (wsId, runId) =>
  api.get(`/workspaces/${wsId}/evaluation/runs/${runId}`).then((r) => r.data);

export const executeEvalRun = (wsId, payload) =>
  api.post(`/workspaces/${wsId}/evaluation/runs`, payload, { timeout: 300000 }).then((r) => r.data);

// Analytics & Audit Logs (Phase 9)
export const fetchAnalyticsSummary = (wsId) =>
  api.get(`/workspaces/${wsId}/analytics/summary`).then((r) => r.data);

export const fetchQueryStats = (wsId, days = 14) =>
  api.get(`/workspaces/${wsId}/analytics/query-stats`, { params: { days } }).then((r) => r.data);

export const fetchWorkspaceActivity = (wsId, params = {}) =>
  api.get(`/workspaces/${wsId}/analytics/activity`, { params }).then((r) => r.data);

/**
 * Stream chat answer via SSE (POST /api/workspaces/{wsId}/conversations/{convId}/messages/stream).
 * Includes double-submit CSRF header and one automatic /auth/refresh retry on 401.
 */
export async function streamChatMessage(wsId, convId, payload, onEvent, signal) {
  const url = `/api/workspaces/${wsId}/conversations/${convId}/messages/stream`;

  const doFetch = () => {
    const headers = { "Content-Type": "application/json", Accept: "text/event-stream" };
    const csrf = readCookie("rag_csrf_token");
    if (csrf) headers["X-CSRF-Token"] = csrf;
    return fetch(url, {
      method: "POST",
      credentials: "include",
      headers,
      body: JSON.stringify(payload),
      signal,
    });
  };

  let res = await doFetch();
  if (res.status === 401) {
    try {
      await api.post("/auth/refresh");
      res = await doFetch();
    } catch {
      // fall through to error handling below
    }
  }

  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const errJson = await res.json();
      if (errJson?.detail) detail = errJson.detail;
    } catch {
      // ignore non-JSON body
    }
    throw new Error(detail);
  }

  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const dispatchBlock = (block) => {
    let eventName = "message";
    const dataLines = [];
    for (const rawLine of block.split(/\r?\n/)) {
      if (rawLine.startsWith("event:")) {
        eventName = rawLine.slice(6).trim();
      } else if (rawLine.startsWith("data:")) {
        dataLines.push(rawLine.slice(5).trimStart());
      }
    }
    if (!dataLines.length) return;
    const rawData = dataLines.join("\n");
    try {
      onEvent(eventName, JSON.parse(rawData));
    } catch {
      onEvent(eventName, { raw: rawData });
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let sepIdx;
    while ((sepIdx = buffer.search(/\r?\n\r?\n/)) !== -1) {
      const block = buffer.slice(0, sepIdx);
      const matchLen = buffer.slice(sepIdx).startsWith("\r\n\r\n") ? 4 : 2;
      buffer = buffer.slice(sepIdx + matchLen);
      if (block.trim()) dispatchBlock(block);
    }
  }
  if (buffer.trim()) dispatchBlock(buffer);
}

export default api;
