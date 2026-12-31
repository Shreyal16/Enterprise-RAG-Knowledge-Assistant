import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { createWorkspace as apiCreateWorkspace, fetchWorkspaces } from "../services/api";
import { useAuth } from "./AuthContext";

const WorkspaceContext = createContext(null);
const ACTIVE_WS_KEY = "rag_active_workspace_id";

export function WorkspaceProvider({ children }) {
  const { user } = useAuth();
  const [workspaces, setWorkspaces] = useState([]);
  const [activeId, setActiveId] = useState(() => localStorage.getItem(ACTIVE_WS_KEY) || null);
  const [loading, setLoading] = useState(false);

  const reloadWorkspaces = useCallback(async () => {
    if (!user) {
      setWorkspaces([]);
      setActiveId(null);
      return;
    }
    setLoading(true);
    try {
      const list = await fetchWorkspaces();
      setWorkspaces(list);
      setActiveId((prev) => {
        if (prev && list.some((w) => w.id === prev)) return prev;
        const first = list[0]?.id || null;
        if (first) localStorage.setItem(ACTIVE_WS_KEY, first);
        else localStorage.removeItem(ACTIVE_WS_KEY);
        return first;
      });
    } finally {
      setLoading(false);
    }
  }, [user]);

  useEffect(() => {
    reloadWorkspaces();
  }, [reloadWorkspaces]);

  const selectWorkspace = (id) => {
    setActiveId(id);
    if (id) localStorage.setItem(ACTIVE_WS_KEY, id);
    else localStorage.removeItem(ACTIVE_WS_KEY);
  };

  const createWorkspace = async (name, description) => {
    const ws = await apiCreateWorkspace({ name, description });
    await reloadWorkspaces();
    selectWorkspace(ws.id);
    return ws;
  };

  const activeWorkspace = workspaces.find((w) => w.id === activeId) || null;

  return (
    <WorkspaceContext.Provider
      value={{
        workspaces,
        activeWorkspace,
        activeWorkspaceId: activeWorkspace?.id || null,
        loading,
        selectWorkspace,
        reloadWorkspaces,
        createWorkspace,
      }}
    >
      {children}
    </WorkspaceContext.Provider>
  );
}

export function useWorkspace() {
  const ctx = useContext(WorkspaceContext);
  if (!ctx) throw new Error("useWorkspace must be used inside WorkspaceProvider");
  return ctx;
}
