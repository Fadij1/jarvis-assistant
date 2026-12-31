import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";

export const metadata: Metadata = {
  title: "J.A.R.V.I.S. // 3D Holographic HUD",
  description: "Bilingual Personal AI Assistant & Orchestrator 3D HUD",
};

/**
 * Diagrams and drawings come from the AI, which reads web pages. Without this, one could load a remote
 * image and carry private text out in its address. The HUD itself only uses local assets.
 */
const CONTENT_POLICY = [
  "img-src 'self' data: blob:",
  "media-src 'self' data: blob:",
  "font-src 'self' data:",
  "style-src 'self' 'unsafe-inline'",
  "object-src 'none'",
  "frame-src 'none'",
  "base-uri 'none'",
].join("; ");

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className="dark">
      <head>
        <meta httpEquiv="Content-Security-Policy" content={CONTENT_POLICY} />
      </head>
      <body className="bg-transparent text-slate-100 antialiased selection:bg-hud-cyan/30 selection:text-white">
        {children}
      </body>
    </html>
  );
}
