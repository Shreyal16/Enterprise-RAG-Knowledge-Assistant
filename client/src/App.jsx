import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AuthProvider, useAuth } from "./context/AuthContext";
import { WorkspaceProvider } from "./context/WorkspaceContext";
import AppLayout from "./layouts/AppLayout";
import AuthPage from "./pages/AuthPage";
import ChatPage from "./pages/ChatPage";
import DiagnosticsPage from "./pages/DiagnosticsPage";
import DocumentsPage from "./pages/DocumentsPage";
import EvaluationPage from "./pages/EvaluationPage";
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
          <Route path="/chat" element={<ChatPage />} />
          <Route path="/retrieval" element={<RetrievalLabPage />} />
          <Route path="/documents" element={<DocumentsPage />} />
          <Route path="/workspaces" element={<WorkspacesPage />} />
          <Route path="/evaluation" element={<EvaluationPage />} />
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
