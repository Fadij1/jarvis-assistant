"use client";

import React, { useCallback, useEffect, useState } from "react";
import { FileText, FolderOpen, RefreshCw, Sparkles, X } from "lucide-react";

interface FsEntry {
  name: string;
  path: string;
  is_dir: boolean;
  size_bytes: number;
}

interface FileExplorerModalProps {
  open: boolean;
  onClose: () => void;
  onAskJarvis: (prompt: string) => void;
}

const BACKEND_HTTP = "http://127.0.0.1:8765";

export function FileExplorerModal({ open, onClose, onAskJarvis }: FileExplorerModalProps) {
  const [roots, setRoots] = useState<string[]>([]);
  const [currentPath, setCurrentPath] = useState<string>("");
  const [entries, setEntries] = useState<FsEntry[]>([]);
  const [previewText, setPreviewText] = useState<string>("");
  const [previewName, setPreviewName] = useState<string>("");
  const [loading, setLoading] = useState(false);

  const browse = useCallback(async (targetPath: string = "") => {
    setLoading(true);
    try {
      const resp = await fetch(`${BACKEND_HTTP}/api/files?path=${encodeURIComponent(targetPath)}`);
      if (resp.ok) {
        const data = await resp.json();
        setRoots(Array.isArray(data.roots) ? data.roots : []);
        setCurrentPath(String(data.current_path || ""));
        setEntries(Array.isArray(data.entries) ? data.entries : []);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (open) {
      void browse("");
    }
  }, [open, browse]);

  const handleInspect = async (entry: FsEntry) => {
    if (entry.is_dir) {
      await browse(entry.path);
      return;
    }
    setPreviewName(entry.name);
    setPreviewText("Loading preview...");
    const resp = await fetch(`${BACKEND_HTTP}/api/files/preview?path=${encodeURIComponent(entry.path)}`);
    if (resp.ok) {
      const data = await resp.json();
      setPreviewText(String(data.preview || data.error || "(empty file)"));
    }
  };

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-md">
      <div className="flex max-h-[88vh] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-hud-cyan/40 bg-slate-950/95 shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
          <div className="flex items-center gap-2.5">
            <FolderOpen className="h-5 w-5 text-hud-cyan" />
            <div>
              <h2 className="font-mono text-sm font-semibold tracking-wider text-cyan-100">
                LAPTOP FILE EXPLORER &amp; DOCUMENT INSPECTOR
              </h2>
              <p className="max-w-xl truncate font-mono text-[11px] text-slate-400">{currentPath}</p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void browse(currentPath)}
              className="rounded-lg border border-slate-700 p-1.5 text-slate-300 hover:border-hud-cyan/50"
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

        <div className="flex flex-wrap gap-1.5 border-b border-slate-800/80 bg-slate-900/50 px-5 py-2">
          {roots.map((r) => (
            <button
              key={r}
              type="button"
              onClick={() => void browse(r)}
              className={`rounded-lg border px-2.5 py-1 font-mono text-[11px] transition ${
                currentPath === r
                  ? "border-hud-cyan/60 bg-hud-cyan/20 text-cyan-200"
                  : "border-slate-700 bg-slate-950/60 text-slate-300 hover:border-hud-cyan/40"
              }`}
            >
              {r.split(/[/\\]/).pop() || r}
            </button>
          ))}
        </div>

        <div className="grid flex-1 gap-4 overflow-y-auto p-5 md:grid-cols-2">
          <div className="flex max-h-[60vh] flex-col gap-1 overflow-y-auto rounded-xl border border-slate-800 bg-slate-900/40 p-2">
            {entries.map((e) => (
              <div key={e.path} className="flex items-center justify-between gap-2 rounded-lg px-2.5 py-1.5 hover:bg-slate-800/60">
                <button
                  type="button"
                  onClick={() => void handleInspect(e)}
                  className="flex min-w-0 flex-1 items-center gap-2 text-left text-xs text-slate-200"
                >
                  {e.is_dir ? (
                    <FolderOpen className="h-3.5 w-3.5 shrink-0 text-amber-300" />
                  ) : (
                    <FileText className="h-3.5 w-3.5 shrink-0 text-hud-cyan" />
                  )}
                  <span className="truncate">{e.name}</span>
                </button>
                {!e.is_dir && (
                  <button
                    type="button"
                    onClick={() => {
                      onAskJarvis(`Summarize this file concisely: ${e.path}`);
                      onClose();
                    }}
                    className="flex shrink-0 items-center gap-1 rounded border border-hud-cyan/40 bg-hud-cyan/10 px-2 py-0.5 font-mono text-[10px] text-cyan-200 hover:bg-hud-cyan/20"
                  >
                    <Sparkles className="h-3 w-3" />
                    SUMMARIZE
                  </button>
                )}
              </div>
            ))}
          </div>

          <div className="flex max-h-[60vh] flex-col gap-2 rounded-xl border border-slate-800 bg-slate-900/40 p-3.5">
            <div className="font-mono text-xs font-semibold text-cyan-200">
              {previewName ? `PREVIEW: ${previewName}` : "SELECT A FILE TO PREVIEW (PDF / DOCX / PPTX / XLSX / CODE)"}
            </div>
            <pre className="flex-1 overflow-y-auto whitespace-pre-wrap font-mono text-[11px] leading-relaxed text-slate-300">
              {previewText || "Click any folder to open it or any file to extract its readable preview."}
            </pre>
          </div>
        </div>
      </div>
    </div>
  );
}
