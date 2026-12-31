"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { Plus, Search, Trash2, X } from "lucide-react";
import { backendJson, errorText, postJson } from "@/lib/backend";
import { PanelMessage, Tabs } from "@/components/SideRail";

interface FactItem {
  key: string;
  value: string;
  category: string;
  project: string;
}

interface DailySummary {
  date: string;
  summary: string;
  turn_count: number;
}

interface HistoryTurn {
  user: string;
  assistant: string;
  source: string;
  timestamp: number;
}

interface SearchHit {
  facts: FactItem[];
  conversations: { id: number; user: string; assistant: string; local_time: string }[];
}

type MemoryTab = "facts" | "history" | "today";

const TABS: { id: MemoryTab; label: string }[] = [
  { id: "facts", label: "Facts" },
  { id: "history", label: "Conversations" },
  { id: "today", label: "Today" },
];
const CATEGORIES = ["preference", "profile", "workspace", "reminder", "general"];

const readable = (key: string) => key.replace(/_/g, " ");
/** Two projects can each have a fact with the same name, so the name alone doesn't identify it. */
const factId = (fact: FactItem) => `${fact.project || "global"}/${fact.key}`;

function Exchange({ when, user, assistant }: { when: string; user: string; assistant: string }) {
  return (
    <li className="hud-row px-3 py-2.5 text-[13px]">
      <p className="text-xs text-slate-400">{when}</p>
      <p dir="auto" className="mt-1 text-white">
        {user}
      </p>
      <p dir="auto" className="mt-1 text-cyan-100/80">
        {assistant}
      </p>
    </li>
  );
}

export function MemoryPanel() {
  const [tab, setTab] = useState<MemoryTab>("facts");
  const [facts, setFacts] = useState<FactItem[]>([]);
  const [projects, setProjects] = useState<string[]>(["global"]);
  const [scope, setScope] = useState("all");
  const [daily, setDaily] = useState<DailySummary | null>(null);
  const [history, setHistory] = useState<HistoryTurn[]>([]);
  const [totalTurns, setTotalTurns] = useState(0);

  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<SearchHit | null>(null);

  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState({ key: "", value: "", category: "preference", project: "global" });
  const [confirmKey, setConfirmKey] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  /** Run one backend action, showing its failure in the panel. */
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

  const load = useCallback(async () => {
    const [mem, hist] = await Promise.all([
      backendJson<{ facts?: FactItem[]; projects?: string[]; today_summary?: DailySummary | null; total_turns?: number }>(
        "/api/memory"
      ),
      backendJson<{ turns?: HistoryTurn[] }>("/api/memory/history?limit=25"),
    ]);
    setFacts(mem.facts ?? []);
    setProjects(mem.projects ?? ["global"]);
    setDaily(mem.today_summary ?? null);
    setTotalTurns(mem.total_turns ?? 0);
    setHistory([...(hist.turns ?? [])].reverse());
  }, []);

  useEffect(() => {
    void run(load);
  }, [run, load]);

  const search = (ev: FormEvent) => {
    ev.preventDefault();
    const q = query.trim();
    if (!q) {
      setHits(null);
      return;
    }
    void run(async () => {
      setHits(await backendJson<SearchHit>(`/api/memory/search?q=${encodeURIComponent(q)}&project=${encodeURIComponent(scope)}`));
    });
  };

  const saveFact = (ev: FormEvent) => {
    ev.preventDefault();
    if (!draft.key.trim() || !draft.value.trim()) return;
    void run(async () => {
      const res = await postJson<{ status: string }>("/api/memory/facts", {
        ...draft,
        project: draft.project.trim() || "global",
      });
      if (res.status !== "ok") throw new Error("That fact wasn't saved. Use letters or numbers in the name, then try again.");
      setDraft((d) => ({ ...d, key: "", value: "" }));
      setAdding(false);
      await load();
    });
  };

  const deleteFact = (fact: FactItem) => {
    if (confirmKey !== factId(fact)) {
      setConfirmKey(factId(fact));
      return;
    }
    setConfirmKey(null);
    void run(async () => {
      await backendJson(`/api/memory/facts/${encodeURIComponent(fact.key)}?project=${encodeURIComponent(fact.project || "global")}`, {
        method: "DELETE",
      });
      await load();
    });
  };

  const summarizeToday = () =>
    void run(async () => setDaily(await postJson<DailySummary>("/api/memory/daily-summary", {})));

  const visibleFacts = scope === "all" ? facts : facts.filter((f) => (f.project || "global") === scope);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <form onSubmit={search} className="relative mb-3">
        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
        <input
          type="text"
          dir="auto"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            if (!e.target.value) setHits(null);
          }}
          aria-label="Search memory"
          placeholder="Search facts and past conversations"
          className="hud-input !pl-9 !pr-9"
        />
        {hits && (
          <button
            type="button"
            aria-label="Clear search"
            onClick={() => {
              setQuery("");
              setHits(null);
            }}
            className="absolute right-1 top-1/2 flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-lg text-slate-300 hover:bg-white/10"
          >
            <X className="h-4 w-4" />
          </button>
        )}
      </form>

      {error && (
        <div className="mb-3">
          <PanelMessage tone="error">{error}</PanelMessage>
        </div>
      )}

      {hits ? (
        <div className="min-h-0 flex-1 space-y-2 overflow-y-auto pr-1">
          {hits.facts.length + hits.conversations.length === 0 && (
            <PanelMessage>Nothing found for &ldquo;{query}&rdquo;. Try fewer or different words.</PanelMessage>
          )}
          {hits.facts.map((f) => (
            <div key={factId(f)} className="hud-row px-3 py-2.5 text-[13px]">
              <p className="text-slate-300">
                {readable(f.key)}
                {f.project && f.project !== "global" ? ` (${f.project})` : ""}
              </p>
              <p dir="auto" className="text-white">
                {f.value}
              </p>
            </div>
          ))}
          <ul className="space-y-2">
            {hits.conversations.map((c) => (
              <Exchange key={c.id} when={c.local_time} user={c.user} assistant={c.assistant} />
            ))}
          </ul>
        </div>
      ) : (
        <>
          <Tabs tabs={TABS} active={tab} onChange={setTab} />

          {tab === "facts" && (
            <div className="flex min-h-0 flex-1 flex-col gap-3">
              <div className="flex items-center justify-between gap-2">
                <select
                  value={scope}
                  onChange={(e) => setScope(e.target.value)}
                  aria-label="Show facts for"
                  className="hud-input !w-auto max-w-[220px]"
                >
                  <option value="all">Everything ({facts.length})</option>
                  {projects.map((p) => (
                    <option key={p} value={p}>
                      {p === "global" ? "General" : p} ({facts.filter((f) => (f.project || "global") === p).length})
                    </option>
                  ))}
                </select>
                <button type="button" onClick={() => setAdding((v) => !v)} aria-expanded={adding} className="hud-btn">
                  {adding ? <X className="h-4 w-4" /> : <Plus className="h-4 w-4" />}
                  {adding ? "Cancel" : "Add a fact"}
                </button>
              </div>

              {adding && (
                <form onSubmit={saveFact} className="hud-row grid grid-cols-2 gap-2 p-3">
                  <input
                    type="text"
                    autoFocus
                    value={draft.key}
                    onChange={(e) => setDraft({ ...draft, key: e.target.value })}
                    aria-label="Name"
                    placeholder="Name, e.g. favourite editor"
                    className="hud-input col-span-2"
                  />
                  <input
                    type="text"
                    dir="auto"
                    value={draft.value}
                    onChange={(e) => setDraft({ ...draft, value: e.target.value })}
                    aria-label="What to remember"
                    placeholder="What to remember, e.g. VS Code"
                    className="hud-input col-span-2"
                  />
                  <select
                    value={draft.category}
                    onChange={(e) => setDraft({ ...draft, category: e.target.value })}
                    aria-label="Type"
                    className="hud-input"
                  >
                    {CATEGORIES.map((c) => (
                      <option key={c} value={c}>
                        {c.charAt(0).toUpperCase() + c.slice(1)}
                      </option>
                    ))}
                  </select>
                  <input
                    type="text"
                    list="memory-projects"
                    value={draft.project}
                    onChange={(e) => setDraft({ ...draft, project: e.target.value })}
                    aria-label="Project"
                    placeholder="Project"
                    className="hud-input"
                  />
                  <datalist id="memory-projects">
                    {projects.map((p) => (
                      <option key={p} value={p} />
                    ))}
                  </datalist>
                  <button
                    type="submit"
                    disabled={busy || !draft.key.trim() || !draft.value.trim()}
                    className="hud-btn hud-btn-primary col-span-2"
                  >
                    Save fact
                  </button>
                </form>
              )}

              <ul className="min-h-0 flex-1 space-y-2 overflow-y-auto pr-1">
                {visibleFacts.length === 0 && !busy && !error && (
                  <li>
                    <PanelMessage>Nothing saved yet. Tell JARVIS &ldquo;Remember that…&rdquo; or add a fact here.</PanelMessage>
                  </li>
                )}
                {visibleFacts.map((f) => (
                  <li key={factId(f)} className="hud-row flex items-start gap-2 py-2.5 pl-3 pr-1.5">
                    <div className="min-w-0 flex-1">
                      <p className="text-xs text-slate-400">
                        {readable(f.key)}
                        {f.project && f.project !== "global" ? ` (${f.project})` : ""}
                      </p>
                      <p dir="auto" className="mt-0.5 break-words text-[13px] text-white">
                        {f.value}
                      </p>
                    </div>
                    {confirmKey === factId(f) ? (
                      <button
                        type="button"
                        autoFocus
                        onClick={() => deleteFact(f)}
                        onBlur={() => setConfirmKey(null)}
                        className="hud-btn !border-rose-400/70 !text-rose-100"
                      >
                        Delete
                      </button>
                    ) : (
                      <button type="button" onClick={() => deleteFact(f)} aria-label={`Delete ${readable(f.key)}`} className="hud-icon-btn">
                        <Trash2 className="h-4 w-4" />
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {tab === "history" && (
            <ul className="min-h-0 flex-1 space-y-2 overflow-y-auto pr-1">
              {history.length === 0 && !busy && !error && (
                <li>
                  <PanelMessage>No conversations yet. They&apos;ll be kept here once you start talking.</PanelMessage>
                </li>
              )}
              {history.map((t) => (
                <Exchange
                  key={`${t.timestamp}-${t.user.slice(0, 20)}`}
                  when={new Date(t.timestamp * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}
                  user={t.user}
                  assistant={t.assistant}
                />
              ))}
              {totalTurns > history.length && (
                <li className="py-1 text-center text-xs text-slate-400">
                  Showing the latest {history.length} of {totalTurns}. Use search to find older ones.
                </li>
              )}
            </ul>
          )}

          {tab === "today" && (
            <div className="flex min-h-0 flex-1 flex-col gap-3">
              <div className="min-h-0 overflow-y-auto pr-1">
                {daily ? (
                  <>
                    <p className="text-xs text-slate-400">
                      {daily.turn_count} {daily.turn_count === 1 ? "exchange" : "exchanges"} on {daily.date}
                    </p>
                    <p dir="auto" className="mt-2 whitespace-pre-wrap text-sm leading-relaxed text-slate-100">
                      {daily.summary}
                    </p>
                  </>
                ) : (
                  <PanelMessage>No summary for today yet.</PanelMessage>
                )}
              </div>
              <button type="button" onClick={summarizeToday} disabled={busy} className="hud-btn hud-btn-primary self-start">
                {busy ? "Summarizing" : daily ? "Update summary" : "Summarize today"}
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
