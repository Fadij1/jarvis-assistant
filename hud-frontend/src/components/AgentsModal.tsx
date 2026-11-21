"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  Bot,
  CheckCircle2,
  Globe,
  MessageSquareCode,
  Plus,
  RefreshCw,
  ShieldAlert,
  X,
} from "lucide-react";

interface AgentSpec {
  name: string;
  role: string;
  builtin: boolean;
  tools: string[];
}

interface AgentTaskItem {
  task_id: string;
  agent_name: string;
  goal: string;
  status: string;
  attempt: number;
  max_retries: number;
  model_used: string;
  steps: string[];
  result_summary: string;
  verified: boolean;
  verification_note: string;
}

interface AgentMsgItem {
  id: number;
  task_id: string;
  from_agent: string;
  to_agent: string;
  message: string;
  timestamp: number;
}

interface MonitorItem {
  id: string;
  name: string;
  url: string;
  category: string;
  interval_minutes: number;
  last_diff_summary: string;
}

interface AgentsModalProps {
  open: boolean;
  onClose: () => void;
}

const BACKEND_HTTP = "http://127.0.0.1:8765";

export function AgentsModal({ open, onClose }: AgentsModalProps) {
  const [agents, setAgents] = useState<AgentSpec[]>([]);
  const [tasks, setTasks] = useState<AgentTaskItem[]>([]);
  const [messages, setMessages] = useState<AgentMsgItem[]>([]);
  const [monitors, setMonitors] = useState<MonitorItem[]>([]);
  const [loading, setLoading] = useState(false);

  const [newName, setNewName] = useState("");
  const [newRole, setNewRole] = useState("");
  const [newPrompt, setNewPrompt] = useState("");

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const resp = await fetch(`${BACKEND_HTTP}/api/agents`);
      if (resp.ok) {
        const data = await resp.json();
        setAgents(Array.isArray(data.agents) ? data.agents : []);
        setTasks(Array.isArray(data.tasks) ? data.tasks : []);
        setMessages(Array.isArray(data.messages) ? data.messages : []);
        setMonitors(Array.isArray(data.monitors) ? data.monitors : []);
      }
    } catch {
      // ignore offline backend error
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open) {
      void loadData();
    }
  }, [open, loadData]);

  const handleCreateAgent = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim() || !newPrompt.trim()) return;
    await fetch(`${BACKEND_HTTP}/api/agents/custom`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: newName.trim(),
        role: newRole.trim() || newName.trim(),
        system_prompt: newPrompt.trim(),
      }),
    });
    setNewName("");
    setNewRole("");
    setNewPrompt("");
    await loadData();
  };

  const handleCheckMonitors = async () => {
    setLoading(true);
    try {
      await fetch(`${BACKEND_HTTP}/api/agents/monitors/check`, { method: "POST" });
      await loadData();
    } finally {
      setLoading(false);
    }
  };

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-md">
      <div className="flex max-h-[88vh] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-hud-emerald/40 bg-slate-950/95 shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
          <div className="flex items-center gap-2.5">
            <Bot className="h-5 w-5 text-hud-emerald" />
            <div>
              <h2 className="font-mono text-sm font-semibold tracking-wider text-emerald-100">
                SUB-AGENTS, PIPELINES &amp; WEB MONITORS
              </h2>
              <p className="font-mono text-[11px] text-slate-400">
                {agents.length} agent(s) · {tasks.length} tracked task(s) · {messages.length} bus message(s) · {monitors.length} monitored site(s)
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void loadData()}
              className="rounded-lg border border-slate-700 p-1.5 text-slate-300 hover:border-hud-emerald/50 hover:text-emerald-200"
            >
              <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
            </button>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-slate-700 p-1.5 text-slate-300 hover:border-rose-500/50 hover:text-rose-200"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="grid flex-1 gap-4 overflow-y-auto p-5 md:grid-cols-2">
          {/* Left: Specialized Agents + Custom Creator */}
          <div className="flex flex-col gap-3">
            <div className="font-mono text-xs font-semibold text-emerald-200">SPECIALIZED AGENTS</div>
            <div className="grid max-h-56 gap-2 overflow-y-auto pr-1 sm:grid-cols-2">
              {agents.map((ag) => (
                <div
                  key={ag.name}
                  className="rounded-xl border border-slate-800 bg-slate-900/50 px-3 py-2"
                >
                  <div className="flex items-center justify-between gap-1">
                    <span className="font-mono text-xs font-semibold text-cyan-300">{ag.name}</span>
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                      {ag.builtin ? "built-in" : "custom"}
                    </span>
                  </div>
                  <p className="mt-0.5 text-[11px] text-slate-300">{ag.role}</p>
                  <p className="mt-1 font-mono text-[10px] text-slate-500">{ag.tools.length} tool(s)</p>
                </div>
              ))}
            </div>

            <form onSubmit={handleCreateAgent} className="grid grid-cols-2 gap-2 rounded-xl border border-slate-800 bg-slate-900/60 p-3">
              <div className="col-span-2 font-mono text-[11px] font-semibold text-slate-300">
                CREATE CUSTOM AGENT
              </div>
              <input
                type="text"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                placeholder="Agent ID (e.g. finance_analyst)"
                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100 placeholder-slate-500 focus:border-hud-emerald focus:outline-none"
              />
              <input
                type="text"
                value={newRole}
                onChange={(e) => setNewRole(e.target.value)}
                placeholder="Role title"
                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:border-hud-emerald focus:outline-none"
              />
              <input
                type="text"
                value={newPrompt}
                onChange={(e) => setNewPrompt(e.target.value)}
                placeholder="System instructions for this specialist..."
                className="col-span-2 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:border-hud-emerald focus:outline-none"
              />
              <button
                type="submit"
                className="col-span-2 flex items-center justify-center gap-1 rounded-lg bg-hud-emerald/20 px-3 py-1.5 font-mono text-xs font-medium text-emerald-200 ring-1 ring-hud-emerald/40 hover:bg-hud-emerald/30"
              >
                <Plus className="h-3.5 w-3.5" />
                REGISTER SPECIALIST AGENT
              </button>
            </form>

            {/* Website & Competitor Monitors */}
            <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3">
              <div className="mb-2 flex items-center justify-between">
                <div className="flex items-center gap-1.5 font-mono text-xs font-semibold text-cyan-200">
                  <Globe className="h-3.5 w-3.5 text-hud-cyan" />
                  MONITORED SITES &amp; COMPETITORS
                </div>
                <button
                  type="button"
                  onClick={() => void handleCheckMonitors()}
                  className="rounded-lg border border-hud-cyan/40 bg-hud-cyan/15 px-2 py-0.5 font-mono text-[10px] text-cyan-200 hover:bg-hud-cyan/25"
                >
                  CHECK NOW
                </button>
              </div>
              {monitors.length === 0 ? (
                <p className="text-xs text-slate-500">
                  Ask JARVIS to monitor a website or competitor URL to track updates automatically.
                </p>
              ) : (
                <div className="flex max-h-32 flex-col gap-1.5 overflow-y-auto">
                  {monitors.map((m) => (
                    <div key={m.id} className="rounded-lg bg-slate-950/60 px-2.5 py-1.5 text-xs">
                      <div className="flex items-center justify-between">
                        <span className="font-mono font-semibold text-cyan-300">{m.name}</span>
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-amber-300">
                          {m.category}
                        </span>
                      </div>
                      <p className="truncate font-mono text-[10px] text-slate-400">{m.url}</p>
                      {m.last_diff_summary && (
                        <p className="mt-0.5 text-[11px] text-slate-300">{m.last_diff_summary}</p>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* Right: Delegated Task Progress & Inter-Agent Message Bus */}
          <div className="flex flex-col gap-3">
            <div className="font-mono text-xs font-semibold text-amber-200">DELEGATED TASKS &amp; VERIFICATION</div>
            <div className="flex max-h-60 flex-col gap-2 overflow-y-auto pr-1">
              {tasks.length === 0 ? (
                <p className="py-4 text-center font-mono text-xs text-slate-500">No delegated agent tasks yet.</p>
              ) : (
                tasks.map((t) => (
                  <div key={t.task_id} className="rounded-xl border border-slate-800 bg-slate-900/50 p-3">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-1.5">
                        {t.verified ? (
                          <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
                        ) : (
                          <ShieldAlert className="h-3.5 w-3.5 text-amber-400" />
                        )}
                        <span className="font-mono text-xs font-semibold text-slate-100">
                          {t.agent_name} · {t.task_id}
                        </span>
                      </div>
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-emerald-300">
                        {t.status} (try {t.attempt})
                      </span>
                    </div>
                    <p className="mt-1 text-xs text-slate-200">{t.goal}</p>
                    {t.verification_note && (
                      <p className="mt-1 font-mono text-[10px] text-slate-400">
                        Verifier: {t.verification_note}
                      </p>
                    )}
                  </div>
                ))
              )}
            </div>

            <div className="flex items-center gap-1.5 font-mono text-xs font-semibold text-cyan-200">
              <MessageSquareCode className="h-3.5 w-3.5 text-hud-cyan" />
              INTER-AGENT MESSAGE BUS
            </div>
            <div className="flex max-h-48 flex-col gap-1.5 overflow-y-auto rounded-xl border border-slate-800 bg-slate-900/40 p-3">
              {messages.length === 0 ? (
                <p className="text-center font-mono text-xs text-slate-500">No peer messages yet.</p>
              ) : (
                messages.map((m) => (
                  <div key={m.id} className="rounded bg-slate-950/60 px-2.5 py-1.5 text-[11px]">
                    <span className="font-mono text-cyan-300">{m.from_agent}</span>
                    <span className="mx-1 text-slate-500">-&gt;</span>
                    <span className="font-mono text-emerald-300">{m.to_agent}</span>
                    <p className="mt-0.5 text-slate-300">{m.message}</p>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
