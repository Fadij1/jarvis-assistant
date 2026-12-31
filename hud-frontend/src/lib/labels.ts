import type { AssistantState } from "@/hooks/useJarvisSocket";

export type HudState = AssistantState | "OFFLINE";

/** One accent per state. The page sets it as --accent, so the core, ring and glass change together. */
export const STATE_ACCENT: Record<HudState, string> = {
  IDLE: "#00f0ff",
  LISTENING: "#3d9bff",
  THINKING: "#ffaa00",
  EXECUTING_TOOL: "#00ff88",
  PRE_EXECUTION_CONFIRM: "#ff3344",
  SPEAKING: "#00f0ff",
  OFFLINE: "#6f8397",
};

const TOOL_LABELS: Record<string, string> = {
  system_open_app: "Opening an app",
  system_open_url: "Opening a website",
  system_open_path: "Opening a folder",
  system_browser_search_and_capture: "Searching in your browser",
  system_list_running_apps: "Checking what's running",
  system_list_windows: "Checking open windows",
  system_window_action: "Arranging windows",
  system_close_app: "Closing an app",
  system_click_ui_element: "Clicking on the screen",
  system_mouse_action: "Using the mouse",
  system_keyboard_action: "Using the keyboard",
  system_get_stats: "Reading system stats",
  system_analyze_screen: "Looking at your screen",
  system_take_screenshot: "Taking a screenshot",
  system_send_telegram_image: "Sending an image to Telegram",
  system_set_reminder: "Setting a reminder",
  system_get_weather: "Checking the weather",
  system_web_search: "Searching the web",
  system_web_fetch: "Reading a web page",
  system_run_command: "Run a PowerShell command",
  system_install_software: "Install, update or remove software",
  system_lock_screen: "Lock your screen",
  web_search_realtime: "Searching the web",
  research_topic: "Researching",
  research_fact_check: "Checking a fact",
  knowledge_search: "Searching your files",
  memory_search: "Searching memory",
  agent_delegate: "Handing work to an agent",
  agent_run_pipeline: "Running a team of agents",
  antigravity_dispatch_task: "Sending work to Antigravity",
  antigravity_run_command: "Run a command in your project",
  summarize_unread_emails: "Reading your email",
  send_email: "Send an email",
  create_gmail_draft: "Drafting an email",
  create_calendar_event: "Adding a calendar event",
  write_file: "Write a file",
  move_file: "Move or rename a file",
  delete_file: "Delete a file",
  files_apply_organization: "Move files into folders",
};

export function toolLabel(tool: string | null | undefined): string {
  if (!tool) return "Working";
  const known = TOOL_LABELS[tool];
  if (known) return known;
  const words = tool.replace(/^(system|research|antigravity|agent|doc|files)_/, "").replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** What the user is approving, phrased to follow "JARVIS needs your approval to". */
export function approvalLabel(tool: string): string {
  if (tool === "system_open_path" || tool === "system_open_app") return "Run a program or script";
  if (tool === "system_keyboard_action" || tool === "system_mouse_action") return "Type or paste into a terminal";
  return toolLabel(tool);
}

/** Short model name without the vendor prefix, e.g. "qwen/qwen3.8-27b" becomes "qwen3.8-27b". */
export function modelName(model: string | null | undefined): string {
  return (model || "").split("/").pop() || "Unknown model";
}

export function fileName(path: string): string {
  return path.split(/[/\\]/).filter(Boolean).pop() || path;
}

export function formatSeconds(total: number): string {
  const sec = Math.max(0, Math.round(total));
  return sec < 60 ? `${sec}s` : `${Math.floor(sec / 60)}m ${String(sec % 60).padStart(2, "0")}s`;
}
