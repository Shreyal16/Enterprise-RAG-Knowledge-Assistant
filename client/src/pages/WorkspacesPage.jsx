import { useCallback, useEffect, useState } from "react";
import { FolderPlus, Trash2, UserPlus } from "lucide-react";
import { useWorkspace } from "../context/WorkspaceContext";
import { addMember, fetchMembers, removeMember, updateMemberRole } from "../services/api";

export default function WorkspacesPage() {
  const { workspaces, activeWorkspace, selectWorkspace, createWorkspace, reloadWorkspaces } =
    useWorkspace();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [members, setMembers] = useState([]);
  const [memberEmail, setMemberEmail] = useState("");
  const [memberRole, setMemberRole] = useState("viewer");
  const [msg, setMsg] = useState(null);
  const [err, setErr] = useState(null);

  const loadMembers = useCallback(async () => {
    if (!activeWorkspace) {
      setMembers([]);
      return;
    }
    try {
      setMembers(await fetchMembers(activeWorkspace.id));
    } catch (e) {
      setErr(e?.response?.data?.detail || "Failed to load members");
    }
  }, [activeWorkspace]);

  useEffect(() => {
    loadMembers();
  }, [loadMembers]);

  const onCreate = async (e) => {
    e.preventDefault();
    setErr(null);
    setMsg(null);
    try {
      await createWorkspace(name, description || null);
      setName("");
      setDescription("");
      setMsg("Workspace created.");
    } catch (e2) {
      setErr(e2?.response?.data?.detail || "Failed to create workspace");
    }
  };

  const onAddMember = async (e) => {
    e.preventDefault();
    if (!activeWorkspace) return;
    setErr(null);
    setMsg(null);
    try {
      await addMember(activeWorkspace.id, { email: memberEmail, role: memberRole });
      setMemberEmail("");
      setMsg("Member added.");
      await loadMembers();
      await reloadWorkspaces();
    } catch (e2) {
      setErr(e2?.response?.data?.detail || "Failed to add member");
    }
  };

  const onRoleChange = async (userId, role) => {
    if (!activeWorkspace) return;
    setErr(null);
    try {
      await updateMemberRole(activeWorkspace.id, userId, role);
      await loadMembers();
    } catch (e2) {
      setErr(e2?.response?.data?.detail || "Failed to update role");
    }
  };

  const onRemove = async (userId) => {
    if (!activeWorkspace) return;
    setErr(null);
    try {
      await removeMember(activeWorkspace.id, userId);
      await loadMembers();
    } catch (e2) {
      setErr(e2?.response?.data?.detail || "Failed to remove member");
    }
  };

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div>
        <h2 className="text-xl font-semibold text-slate-100">Workspaces & Access Control</h2>
        <p className="text-sm text-slate-400">
          Isolated knowledge bases with backend-enforced RBAC (admin, editor, viewer) and durable BM25 index generation tracking.
        </p>
      </div>

      {err && <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200">{err}</div>}
      {msg && <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-3 text-xs text-emerald-200">{msg}</div>}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section className="card-surface p-5">
          <h3 className="mb-3 flex items-center gap-2 text-sm font-semibold text-slate-200">
            <FolderPlus className="h-4 w-4 text-indigo-400" /> Create Workspace
          </h3>
          <form onSubmit={onCreate} className="space-y-3">
            <input
              type="text"
              required
              placeholder="Workspace name (e.g. HR Policies)"
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 outline-none focus:border-indigo-500"
            />
            <input
              type="text"
              placeholder="Optional description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 outline-none focus:border-indigo-500"
            />
            <button
              type="submit"
              className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500"
            >
              Create Workspace
            </button>
          </form>
        </section>

        <section className="card-surface p-5">
          <h3 className="mb-3 text-sm font-semibold text-slate-200">Your Workspaces ({workspaces.length})</h3>
          {workspaces.length === 0 ? (
            <p className="text-xs text-slate-400">No workspaces yet. Create one to begin uploading documents.</p>
          ) : (
            <div className="space-y-2">
              {workspaces.map((ws) => (
                <button
                  key={ws.id}
                  type="button"
                  onClick={() => selectWorkspace(ws.id)}
                  className={`flex w-full items-center justify-between rounded-lg border p-3 text-left transition-colors ${
                    activeWorkspace?.id === ws.id
                      ? "border-indigo-500/60 bg-indigo-600/15"
                      : "border-slate-800 bg-slate-950/50 hover:border-slate-700"
                  }`}
                >
                  <div>
                    <div className="text-sm font-medium text-slate-100">{ws.name}</div>
                    <div className="mt-0.5 text-xs text-slate-400">
                      {ws.document_count} docs • {ws.chunk_count} chunks • gen #{ws.index_generation}
                    </div>
                  </div>
                  <span className="rounded-full bg-slate-800 px-2.5 py-0.5 font-mono text-[11px] text-indigo-300">
                    {ws.role}
                  </span>
                </button>
              ))}
            </div>
          )}
        </section>
      </div>

      {activeWorkspace && (
        <section className="card-surface p-5">
          <h3 className="mb-4 text-sm font-semibold text-slate-200">
            Members — {activeWorkspace.name}
          </h3>

          {activeWorkspace.role === "admin" && (
            <form onSubmit={onAddMember} className="mb-4 flex flex-wrap gap-2">
              <input
                type="email"
                required
                placeholder="Existing user email"
                value={memberEmail}
                onChange={(e) => setMemberEmail(e.target.value)}
                className="min-w-[240px] flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 outline-none focus:border-indigo-500"
              />
              <select
                value={memberRole}
                onChange={(e) => setMemberRole(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100"
              >
                <option value="viewer">viewer</option>
                <option value="editor">editor</option>
                <option value="admin">admin</option>
              </select>
              <button
                type="submit"
                className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500"
              >
                <UserPlus className="h-4 w-4" /> Add
              </button>
            </form>
          )}

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-slate-800 text-slate-400">
                <tr>
                  <th className="py-2 pr-4">Name</th>
                  <th className="py-2 pr-4">Email</th>
                  <th className="py-2 pr-4">Role</th>
                  {activeWorkspace.role === "admin" && <th className="py-2">Actions</th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {members.map((m) => (
                  <tr key={m.id}>
                    <td className="py-2 pr-4 text-slate-100">{m.full_name}</td>
                    <td className="py-2 pr-4 font-mono text-slate-400">{m.email}</td>
                    <td className="py-2 pr-4">
                      {activeWorkspace.role === "admin" ? (
                        <select
                          value={m.role}
                          onChange={(e) => onRoleChange(m.user_id, e.target.value)}
                          className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200"
                        >
                          <option value="viewer">viewer</option>
                          <option value="editor">editor</option>
                          <option value="admin">admin</option>
                        </select>
                      ) : (
                        <span className="font-mono text-indigo-300">{m.role}</span>
                      )}
                    </td>
                    {activeWorkspace.role === "admin" && (
                      <td className="py-2">
                        <button
                          type="button"
                          onClick={() => onRemove(m.user_id)}
                          className="rounded p-1 text-slate-400 hover:bg-rose-500/20 hover:text-rose-300"
                          title="Remove member"
                        >
                          <Trash2 className="h-4 w-4" />
                        </button>
                      </td>
                    )}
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
