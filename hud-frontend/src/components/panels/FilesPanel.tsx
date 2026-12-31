"use client";

import { useCallback, useEffect, useState } from "react";
import { ArrowLeft, FileText, Folder, Loader2, Sparkles } from "lucide-react";
import { backendJson, errorText } from "@/lib/backend";
import { fileName } from "@/lib/labels";
import { PanelMessage } from "@/components/SideRail";

interface FsEntry {
  name: string;
  path: string;
  is_dir: boolean;
  size_bytes: number;
}

interface FilesPanelProps {
  onAskJarvis: (prompt: string) => void;
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

const parentOf = (path: string) => path.replace(/[/\\][^/\\]+[/\\]?$/, "");

export function FilesPanel({ onAskJarvis }: FilesPanelProps) {
  const [roots, setRoots] = useState<string[]>([]);
  const [currentPath, setCurrentPath] = useState("");
  const [entries, setEntries] = useState<FsEntry[]>([]);
  const [selected, setSelected] = useState<FsEntry | null>(null);
  const [preview, setPreview] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const browse = useCallback(async (path: string) => {
    setLoading(true);
    setError("");
    setSelected(null);
    try {
      const data = await backendJson<{ roots?: string[]; current_path?: string; entries?: FsEntry[] }>(
        `/api/files?path=${encodeURIComponent(path)}`
      );
      setRoots(data.roots ?? []);
      setCurrentPath(data.current_path ?? "");
      setEntries(data.entries ?? []);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void browse("");
  }, [browse]);

  const openFile = async (entry: FsEntry) => {
    setSelected(entry);
    setPreview("");
    setError("");
    setLoading(true);
    try {
      const data = await backendJson<{ preview?: string; error?: string }>(
        `/api/files/preview?path=${encodeURIComponent(entry.path)}`
      );
      if (!data.preview && data.error) setError("This file type can't be previewed.");
      setPreview(data.preview || "");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setLoading(false);
    }
  };

  const atRoot = roots.includes(currentPath);

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3">
      <div className="flex flex-wrap gap-2">
        {roots.map((r) => {
          const inside = currentPath === r || currentPath.startsWith(`${r}\\`) || currentPath.startsWith(`${r}/`);
          return (
            <button
              key={r}
              type="button"
              onClick={() => void browse(r)}
              title={r}
              className={`hud-btn ${inside ? "hud-btn-primary" : ""}`}
            >
              {fileName(r)}
            </button>
          );
        })}
      </div>

      {(selected || (currentPath && !atRoot)) && (
        <button
          type="button"
          onClick={() => (selected ? setSelected(null) : void browse(parentOf(currentPath)))}
          className="flex min-w-0 items-center gap-2 self-start rounded-lg py-1 pr-2 text-sm text-cyan-100 hover:text-white"
        >
          <ArrowLeft className="h-4 w-4 shrink-0" />
          <span className="truncate">{selected ? fileName(currentPath) : fileName(parentOf(currentPath))}</span>
        </button>
      )}

      {error && <PanelMessage tone="error">{error}</PanelMessage>}

      {selected ? (
        <div className="flex min-h-0 flex-1 flex-col gap-3">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <p className="break-words text-[15px] font-semibold text-white">{selected.name}</p>
              <p className="text-xs text-slate-400">{formatSize(selected.size_bytes)}</p>
            </div>
            <button
              type="button"
              onClick={() => onAskJarvis(`Summarize this file concisely: ${selected.path}`)}
              className="hud-btn hud-btn-primary shrink-0"
            >
              <Sparkles className="h-4 w-4" />
              Summarize
            </button>
          </div>
          {loading ? (
            <Loader2 className="h-5 w-5 animate-spin text-hud-cyan" />
          ) : (
            !error && (
              <pre
                dir="auto"
                className="min-h-0 flex-1 overflow-y-auto whitespace-pre-wrap break-words rounded-xl bg-black/40 p-4 font-code text-xs leading-relaxed text-slate-200"
              >
                {preview || "This file has no readable text."}
              </pre>
            )
          )}
        </div>
      ) : (
        <ul className="min-h-0 flex-1 overflow-y-auto pr-1">
          {!loading && !error && entries.length === 0 && (
            <li>
              <PanelMessage>This folder is empty.</PanelMessage>
            </li>
          )}
          {entries.map((e) => (
            <li key={e.path}>
              <button
                type="button"
                onClick={() => void (e.is_dir ? browse(e.path) : openFile(e))}
                className="flex w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left text-sm text-slate-100 hover:bg-white/[0.07]"
              >
                {e.is_dir ? (
                  <Folder className="h-4 w-4 shrink-0 text-hud-gold" />
                ) : (
                  <FileText className="h-4 w-4 shrink-0 text-hud-cyan" />
                )}
                <span className="min-w-0 flex-1 truncate">{e.name}</span>
                {!e.is_dir && <span className="shrink-0 text-xs tabular-nums text-slate-400">{formatSize(e.size_bytes)}</span>}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
