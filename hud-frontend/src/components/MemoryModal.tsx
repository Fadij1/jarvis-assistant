"use client";

import React, { useCallback, useEffect, useState } from "react";
import {
  Brain,
  CalendarDays,
  FolderGit2,
  Plus,
  RefreshCw,
  Search,
  Trash2,
  X,
} from "lucide-react";

interface FactItem {
  key: string;
  value: string;
  category: string;
  project: string;
  updated_at: number;
}

interface DailySummaryItem {
  date: string;
  summary: string;
  highlights: string[];
  turn_count: number;
}

interface SearchHit {
  facts: Array<FactItem & { score?: number }>;
  conversations: Array<{
    id: number;
    user: string;
    assistant: string;
    source: string;
    local_time: string;
  }>;
  mode: string;
}

interface MemoryModalProps {
  open: boolean;
  onClose: () => void;
}

interface HistoryTurnItem {
  user: string;
  assistant: string;
  source: string;
  timestamp: number;
}

const BACKEND_HTTP = "http://127.0.0.1:8765";

export function MemoryModal({ open, onClose }: MemoryModalProps) {
  const [facts, setFacts] = useState<FactItem[]>([]);
  const [projects, setProjects] = useState<string[]>(["global"]);
  const [selectedProject, setSelectedProject] = useState<string>("all");
  const [dailySummary, setDailySummary] = useState<DailySummaryItem | null>(null);
  const [historyTurns, setHistoryTurns] = useState<HistoryTurnItem[]>([]);
  const [totalTurns, setTotalTurns] = useState<number>(0);

  const [searchQuery, setSearchQuery] = useState<string>("");
  const [searchResult, setSearchResult] = useState<SearchHit | null>(null);

  const [newKey, setNewKey] = useState<string>("");
  const [newValue, setNewValue] = useState<string>("");
  const [newCategory, setNewCategory] = useState<string>("preference");
  const [newProject, setNewProject] = useState<string>("global");
  const [loading, setLoading] = useState<boolean>(false);

  const loadMemory = useCallback(async () => {
    setLoading(true);
    try {
      const [resp, histResp] = await Promise.all([
        fetch(`${BACKEND_HTTP}/api/memory`),
        fetch(`${BACKEND_HTTP}/api/memory/history?limit=25`),
      ]);
      if (resp.ok) {
        const data = await resp.json();
        setFacts(Array.isArray(data.facts) ? data.facts : []);
        setProjects(Array.isArray(data.projects) ? data.projects : ["global"]);
        setDailySummary(data.today_summary || null);
        setTotalTurns(Number(data.total_turns || 0));
      }
      if (histResp.ok) {
        const hdata = await histResp.json();
        setHistoryTurns(Array.isArray(hdata.turns) ? hdata.turns : []);
      }
    } catch {
      // ignore offline backend error
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open) {
      void loadMemory();
    }
  }, [open, loadMemory]);

  const handleSaveFact = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newKey.trim() || !newValue.trim()) return;
    await fetch(`${BACKEND_HTTP}/api/memory/facts`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        key: newKey.trim(),
        value: newValue.trim(),
        category: newCategory.trim() || "general",
        project: newProject.trim() || "global",
      }),
    });
    setNewKey("");
    setNewValue("");
    await loadMemory();
  };

  const handleDeleteFact = async (key: string) => {
    await fetch(`${BACKEND_HTTP}/api/memory/facts/${encodeURIComponent(key)}`, {
      method: "DELETE",
    });
    await loadMemory();
  };

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!searchQuery.trim()) {
      setSearchResult(null);
      return;
    }
    const resp = await fetch(
      `${BACKEND_HTTP}/api/memory/search?q=${encodeURIComponent(searchQuery.trim())}&project=${encodeURIComponent(selectedProject)}`
    );
    if (resp.ok) {
      setSearchResult(await resp.json());
    }
  };

  const handleGenerateDailySummary = async () => {
    setLoading(true);
    try {
      const resp = await fetch(`${BACKEND_HTTP}/api/memory/daily-summary`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({}),
      });
      if (resp.ok) {
        setDailySummary(await resp.json());
      }
    } finally {
      setLoading(false);
    }
  };

  if (!open) return null;

  const visibleFacts =
    selectedProject === "all"
      ? facts
      : facts.filter((f) => (f.project || "global") === selectedProject);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-md">
      <div className="flex max-h-[88vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl border border-hud-cyan/40 bg-slate-950/95 shadow-2xl shadow-cyan-950/50">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
          <div className="flex items-center gap-2.5">
            <Brain className="h-5 w-5 text-hud-cyan" />
            <div>
              <h2 className="font-mono text-sm font-semibold tracking-wider text-cyan-100">
                PERSONAL MEMORY & ACTIVITY VAULT
              </h2>
              <p className="font-mono text-[11px] text-slate-400">
                {facts.length} long-term fact(s) · {totalTurns} stored turn(s) · {projects.length} scope(s)
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void loadMemory()}
              className="rounded-lg border border-slate-700 p-1.5 text-slate-300 hover:border-hud-cyan/50 hover:text-cyan-200"
              title="Refresh Memory"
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
          {/* Left column: Facts editor & project filter */}
          <div className="flex flex-col gap-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 font-mono text-xs text-slate-300">
                <FolderGit2 className="h-3.5 w-3.5 text-hud-cyan" />
                PROJECT SCOPE:
              </div>
              <select
                value={selectedProject}
                onChange={(e) => setSelectedProject(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1 font-mono text-xs text-slate-200 focus:border-hud-cyan focus:outline-none"
              >
                <option value="all">all scopes</option>
                {projects.map((proj) => (
                  <option key={proj} value={proj}>
                    {proj}
                  </option>
                ))}
              </select>
            </div>

            <form onSubmit={handleSaveFact} className="grid grid-cols-2 gap-2 rounded-xl border border-slate-800 bg-slate-900/60 p-3">
              <input
                type="text"
                value={newKey}
                onChange={(e) => setNewKey(e.target.value)}
                placeholder="Key (e.g. preferred_ide)"
                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100 placeholder-slate-500 focus:border-hud-cyan focus:outline-none"
              />
              <input
                type="text"
                value={newProject}
                onChange={(e) => setNewProject(e.target.value)}
                placeholder="Project (global / StudyPlanner)"
                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-100 placeholder-slate-500 focus:border-hud-cyan focus:outline-none"
              />
              <input
                type="text"
                value={newValue}
                onChange={(e) => setNewValue(e.target.value)}
                placeholder="Fact / preference / deadline value..."
                className="col-span-2 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:border-hud-cyan focus:outline-none"
              />
              <select
                value={newCategory}
                onChange={(e) => setNewCategory(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-xs text-slate-200"
              >
                <option value="preference">preference</option>
                <option value="profile">profile</option>
                <option value="workspace">workspace</option>
                <option value="reminder">reminder</option>
                <option value="general">general</option>
              </select>
              <button
                type="submit"
                className="flex items-center justify-center gap-1 rounded-lg bg-hud-cyan/20 px-3 py-1.5 font-mono text-xs font-medium text-cyan-200 ring-1 ring-hud-cyan/40 hover:bg-hud-cyan/30"
              >
                <Plus className="h-3.5 w-3.5" />
                SAVE MEMORY
              </button>
            </form>

            <div className="flex max-h-72 flex-col gap-1.5 overflow-y-auto pr-1">
              {visibleFacts.length === 0 ? (
                <p className="py-6 text-center font-mono text-xs text-slate-500">
                  No facts stored for this project scope yet.
                </p>
              ) : (
                visibleFacts.map((fact) => (
                  <div
                    key={fact.key}
                    className="flex items-start justify-between gap-2 rounded-xl border border-slate-800/80 bg-slate-900/40 px-3 py-2"
                  >
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-mono text-xs font-semibold text-cyan-300">{fact.key}</span>
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                          {fact.project || "global"}
                        </span>
                        <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-amber-300/80">
                          {fact.category}
                        </span>
                      </div>
                      <p className="mt-0.5 break-words text-xs text-slate-200">{fact.value}</p>
                    </div>
                    <button
                      type="button"
                      onClick={() => void handleDeleteFact(fact.key)}
                      className="shrink-0 rounded p-1 text-slate-500 hover:bg-rose-500/15 hover:text-rose-300"
                      title={`Delete ${fact.key}`}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))
              )}
            </div>
          </div>

          {/* Right column: Semantic + History Search & Daily Summary */}
          <div className="flex flex-col gap-3">
            <form onSubmit={handleSearch} className="flex gap-2">
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Semantic & conversation history search..."
                className="flex-1 rounded-xl border border-slate-700 bg-slate-900/70 px-3 py-1.5 text-xs text-slate-100 placeholder-slate-500 focus:border-hud-cyan focus:outline-none"
              />
              <button
                type="submit"
                className="flex items-center gap-1 rounded-xl border border-hud-cyan/40 bg-hud-cyan/15 px-3 py-1.5 font-mono text-xs text-cyan-200 hover:bg-hud-cyan/25"
              >
                <Search className="h-3.5 w-3.5" />
                SEARCH
              </button>
            </form>

            {searchResult && (
              <div className="flex max-h-44 flex-col gap-2 overflow-y-auto rounded-xl border border-hud-cyan/30 bg-slate-900/60 p-3">
                <div className="font-mono text-[10px] uppercase tracking-wider text-cyan-300">
                  Mode: {searchResult.mode} · {searchResult.facts.length} fact(s), {searchResult.conversations.length} turn(s)
                </div>
                {searchResult.facts.map((f) => (
                  <div key={`sf-${f.key}`} className="rounded bg-slate-950/60 px-2 py-1 text-xs text-slate-200">
                    <span className="font-mono text-cyan-300">{f.key}</span>: {f.value}
                  </div>
                ))}
                {searchResult.conversations.map((c) => (
                  <div key={`sc-${c.id}`} className="rounded bg-slate-950/60 px-2 py-1.5 text-[11px] text-slate-300">
                    <div className="font-mono text-[10px] text-slate-500">
                      {c.local_time} · {c.source}
                    </div>
                    <div className="text-slate-200">You: {c.user}</div>
                    <div className="text-slate-400">JARVIS: {c.assistant}</div>
                  </div>
                ))}
              </div>
            )}

            <div className="flex flex-1 flex-col gap-2 rounded-xl border border-slate-800 bg-slate-900/50 p-3.5">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-1.5 font-mono text-xs font-semibold text-amber-200">
                  <CalendarDays className="h-4 w-4 text-amber-300" />
                  DAILY ACTIVITY SUMMARY
                </div>
                <button
                  type="button"
                  onClick={() => void handleGenerateDailySummary()}
                  className="rounded-lg border border-amber-400/40 bg-amber-400/15 px-2.5 py-1 font-mono text-[11px] text-amber-200 hover:bg-amber-400/25"
                >
                  SUMMARIZE TODAY
                </button>
              </div>
              {dailySummary ? (
                <div className="flex flex-col gap-1.5 text-xs text-slate-200">
                  <div className="font-mono text-[11px] text-slate-400">
                    {dailySummary.date} · {dailySummary.turn_count} turn(s)
                  </div>
                  <p className="whitespace-pre-wrap leading-relaxed text-slate-200">{dailySummary.summary}</p>
                </div>
              ) : (
                <p className="text-xs text-slate-500">
                  Click SUMMARIZE TODAY to generate today&apos;s assistant &amp; project activity digest.
                </p>
              )}
            </div>

            {/* Visual Memory Cluster Breakdown */}
            <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3">
              <div className="mb-2 font-mono text-[11px] font-semibold text-cyan-200">
                MEMORY VISUALIZATION BY PROJECT SCOPE
              </div>
              <div className="flex flex-col gap-1.5">
                {projects.map((proj) => {
                  const cnt = facts.filter((f) => (f.project || "global") === proj).length;
                  const pct = facts.length > 0 ? Math.round((cnt / facts.length) * 100) : 0;
                  return (
                    <div key={`viz-${proj}`} className="text-[11px]">
                      <div className="flex justify-between font-mono text-slate-300">
                        <span>{proj}</span>
                        <span>{cnt} ({pct}%)</span>
                      </div>
                      <div className="mt-0.5 h-1.5 w-full overflow-hidden rounded-full bg-slate-800">
                        <div className="h-full bg-hud-cyan" style={{ width: `${pct}%` }} />
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            {/* Chronological Conversation History */}
            <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-3">
              <div className="mb-2 font-mono text-[11px] font-semibold text-emerald-200">
                RECENT CONVERSATION HISTORY ({historyTurns.length})
              </div>
              <div className="flex max-h-36 flex-col gap-1.5 overflow-y-auto">
                {historyTurns.length === 0 ? (
                  <p className="font-mono text-[11px] text-slate-500">No recorded conversation turns yet.</p>
                ) : (
                  historyTurns
                    .slice()
                    .reverse()
                    .map((t, idx) => (
                      <div key={`hist-${idx}`} className="rounded bg-slate-950/60 px-2 py-1 text-[11px]">
                        <div className="font-mono text-[10px] text-slate-500">{t.source}</div>
                        <div className="text-slate-200">You: {t.user}</div>
                        <div className="text-slate-400">JARVIS: {t.assistant}</div>
                      </div>
                    ))
                )}
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
