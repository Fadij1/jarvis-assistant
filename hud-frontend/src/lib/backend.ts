const WS_URL = process.env.NEXT_PUBLIC_JARVIS_WS_URL || "ws://127.0.0.1:8765/ws/hud";

export const JARVIS_WS_URL = WS_URL;
export const JARVIS_HTTP_URL = WS_URL.replace(/^ws/, "http").replace(/\/ws\/hud\/?$/, "");

const OFFLINE_MESSAGE = "Can't reach JARVIS. Check that the backend is running, then try again.";

/** Fetch JSON from the JARVIS backend, turning every failure into a message a person can act on. */
export async function backendJson<T>(path: string, init?: RequestInit): Promise<T> {
  let resp: Response;
  try {
    resp = await fetch(`${JARVIS_HTTP_URL}${path}`, init);
  } catch {
    throw new Error(OFFLINE_MESSAGE);
  }
  if (!resp.ok) {
    throw new Error(`JARVIS couldn't do that (error ${resp.status}). Check the backend window for details.`);
  }
  return (await resp.json()) as T;
}

export function postJson<T>(path: string, body: unknown): Promise<T> {
  return backendJson<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function errorText(err: unknown): string {
  return err instanceof Error ? err.message : "Something went wrong.";
}
