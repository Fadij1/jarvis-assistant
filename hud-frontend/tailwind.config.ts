import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/hooks/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        hud: {
          bg: "#030812",
          cyan: "#00f0ff",
          blue: "#0077ff",
          amber: "#ffaa00",
          emerald: "#00ff88",
          crimson: "#ff3344",
          gold: "#ffcc33",
        },
      },
      fontFamily: {
        code: ["var(--font-code)"],
      },
      boxShadow: {
        "hud-cyan": "0 0 24px rgba(0, 240, 255, 0.28), inset 0 0 12px rgba(0, 240, 255, 0.12)",
        "hud-amber": "0 0 24px rgba(255, 170, 0, 0.28), inset 0 0 12px rgba(255, 170, 0, 0.12)",
        "hud-crimson": "0 0 28px rgba(255, 51, 68, 0.38), inset 0 0 14px rgba(255, 51, 68, 0.16)",
        "hud-emerald": "0 0 24px rgba(0, 255, 136, 0.28), inset 0 0 12px rgba(0, 255, 136, 0.12)",
      },
      animation: {
        "pulse-slow": "pulse 3.2s cubic-bezier(0.4, 0, 0.6, 1) infinite",
      },
    },
  },
  plugins: [],
};

export default config;
