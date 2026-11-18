"use client";

import { useEffect, useId, useState } from "react";
import DOMPurify from "dompurify";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  PolarAngleAxis,
  PolarGrid,
  Radar,
  RadarChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { Code2, BarChart3, GitBranch, Sparkles, X } from "lucide-react";
import type { VisualCanvasPayload } from "@/hooks/useJarvisSocket";

export interface VisualCanvasProps {
  canvas: VisualCanvasPayload;
  open: boolean;
  onClose: () => void;
}

/**
 * Dynamic Visual Explanation Canvas rendering Mermaid.js diagrams, Recharts charts,
 * DOMPurify-sanitized SVG animations, and syntax-colored code diffs.
 */
export function VisualCanvas({ canvas, open, onClose }: VisualCanvasProps) {
  const mermaidUid = useId().replace(/:/g, "");
  const [mermaidSvg, setMermaidSvg] = useState<string>("");
  const [mermaidError, setMermaidError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    if (!open || canvas.mode !== "MERMAID" || !canvas.mermaid_code) {
      setMermaidSvg("");
      setMermaidError(null);
      return;
    }

    const renderDiagram = async () => {
      try {
        const mermaid = (await import("mermaid")).default;
        mermaid.initialize({
          startOnLoad: false,
          theme: "dark",
          securityLevel: "loose",
          themeVariables: {
            primaryColor: "#082038",
            primaryTextColor: "#e2f8ff",
            primaryBorderColor: "#00f0ff",
            lineColor: "#00f0ff",
            secondaryColor: "#0d2b45",
            tertiaryColor: "#051324",
          },
        });
        const id = `jarvis-mermaid-${mermaidUid}-${Date.now()}`;
        const { svg } = await mermaid.render(id, canvas.mermaid_code!.trim());
        if (!cancelled) {
          setMermaidSvg(svg);
          setMermaidError(null);
        }
      } catch (err) {
        if (!cancelled) {
          setMermaidError(err instanceof Error ? err.message : "Mermaid diagram syntax error");
        }
      }
    };

    void renderDiagram();
    return () => {
      cancelled = true;
    };
  }, [open, canvas.mode, canvas.mermaid_code, mermaidUid]);

  if (!open || canvas.mode === "NONE") {
    return null;
  }

  const chartData = canvas.chart_data;
  const seriesList = chartData?.series?.length
    ? chartData.series
    : [{ key: "value", color: "#00f0ff" }];

  return (
    <aside className="pointer-events-auto w-[540px] max-w-[92vw] h-[720px] max-h-[78vh] flex flex-col rounded-2xl border border-hud-cyan/40 bg-[#040d1a]/90 backdrop-blur-2xl shadow-hud-cyan overflow-hidden transition-all duration-300">
      {/* Header */}
      <div className="flex items-center justify-between border-b border-hud-cyan/25 px-5 py-3.5 bg-hud-cyan/5">
        <div className="flex items-center gap-2.5">
          {canvas.mode === "MERMAID" && <GitBranch className="h-4 w-4 text-hud-cyan" />}
          {canvas.mode === "RECHARTS" && <BarChart3 className="h-4 w-4 text-hud-cyan" />}
          {canvas.mode === "SVG_ANIMATION" && <Sparkles className="h-4 w-4 text-hud-cyan" />}
          {canvas.mode === "CODE_DIFF" && <Code2 className="h-4 w-4 text-hud-cyan" />}
          <div>
            <span className="block font-mono text-[10px] uppercase tracking-widest text-hud-cyan/80">
              HOLOGRAPHIC CANVAS // {canvas.mode}
            </span>
            <h3 className="text-sm font-semibold text-slate-100">
              {canvas.title || "Visual Telemetry & Architecture"}
            </h3>
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="rounded-lg border border-hud-cyan/25 p-1.5 text-slate-300 hover:bg-hud-cyan/15 hover:text-white transition"
          title="Close Visual Canvas"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {/* Body */}
      <div className="flex-1 overflow-auto p-5">
        {canvas.mode === "MERMAID" && (
          <div className="flex h-full flex-col items-center justify-center">
            {mermaidError ? (
              <pre className="w-full rounded-xl border border-amber-500/30 bg-amber-950/20 p-4 font-mono text-xs text-amber-200 whitespace-pre-wrap">
                {canvas.mermaid_code}
              </pre>
            ) : mermaidSvg ? (
              <div
                className="w-full overflow-auto flex items-center justify-center [&_svg]:max-w-full [&_svg]:h-auto"
                dangerouslySetInnerHTML={{ __html: mermaidSvg }}
              />
            ) : (
              <p className="font-mono text-xs text-hud-cyan animate-pulse">
                Rendering holographic Mermaid topology...
              </p>
            )}
          </div>
        )}

        {canvas.mode === "RECHARTS" && chartData && (
          <div className="h-full w-full min-h-[360px]">
            <ResponsiveContainer width="100%" height="100%">
              {chartData.type === "bar" ? (
                <BarChart data={chartData.data}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(0,240,255,0.12)" />
                  <XAxis dataKey={chartData.x_key || "name"} stroke="#7dd3fc" fontSize={12} />
                  <YAxis stroke="#7dd3fc" fontSize={12} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "#041022",
                      borderColor: "rgba(0,240,255,0.4)",
                      borderRadius: "10px",
                    }}
                  />
                  {seriesList.map((s) => (
                    <Bar key={s.key} dataKey={s.key} fill={s.color || "#00f0ff"} radius={[4, 4, 0, 0]} />
                  ))}
                </BarChart>
              ) : chartData.type === "line" ? (
                <LineChart data={chartData.data}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(0,240,255,0.12)" />
                  <XAxis dataKey={chartData.x_key || "name"} stroke="#7dd3fc" fontSize={12} />
                  <YAxis stroke="#7dd3fc" fontSize={12} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "#041022",
                      borderColor: "rgba(0,240,255,0.4)",
                      borderRadius: "10px",
                    }}
                  />
                  {seriesList.map((s) => (
                    <Line
                      key={s.key}
                      type="monotone"
                      dataKey={s.key}
                      stroke={s.color || "#00f0ff"}
                      strokeWidth={2.5}
                      dot={{ fill: s.color || "#00f0ff", r: 4 }}
                    />
                  ))}
                </LineChart>
              ) : chartData.type === "radar" ? (
                <RadarChart data={chartData.data}>
                  <PolarGrid stroke="rgba(0,240,255,0.2)" />
                  <PolarAngleAxis dataKey={chartData.x_key || "name"} stroke="#7dd3fc" fontSize={12} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "#041022",
                      borderColor: "rgba(0,240,255,0.4)",
                      borderRadius: "10px",
                    }}
                  />
                  {seriesList.map((s) => (
                    <Radar
                      key={s.key}
                      name={s.key}
                      dataKey={s.key}
                      stroke={s.color || "#00f0ff"}
                      fill={s.color || "#00f0ff"}
                      fillOpacity={0.35}
                    />
                  ))}
                </RadarChart>
              ) : (
                <AreaChart data={chartData.data}>
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(0,240,255,0.12)" />
                  <XAxis dataKey={chartData.x_key || "name"} stroke="#7dd3fc" fontSize={12} />
                  <YAxis stroke="#7dd3fc" fontSize={12} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "#041022",
                      borderColor: "rgba(0,240,255,0.4)",
                      borderRadius: "10px",
                    }}
                  />
                  {seriesList.map((s) => (
                    <Area
                      key={s.key}
                      type="monotone"
                      dataKey={s.key}
                      stroke={s.color || "#00f0ff"}
                      fill={s.color || "#00f0ff"}
                      fillOpacity={0.25}
                    />
                  ))}
                </AreaChart>
              )}
            </ResponsiveContainer>
          </div>
        )}

        {canvas.mode === "SVG_ANIMATION" && canvas.svg_markup && (
          <div
            className="flex h-full w-full items-center justify-center [&_svg]:max-w-full [&_svg]:max-h-full"
            dangerouslySetInnerHTML={{
              __html: DOMPurify.sanitize(canvas.svg_markup, {
                USE_PROFILES: { svg: true, svgFilters: true },
              }),
            }}
          />
        )}

        {canvas.mode === "CODE_DIFF" && canvas.code_diff && (
          <div className="rounded-xl border border-hud-cyan/25 bg-[#020813] p-4 font-mono text-xs leading-relaxed overflow-x-auto">
            {canvas.code_diff.split("\n").map((line, i) => {
              let lineClass = "text-slate-300";
              if (line.startsWith("+") && !line.startsWith("+++")) {
                lineClass = "bg-emerald-500/15 text-emerald-300";
              } else if (line.startsWith("-") && !line.startsWith("---")) {
                lineClass = "bg-rose-500/15 text-rose-300";
              } else if (line.startsWith("@@")) {
                lineClass = "text-hud-cyan font-semibold";
              }
              return (
                <div key={i} className={`px-2 py-0.5 whitespace-pre ${lineClass}`}>
                  {line}
                </div>
              );
            })}
          </div>
        )}
      </div>
    </aside>
  );
}
