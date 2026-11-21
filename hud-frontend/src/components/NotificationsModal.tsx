"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Bell, CheckCheck, RefreshCw, X } from "lucide-react";

interface NotificationItem {
  id: string;
  title: string;
  message: string;
  category: string;
  read: boolean;
  created_at: number;
}

interface NotificationsModalProps {
  open: boolean;
  onClose: () => void;
  onUnreadChange: (count: number) => void;
}

const BACKEND_HTTP = "http://127.0.0.1:8765";

export function NotificationsModal({ open, onClose, onUnreadChange }: NotificationsModalProps) {
  const [items, setItems] = useState<NotificationItem[]>([]);
  const [loading, setLoading] = useState(false);

  const loadNotifications = useCallback(async () => {
    setLoading(true);
    try {
      const resp = await fetch(`${BACKEND_HTTP}/api/notifications`);
      if (resp.ok) {
        const data = await resp.json();
        const list = Array.isArray(data.notifications) ? data.notifications : [];
        setItems(list);
        onUnreadChange(Number(data.unread_count || 0));
      }
    } catch {
      // ignore offline backend error
    } finally {
      setLoading(false);
    }
  }, [onUnreadChange]);

  useEffect(() => {
    if (open) {
      void loadNotifications();
    }
  }, [open, loadNotifications]);

  const handleMarkAllRead = async () => {
    await fetch(`${BACKEND_HTTP}/api/notifications/read`, { method: "POST" });
    await loadNotifications();
  };

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/75 p-4 backdrop-blur-md">
      <div className="flex max-h-[82vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border border-hud-amber/40 bg-slate-950/95 shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-3.5">
          <div className="flex items-center gap-2.5">
            <Bell className="h-5 w-5 text-hud-amber" />
            <div>
              <h2 className="font-mono text-sm font-semibold tracking-wider text-amber-100">
                PROACTIVE NOTIFICATIONS CENTER
              </h2>
              <p className="font-mono text-[11px] text-slate-400">
                Deadlines, unfinished work alerts, monitor diffs &amp; routine updates
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void handleMarkAllRead()}
              className="flex items-center gap-1 rounded-lg border border-hud-amber/40 bg-amber-400/15 px-2.5 py-1 font-mono text-[11px] text-amber-200 hover:bg-amber-400/25"
            >
              <CheckCheck className="h-3.5 w-3.5" />
              MARK READ
            </button>
            <button type="button" onClick={() => void loadNotifications()} className="rounded-lg border border-slate-700 p-1.5 text-slate-300">
              <RefreshCw className={`h-4 w-4 ${loading ? "animate-spin" : ""}`} />
            </button>
            <button type="button" onClick={onClose} className="rounded-lg border border-slate-700 p-1.5 text-slate-300 hover:text-rose-200">
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="flex flex-1 flex-col gap-2 overflow-y-auto p-5">
          {items.length === 0 ? (
            <p className="py-10 text-center font-mono text-xs text-slate-500">No proactive notifications yet.</p>
          ) : (
            items.map((n) => (
              <div
                key={n.id}
                className={`rounded-xl border px-3.5 py-2.5 ${
                  n.read ? "border-slate-800 bg-slate-900/40" : "border-hud-amber/50 bg-amber-500/10"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-xs font-semibold text-amber-200">{n.title}</span>
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                    {n.category}
                  </span>
                </div>
                <p className="mt-1 text-xs text-slate-200">{n.message}</p>
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
