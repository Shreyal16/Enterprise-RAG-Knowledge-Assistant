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

export default api;
