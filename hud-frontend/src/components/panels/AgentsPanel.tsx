"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { CheckCircle2, Loader2, Plus, RefreshCw, TriangleAlert, X } from "lucide-react";
import { backendJson, errorText, postJson } from "@/lib/backend";
import { PanelMessage, Tabs } from "@/components/SideRail";

interface AgentSpec {
  name: string;
  role: string;
  builtin: boolean;
  tools: string[];
}

interface AgentTask {
  task_id: string;
  agent_name: string;
  goal: string;
  status: string;
  attempt: number;
  result_summary: string;
  verified: boolean;
  verification_note: string;
}

interface AgentMessage {
  id: number;
  from_agent: string;
  to_agent: string;
  message: string;
}

interface Monitor {
  id: string;
  name: string;
  url: string;
  category: string;
  interval_minutes: number;
  last_diff_summary: string;
}

interface MonitorEvent {
  id: number;
  monitor_name: string;
  diff_summary: string;
  detected_at: number;
}

interface AgentsOverview {
  agents?: AgentSpec[];
  tasks?: AgentTask[];
  messages?: AgentMessage[];
  monitors?: Monitor[];
  monitor_events?: MonitorEvent[];
}

type AgentsTab = "agents" | "tasks" | "sites";

const TABS: { id: AgentsTab; label: string }[] = [
  { id: "agents", label: "Agents" },
  { id: "tasks", label: "Tasks" },
  { id: "sites", label: "Watched sites" },
];

const TASK_STATUS: Record<string, string> = {
  RUNNING: "Working",
  RETRYING: "Trying again",
  VERIFYING: "Checking the result",
  COMPLETED: "Done",
  FAILED: "Failed",
};

const readable = (name: string) => {
  const words = name.replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
};

function TaskIcon({ task }: { task: AgentTask }) {
  if (task.status === "FAILED") return <TriangleAlert className="h-4 w-4 text-hud-crimson" />;
  if (task.status === "COMPLETED") return <CheckCircle2 className="h-4 w-4 text-hud-emerald" />;
  return <Loader2 className="h-4 w-4 animate-spin text-hud-amber" />;
}

export function AgentsPanel() {
  const [tab, setTab] = useState<AgentsTab>("agents");
  const [data, setData] = useState<AgentsOverview>({});
  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState({ name: "", role: "", system_prompt: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const run = useCallback(async (action: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }, []);

  const load = useCallback(async () => setData(await backendJson<AgentsOverview>("/api/agents")), []);

  useEffect(() => {
    void run(load);
  }, [run, load]);

  const agents = data.agents ?? [];
  const tasks = data.tasks ?? [];
  const messages = data.messages ?? [];
  const monitors = data.monitors ?? [];
  const events = data.monitor_events ?? [];

  const createAgent = (ev: FormEvent) => {
    ev.preventDefault();
    if (!draft.name.trim() || !draft.system_prompt.trim()) return;
    void run(async () => {
      const res = await postJson<{ status: string; error?: string }>("/api/agents/custom", {
        name: draft.name.trim(),
        role: draft.role.trim() || draft.name.trim(),
        system_prompt: draft.system_prompt.trim(),
      });
      if (res.status !== "SUCCESS") throw new Error("That name is taken or can't be used. Pick another one.");
      setDraft({ name: "", role: "", system_prompt: "" });
      setAdding(false);
      await load();
    });
  };

  const checkSites = () =>
    void run(async () => {
      await backendJson("/api/agents/monitors/check", { method: "POST" });
      await load();
    });

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <Tabs tabs={TABS} active={tab} onChange={setTab} />
      {error && (
        <div className="mb-3">
          <PanelMessage tone="error">{error}</PanelMessage>
        </div>
      )}

      {tab === "agents" && (
        <div className="flex min-h-0 flex-1 flex-col gap-3">
          <div className="flex items-center justify-between gap-3">
            <p className="text-[13px] text-slate-300">Specialists JARVIS can hand work to.</p>
            <button type="button" onClick={() => setAdding((v) => !v)} aria-expanded={adding} className="hud-btn">
              {adding ? <X className="h-4 w-4" /> : <Plus className="h-4 w-4" />}
              {adding ? "Cancel" : "New agent"}
            </button>
          </div>
          {adding && (
            <form onSubmit={createAgent} className="hud-row space-y-2 p-3">
              <input
                type="text"
                autoFocus
                value={draft.name}
                onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                aria-label="Agent name"
                placeholder="Name, e.g. finance analyst"
                className="hud-input"
              />
              <input
                type="text"
                value={draft.role}
                onChange={(e) => setDraft({ ...draft, role: e.target.value })}
                aria-label="Role"
                placeholder="What it does (optional)"
                className="hud-input"
              />
              <textarea
                value={draft.system_prompt}
                onChange={(e) => setDraft({ ...draft, system_prompt: e.target.value })}
                aria-label="Instructions"
                placeholder="Instructions it should follow"
                rows={3}
                className="hud-input resize-none"
              />
              <button
                type="submit"
                disabled={busy || !draft.name.trim() || !draft.system_prompt.trim()}
                className="hud-btn hud-btn-primary w-full"
              >
                Create agent
              </button>
            </form>
          )}
          <ul className="min-h-0 flex-1 space-y-2 overflow-y-auto pr-1">
            {agents.map((a) => (
              <li key={a.name} className="hud-row px-3 py-2.5" title={a.tools.join(", ")}>
                <p className="text-sm font-semibold text-white">
                  {readable(a.name)}
                  {!a.builtin && <span className="ml-2 text-xs font-normal text-cyan-200">Yours</span>}
                </p>
                <p className="mt-0.5 text-[13px] text-slate-300">{a.role}</p>
              </li>
            ))}
          </ul>
        </div>
      )}

      {tab === "tasks" && (
        <div className="min-h-0 flex-1 space-y-2 overflow-y-auto pr-1">
          {tasks.length === 0 && !busy && !error && (
            <PanelMessage>
              No tasks yet. Try &ldquo;Ask the research agent to compare the best laptops under $1,000.&rdquo;
            </PanelMessage>
          )}
          {tasks.map((t) => (
            <details key={t.task_id} className="hud-row px-3 py-2.5">
              <summary className="flex cursor-pointer list-none items-start gap-2.5">
                <span className="mt-0.5">
                  <TaskIcon task={t} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-[13px] text-white">{t.goal}</span>
                  <span className="mt-0.5 block text-xs text-slate-400">
                    {readable(t.agent_name)}: {TASK_STATUS[t.status] || t.status}
                    {t.attempt > 1 ? `, attempt ${t.attempt}` : ""}
                  </span>
                </span>
              </summary>
              <div className="mt-2 space-y-2 border-t border-slate-600/40 pt-2 text-[13px] leading-relaxed">
                {t.result_summary && <p className="whitespace-pre-wrap break-words text-slate-200">{t.result_summary}</p>}
                {t.verification_note && <p className="text-slate-400">Check: {t.verification_note}</p>}
                {!t.result_summary && !t.verification_note && <p className="text-slate-400">No result yet.</p>}
              </div>
            </details>
          ))}
          {messages.length > 0 && (
            <details className="pt-2">
              <summary className="cursor-pointer text-[13px] text-slate-300 hover:text-white">
                Messages between agents ({messages.length})
              </summary>
              <ul className="mt-2 space-y-2">
                {messages.map((m) => (
                  <li key={m.id} className="hud-row px-3 py-2 text-[13px]">
                    <p className="text-xs text-slate-400">
                      {readable(m.from_agent)} to {readable(m.to_agent)}
                    </p>
                    <p className="mt-0.5 break-words text-slate-200">{m.message}</p>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </div>
      )}

      {tab === "sites" && (
        <div className="flex min-h-0 flex-1 flex-col gap-3">
          <div className="flex items-center justify-between gap-3">
            <p className="text-[13px] text-slate-300">JARVIS tells you when these pages change.</p>
            {monitors.length > 0 && (
              <button type="button" onClick={checkSites} disabled={busy} className="hud-btn">
                <RefreshCw className={`h-4 w-4 ${busy ? "animate-spin" : ""}`} />
                Check now
              </button>
            )}
          </div>
          <div className="min-h-0 flex-1 space-y-2 overflow-y-auto pr-1">
            {monitors.length === 0 && !busy && !error && (
              <PanelMessage>No sites yet. Try &ldquo;Watch example.com and tell me when it changes.&rdquo;</PanelMessage>
            )}
            {monitors.map((m) => (
              <div key={m.id} className="hud-row px-3 py-2.5 text-[13px]">
                <p className="font-semibold text-white">{m.name}</p>
                <p className="truncate text-xs text-slate-400" title={m.url}>
                  {m.url}, every {m.interval_minutes} min
                </p>
                {m.last_diff_summary && <p className="mt-1 whitespace-pre-line text-slate-200">{m.last_diff_summary}</p>}
              </div>
            ))}
            {events.length > 0 && (
              <>
                <h3 className="pt-2 text-[13px] font-semibold text-slate-200">Recent changes</h3>
                {events.map((e) => (
                  <div key={e.id} className="hud-row px-3 py-2.5 text-[13px]">
                    <p className="text-xs text-slate-400">
                      {e.monitor_name}, {new Date(e.detected_at * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}
                    </p>
                    <p className="mt-1 whitespace-pre-line text-slate-200">{e.diff_summary}</p>
                  </div>
                ))}
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
