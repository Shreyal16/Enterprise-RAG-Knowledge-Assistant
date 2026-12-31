import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AuthProvider, useAuth } from "./context/AuthContext";
import { WorkspaceProvider } from "./context/WorkspaceContext";
import AppLayout from "./layouts/AppLayout";
import AuthPage from "./pages/AuthPage";
import DiagnosticsPage from "./pages/DiagnosticsPage";
import DocumentsPage from "./pages/DocumentsPage";
import PhasePlaceholderPage from "./pages/PhasePlaceholderPage";
import RetrievalLabPage from "./pages/RetrievalLabPage";
import WorkspacesPage from "./pages/WorkspacesPage";

function ProtectedApp() {
  const { user, loading } = useAuth();

  if (loading) {
    return (
      <div className="flex h-screen items-center justify-center bg-slate-950 text-sm text-slate-400">
        Loading session…
      </div>
    );
  }

  if (!user) {
    return <AuthPage />;
  }

  return (
    <WorkspaceProvider>
      <Routes>
        <Route element={<AppLayout />}>
          <Route
            path="/"
            element={
              <PhasePlaceholderPage
                title="Analytics Dashboard"
                phase="Phase 9"
                description="Real PostgreSQL, ingestion, retrieval, latency, and live GPU/model utilization metrics."
              />
            }
          />
          <Route
            path="/chat"
            element={
              <PhasePlaceholderPage
                title="Knowledge Chat & Citation Viewer"
                phase="Phase 6"
                description="SSE streaming answers from local Qwen3 4B Q3_K_M with verified citations and bundled pdfjs-dist highlighting."
              />
            }
          />
          <Route path="/retrieval" element={<RetrievalLabPage />} />
          <Route path="/documents" element={<DocumentsPage />} />
          <Route path="/workspaces" element={<WorkspacesPage />} />
          <Route
            path="/evaluation"
            element={
              <PhasePlaceholderPage
                title="RAG Evaluation"
                phase="Phase 8"
                description="Local Ragas evaluation runs, Recall@K, MRR, NDCG@K, Citation Validity Rate, and config comparisons."
              />
            }
          />
          <Route path="/diagnostics" element={<DiagnosticsPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </WorkspaceProvider>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <ProtectedApp />
      </AuthProvider>
    </BrowserRouter>
  );
}
