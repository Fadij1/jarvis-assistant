import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";

export const metadata: Metadata = {
  title: "J.A.R.V.I.S. // 3D Holographic HUD",
  description: "Bilingual Personal AI Assistant & Orchestrator 3D HUD",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className="dark">
      <body className="bg-transparent text-slate-100 antialiased selection:bg-hud-cyan/30 selection:text-white">
        {children}
      </body>
    </html>
  );
}
