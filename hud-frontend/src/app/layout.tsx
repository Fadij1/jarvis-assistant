import type { Metadata } from "next";
import type { ReactNode } from "react";

export const metadata: Metadata = {
  title: "J.A.R.V.I.S. HUD",
  description: "Personal AI Assistant 3D Holographic Overlay",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  // TODO: Wire global Tailwind styles and transparent HUD root layout
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
