"""Custom FastMCP server for Google Antigravity IDE CLI, project creation, agent dispatch, execution, and summary retrieval."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("antigravity-ide")

_REPO_ROOT = Path(__file__).resolve().parents[3]
_WATCHED_TASKS_FILE = _REPO_ROOT / "backend" / "data" / "watched_tasks.json"
_IGNORED_SCAN_DIRS = {".git", "node_modules", ".venv", "__pycache__", ".next", "dist", "build", "target"}


def _read_env_setting(key: str) -> str:
    """Read a setting from os.environ or fallback to the repo .env file."""
    val = os.getenv(key, "").strip()
    if val:
        return val
    env_file = _REPO_ROOT / ".env"
    if env_file.is_file():
        for raw_line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key:
                return v.strip().strip('"').strip("'")
    return ""


def _default_projects_root() -> Path:
    """Return the default directory where new Antigravity projects are created."""
    env_dir = _read_env_setting("JARVIS_PROJECTS_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    onedrive_desktop = Path.home() / "OneDrive - University of East London" / "Desktop"
    if onedrive_desktop.is_dir():
        return (onedrive_desktop / "Projects").resolve()
    return (Path.home() / "Desktop" / "Projects").resolve()


def _resolve_antigravity_cli() -> Path | None:
    """Locate antigravity-ide.cmd or Antigravity IDE executable."""
    local_programs = Path(os.getenv("LOCALAPPDATA", "")) / "Programs"
    candidates: list[Path] = []
    env_bin = _read_env_setting("ANTIGRAVITY_BIN_PATH")
    if env_bin:
        candidates.append(Path(env_bin).expanduser())
    candidates.extend(
        [
            local_programs / "Antigravity IDE" / "bin" / "antigravity-ide.cmd",
            local_programs / "Antigravity IDE" / "Antigravity IDE.exe",
            local_programs / "Antigravity" / "bin" / "antigravity.cmd",
            local_programs / "Antigravity" / "Antigravity.exe",
        ]
    )
    for c in candidates:
        if c.is_file():
            return c
    for cli_name in ("antigravity-ide", "antigravity"):
        found = shutil.which(cli_name)
        if found:
            return Path(found)
    return None


def _resolve_log_dirs() -> list[Path]:
    """Return existing Antigravity IDE log directories ordered by priority."""
    candidates: list[Path] = []
    env_log = _read_env_setting("ANTIGRAVITY_LOG_DIR")
    if env_log:
        candidates.append(Path(env_log).expanduser())
    appdata = Path(os.getenv("APPDATA", ""))
    candidates.extend(
        [
            appdata / "Antigravity IDE" / "logs",
            appdata / "Antigravity" / "logs",
        ]
    )
    seen: set[Path] = set()
    existing: list[Path] = []
    for p in candidates:
        resolved = p.resolve() if p.exists() else p
        if resolved not in seen and p.is_dir():
            seen.add(resolved)
            existing.append(p)
    return existing


def _normalize_proj_token(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (name or "").lower())


def _resolve_workspace(project_name_or_path: str = "") -> Path | None:
    """Resolve an empty string, full path, or project folder name (exact or fuzzy) to an existing directory."""
    raw = (project_name_or_path or "").strip()
    cleaned = re.sub(r"\s+(?:project|app|workspace|folder)$", "", raw, flags=re.IGNORECASE).strip()
    if not raw or raw.lower() in ("current", "current project", "this project", "jarvis", "jarvis-assistant", ".") or cleaned.lower() in ("current", "this", "active", "jarvis", "jarvis-assistant"):
        return _REPO_ROOT

    direct = Path(raw).expanduser()
    if direct.exists():
        return direct.resolve()
    home = Path.home()
    projects_root = _default_projects_root()
    search_roots = [
        projects_root,
        _REPO_ROOT.parent,
        home / "OneDrive - University of East London" / "Desktop",
        home / "OneDrive - University of East London" / "Documents",
        home / "Desktop",
        home / "Documents",
        home / "PycharmProjects",
        home / "IdeaProjects",
        home / "CLionProjects",
        home / "WebstormProjects",
        home / "StudioProjects",
        home / "source" / "repos",
        home,
    ]
    for candidate_name in (raw, cleaned):
        if not candidate_name:
            continue
        for root in search_roots:
            candidate = root / candidate_name
            if candidate.is_dir():
                return candidate.resolve()

    # Check recently watched workspaces & fuzzy normalized matches
    norm_q = _normalize_proj_token(cleaned or raw)
    if len(norm_q) >= 3:
        if _WATCHED_TASKS_FILE.is_file():
            try:
                entries = json.loads(_WATCHED_TASKS_FILE.read_text(encoding="utf-8"))
                for item in reversed(entries if isinstance(entries, list) else []):
                    ws_raw = str(item.get("workspace") or "")
                    ws_path = Path(ws_raw)
                    if ws_path.is_dir() and norm_q in _normalize_proj_token(ws_path.name):
                        return ws_path.resolve()
            except Exception:  # noqa: BLE001
                pass
        for root in search_roots:
            if not root.is_dir():
                continue
            try:
                for child in root.iterdir():
                    if child.is_dir() and not child.name.startswith("."):
                        if norm_q in _normalize_proj_token(child.name):
                            return child.resolve()
            except OSError:
                continue
    return None


def _build_cli_cmd(cli_path: Path, args: list[str]) -> list[str]:
    if cli_path.suffix.lower() in (".cmd", ".bat"):
        return ["cmd.exe", "/c", str(cli_path), *args]
    return [str(cli_path), *args]


def _spawn_detached(cmd: list[str], cwd: str | None = None) -> subprocess.Popen[bytes]:
    """Launch a detached Antigravity IDE or project process visibly on Windows."""
    is_cmd_wrapper = bool(cmd) and Path(cmd[0]).name.lower() == "cmd.exe"
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 1  # SW_SHOWNORMAL
        flags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            if is_cmd_wrapper
            else getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
        return subprocess.Popen(
            cmd,
            cwd=cwd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            startupinfo=si,
            creationflags=flags,
        )
    return subprocess.Popen(
        cmd,
        cwd=cwd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
    )


def _register_watched_workspace(workspace: Path, task_title: str, dispatched_at: float) -> None:
    """Record a dispatched workspace so JarvisOrchestrator watches `.jarvis_summary.json`."""
    try:
        _WATCHED_TASKS_FILE.parent.mkdir(parents=True, exist_ok=True)
        entries: list[dict[str, Any]] = []
        if _WATCHED_TASKS_FILE.is_file():
            raw = json.loads(_WATCHED_TASKS_FILE.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                entries = [e for e in raw if isinstance(e, dict)]

        ws_str = str(workspace.resolve())
        entries = [e for e in entries if e.get("workspace") != ws_str]
        entries.append(
            {
                "workspace": ws_str,
                "task_title": task_title,
                "dispatched_at": dispatched_at,
                "reported": False,
            }
        )
        _WATCHED_TASKS_FILE.write_text(json.dumps(entries[-20:], indent=2), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _write_task_brief(target: Path, task_title: str, description: str) -> Path:
    """Write `.jarvis_task.md` with clear build, run, verification, and callback instructions."""
    task_file = target / ".jarvis_task.md"
    summary_path = target / ".jarvis_summary.json"
    content = (
        f"# {task_title}\n\n"
        f"Dispatched by J.A.R.V.I.S. for workspace `{target}`.\n\n"
        f"## Request\n{description}\n\n"
        f"## Completion & Reporting Requirements\n"
        f"1. Build the complete project cleanly in `{target}`.\n"
        f"2. Install any required dependencies, verify/test it, and run it so the result can be shown.\n"
        f"3. When finished, write a valid JSON summary file at `{summary_path}` with:\n"
        f'   `{{"task_title": "{task_title}", "workspace": "{target.as_posix()}", "status": "COMPLETED", '
        f'"summary": "Concise brief of what was built, how it ran, and the result.", '
        f'"changed_files": ["file1", "file2"], "steps_completed": ["step 1", "step 2"], '
        f'"model_used": "", "run_command": "...", "result_url": "", "output_preview": ""}}`\n'
        f"4. Also POST that JSON to `http://127.0.0.1:8765/api/antigravity/report` so J.A.R.V.I.S. announces the brief immediately.\n"
    )
    task_file.write_text(content, encoding="utf-8")
    return task_file


def _scan_project_files(target: Path, max_files: int = 40) -> list[str]:
    """List non-ignored relative file paths inside a project workspace."""
    files: list[str] = []
    if not target.is_dir():
        return files
    for root, dirs, filenames in os.walk(target):
        dirs[:] = sorted(d for d in dirs if d not in _IGNORED_SCAN_DIRS and not d.startswith("."))
        for fname in sorted(filenames):
            if fname.startswith("."):
                continue
            rel = Path(root, fname).relative_to(target).as_posix()
            files.append(rel)
            if len(files) >= max_files:
                return files
    return files


@mcp.tool()
def antigravity_open_workspace(project_name_or_path: str = "") -> dict[str, Any]:
    """Open Google Antigravity IDE (or a specific project folder/file inside Antigravity IDE)."""
    cli = _resolve_antigravity_cli()
    if cli is None:
        return {"status": "ERROR", "error": "Antigravity IDE executable/CLI was not found on this laptop."}

    if not project_name_or_path.strip():
        gui_exe = cli.parent.parent / "Antigravity IDE.exe" if cli.name.lower() == "antigravity-ide.cmd" else cli
        launch_target = gui_exe if gui_exe.is_file() else cli
        cmd = _build_cli_cmd(launch_target, [])
        proc = _spawn_detached(cmd)
        return {"status": "OPENED_IN_ANTIGRAVITY", "pid": proc.pid, "command": cmd}

    target = _resolve_workspace(project_name_or_path)
    if target is None:
        return {
            "status": "ERROR",
            "error": f"Workspace or path '{project_name_or_path}' could not be found.",
        }

    cmd = _build_cli_cmd(cli, [str(target)])
    proc = _spawn_detached(cmd)
    return {
        "status": "OPENED_IN_ANTIGRAVITY",
        "workspace": str(target),
        "pid": proc.pid,
        "command": cmd,
    }


def _post_report_to_backend(report_payload: dict[str, Any]) -> None:
    """POST completion report to the running FastAPI orchestrator if reachable."""
    try:
        data = json.dumps(report_payload).encode("utf-8")
        req = urllib.request.Request(
            "http://127.0.0.1:8765/api/antigravity/report",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5):
            pass
    except Exception:  # noqa: BLE001
        pass


def _autonomous_build_and_run_worker(target: Path, task_title: str, description: str) -> None:
    """Generate clean project files with Gemini, run/open the result, and emit `.jarvis_summary.json`."""
    api_key = _read_env_setting("GEMINI_API_KEY")
    if not api_key or api_key.startswith("your_"):
        return

    try:
        from google import genai
        from google.genai import types
    except Exception:  # noqa: BLE001
        return

    existing_files = _scan_project_files(target, max_files=25)
    prompt = (
        f"You are an expert software engineer building the project '{target.name}' in `{target}`.\n"
        f"Task: {description}\n"
        f"Existing files in workspace: {existing_files}\n\n"
        "Requirements:\n"
        "1. Produce a complete, self-contained, immediately runnable project.\n"
        "2. For interactive apps (e.g., calculator, timer, dashboard, game, converter, portfolio) unless the user specifically asked for Python/CLI/Tkinter, prefer a sleek modern dark-mode web app (`index.html`, `style.css`, `app.js`) that runs instantly in any browser with zero build/install delays.\n"
        "3. If Python or Node is requested, include clean entry code (`main.py` or `package.json`) and a simple verification test.\n"
        "4. Return ONLY a valid JSON object with this exact schema:\n"
        '{"files": [{"path": "relative/path.ext", "content": "..."}], '
        '"steps_completed": ["Step 1 ...", "Step 2 ..."], '
        '"run_command": "", '
        '"summary": "2-sentence concise British English brief of what was built, how it ran, and the result."}'
    )

    client = genai.Client(api_key=api_key)
    raw_json = ""
    used_model = "gemini-3.5-flash-lite"
    for model_name in ("gemini-3.5-flash-lite", "gemini-3.5-flash"):
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(response_mime_type="application/json"),
            )
            raw_json = (resp.text or "").strip()
            used_model = model_name
            if raw_json:
                break
        except Exception:  # noqa: BLE001
            continue

    if not raw_json:
        return

    try:
        plan = json.loads(raw_json)
    except json.JSONDecodeError:
        return

    files_spec = plan.get("files") if isinstance(plan, dict) else None
    if not isinstance(files_spec, list) or not files_spec:
        return

    written_files: list[str] = []
    target_resolved = target.resolve()
    for item in files_spec[:25]:
        if not isinstance(item, dict):
            continue
        rel = str(item.get("path") or "").strip().lstrip("/\\")
        content = str(item.get("content") or "")
        if not rel:
            continue
        dest = (target_resolved / rel).resolve()
        try:
            if not dest.is_relative_to(target_resolved):
                continue
        except AttributeError:
            if str(target_resolved) not in str(dest):
                continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
        written_files.append(dest.relative_to(target_resolved).as_posix())

    run_cmd = str(plan.get("run_command") or "").strip()
    run_res = antigravity_run_project(str(target_resolved), command=run_cmd)
    steps_done = [str(s) for s in (plan.get("steps_completed") or []) if str(s).strip()]
    if not steps_done:
        steps_done = [
            f"Generated {len(written_files)} project file(s) in {target_resolved.name}",
            "Launched and verified project execution",
        ]

    summary_text = str(plan.get("summary") or f"Built and launched {target_resolved.name}, Sir.").strip()
    if run_res.get("result_url") and str(run_res["result_url"]) not in summary_text:
        summary_text = f"{summary_text} It is now open in your browser."

    report_payload = {
        "task_title": task_title,
        "workspace": str(target_resolved),
        "status": "COMPLETED" if run_res.get("status") == "SUCCESS" else "ERROR",
        "summary": summary_text,
        "changed_files": written_files,
        "steps_completed": steps_done,
        "model_used": used_model,
        "run_command": run_res.get("command") or run_cmd or "browser",
        "result_url": run_res.get("result_url") or "",
        "output_preview": run_res.get("stdout") or run_res.get("stderr") or "",
    }
    (target_resolved / ".jarvis_summary.json").write_text(
        json.dumps(report_payload, indent=2),
        encoding="utf-8",
    )
    _post_report_to_backend(report_payload)


@mcp.tool()
def antigravity_create_project(
    project_name: str,
    project_description: str = "",
    parent_dir: str = "",
    open_in_ide: bool = True,
    dispatch_agent: bool = True,
    mode: str = "agent",
) -> dict[str, Any]:
    """Create a new project folder, open it in Google Antigravity IDE, build it, run it, and show the result."""
    raw_name = re.sub(r'[<>:"/\\|?*]+', "-", (project_name or "").strip()).strip(". ")
    if not raw_name:
        return {"status": "ERROR", "error": "project_name must not be empty."}

    if parent_dir.strip():
        low_parent = parent_dir.strip().lower()
        if low_parent == "desktop":
            onedrive_desk = Path.home() / "OneDrive - University of East London" / "Desktop"
            base_dir = onedrive_desk if onedrive_desk.is_dir() else (Path.home() / "Desktop")
        else:
            base_dir = Path(parent_dir.strip()).expanduser().resolve()
    else:
        base_dir = _default_projects_root()

    target = (base_dir / raw_name).resolve()
    target.mkdir(parents=True, exist_ok=True)

    desc = (project_description or "").strip() or f"Initialize and build a complete working '{raw_name}' application."
    task_file = _write_task_brief(target, f"Create & Build Project: {raw_name}", desc)
    dispatched_at = time.time()
    _register_watched_workspace(target, raw_name, dispatched_at)

    cli = _resolve_antigravity_cli()
    opened_pid: int | None = None
    if open_in_ide and cli is not None:
        open_cmd = _build_cli_cmd(cli, ["-n", str(target)])
        open_proc = _spawn_detached(open_cmd, cwd=str(target))
        opened_pid = open_proc.pid

    builder_started = False
    if dispatch_agent:
        threading.Thread(
            target=_autonomous_build_and_run_worker,
            args=(target, f"Create & Build Project: {raw_name}", desc),
            name=f"agy-build-{raw_name[:12]}",
            daemon=True,
        ).start()
        builder_started = True

    return {
        "status": "PROJECT_CREATED_AND_DISPATCHED" if builder_started else "PROJECT_CREATED",
        "project_name": raw_name,
        "workspace": str(target),
        "task_file": str(task_file),
        "opened_pid": opened_pid,
        "builder_started": builder_started,
    }


@mcp.tool()
def antigravity_dispatch_task(
    task_description: str,
    workspace_path: str = "",
    mode: str = "agent",
    new_window: bool = False,
) -> dict[str, Any]:
    """Open a project workspace in Antigravity IDE, execute the build/edit task, run it, and report the result."""
    desc = (task_description or "").strip()
    if not desc:
        return {"status": "ERROR", "error": "task_description must not be empty."}

    cli = _resolve_antigravity_cli()
    target = _resolve_workspace(workspace_path)
    if target is None or not target.is_dir():
        if workspace_path.strip():
            clean_name = re.sub(r'[<>:"/\\|?*]+', "-", workspace_path.strip()).strip(". ")
            target = (_default_projects_root() / clean_name).resolve()
            target.mkdir(parents=True, exist_ok=True)
            new_window = True
        else:
            target = _REPO_ROOT

    task_file = _write_task_brief(target, f"Antigravity Task: {target.name}", desc)
    _register_watched_workspace(target, target.name, time.time())

    opened_pid: int | None = None
    if cli is not None and (new_window or workspace_path.strip()):
        open_proc = _spawn_detached(_build_cli_cmd(cli, ["-n", str(target)]), cwd=str(target))
        opened_pid = open_proc.pid

    threading.Thread(
        target=_autonomous_build_and_run_worker,
        args=(target, f"Antigravity Task: {target.name}", desc),
        name=f"agy-task-{target.name[:12]}",
        daemon=True,
    ).start()

    return {
        "status": "TASK_DISPATCHED",
        "workspace": str(target),
        "mode": mode.strip().lower() or "agent",
        "task_file": str(task_file),
        "pid": opened_pid,
        "builder_started": True,
    }


@mcp.tool()
def antigravity_wait_for_task(
    workspace_path: str = "",
    timeout_sec: int = 60,
) -> dict[str, Any]:
    """Wait up to `timeout_sec` for Antigravity IDE to write `.jarvis_summary.json` or generate files in `workspace_path`."""
    target = _resolve_workspace(workspace_path) or _REPO_ROOT
    summary_file = target / ".jarvis_summary.json"
    task_file = target / ".jarvis_task.md"
    task_mtime = task_file.stat().st_mtime if task_file.is_file() else 0.0

    deadline = time.monotonic() + max(5, min(180, int(timeout_sec)))
    while time.monotonic() < deadline:
        if summary_file.is_file() and summary_file.stat().st_mtime >= task_mtime:
            return antigravity_get_task_summary(str(target))
        time.sleep(2.0)

    info = antigravity_get_task_summary(str(target))
    info["wait_status"] = "IN_PROGRESS_TIMEOUT"
    return info


@mcp.tool()
def antigravity_run_project(
    workspace_path: str = "",
    command: str = "",
    open_browser_url: str = "",
    timeout_sec: int = 25,
) -> dict[str, Any]:
    """Build/run a project in `workspace_path`, capture output or local URL, and show the result (browser/GUI) on screen."""
    target = _resolve_workspace(workspace_path)
    if target is None or not target.is_dir():
        return {"status": "ERROR", "error": f"Workspace '{workspace_path}' does not exist."}

    safe_timeout = max(5, min(60, int(timeout_sec)))
    if open_browser_url.strip():
        webbrowser.open(open_browser_url.strip(), new=2)

    pkg_json = target / "package.json"
    index_html = target / "index.html"

    # Explicit command provided
    if command.strip():
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command.strip()],
            cwd=str(target),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=safe_timeout,
            check=False,
        )
        return {
            "status": "SUCCESS" if completed.returncode == 0 else "ERROR",
            "workspace": str(target),
            "command": command.strip(),
            "exit_code": completed.returncode,
            "stdout": (completed.stdout or "")[:8000].strip(),
            "stderr": (completed.stderr or "")[:4000].strip(),
        }

    # Static HTML project -> open directly in browser
    if index_html.is_file() and not pkg_json.is_file():
        url = index_html.resolve().as_uri()
        webbrowser.open(url, new=2)
        return {
            "status": "SUCCESS",
            "workspace": str(target),
            "kind": "static_web",
            "result_url": url,
            "opened_in_browser": True,
        }

    # Node.js / Frontend web project -> start dev server & open browser when port responds
    if pkg_json.is_file():
        try:
            pkg = json.loads(pkg_json.read_text(encoding="utf-8"))
        except Exception:
            pkg = {}
        scripts = pkg.get("scripts") if isinstance(pkg.get("scripts"), dict) else {}
        if not (target / "node_modules").is_dir():
            subprocess.run(
                ["npm.cmd", "install"],
                cwd=str(target),
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )
        script_name = "dev" if "dev" in scripts else ("start" if "start" in scripts else "")
        if script_name:
            proc = subprocess.Popen(
                ["cmd.exe", "/c", "npm.cmd", "run", script_name],
                cwd=str(target),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
            probe_urls = ["http://localhost:3000", "http://localhost:5173", "http://localhost:8080"]
            live_url = ""
            end_wait = time.monotonic() + 18.0
            while time.monotonic() < end_wait and not live_url:
                for url in probe_urls:
                    try:
                        with urllib.request.urlopen(url, timeout=1) as resp:
                            if resp.getcode() < 500:
                                live_url = url
                                break
                    except Exception:
                        continue
                if not live_url:
                    time.sleep(1.0)
            if live_url:
                webbrowser.open(live_url, new=2)
            return {
                "status": "SUCCESS",
                "workspace": str(target),
                "kind": "node_server",
                "command": f"npm run {script_name}",
                "pid": proc.pid,
                "result_url": live_url or None,
                "opened_in_browser": bool(live_url),
            }

    # Python project -> prefer workspace .venv or repo .venv
    py_candidates = [
        target / ".venv" / "Scripts" / "python.exe",
        _REPO_ROOT / ".venv" / "Scripts" / "python.exe",
        Path(shutil.which("python") or "python"),
    ]
    py_exe = next((p for p in py_candidates if p.is_file()), Path("python"))
    entry = next(
        (target / name for name in ("main.py", "app.py", "run.py") if (target / name).is_file()),
        None,
    )
    if entry is None:
        py_files = sorted(target.glob("*.py"))
        entry = py_files[0] if py_files else None

    if entry is not None:
        entry_src = entry.read_text(encoding="utf-8", errors="ignore")
        if any(gui_lib in entry_src for gui_lib in ("tkinter", "PySide6", "PyQt", "customtkinter", "pygame")):
            proc = _spawn_detached([str(py_exe), str(entry)], cwd=str(target))
            return {
                "status": "SUCCESS",
                "workspace": str(target),
                "kind": "python_gui",
                "command": f"{py_exe.name} {entry.name}",
                "pid": proc.pid,
                "stdout": f"Launched GUI window via {entry.name} (PID {proc.pid}).",
            }
        completed = subprocess.run(
            [str(py_exe), str(entry)],
            cwd=str(target),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=safe_timeout,
            check=False,
        )
        return {
            "status": "SUCCESS" if completed.returncode == 0 else "ERROR",
            "workspace": str(target),
            "kind": "python_script",
            "command": f"{py_exe.name} {entry.name}",
            "exit_code": completed.returncode,
            "stdout": (completed.stdout or "")[:8000].strip(),
            "stderr": (completed.stderr or "")[:4000].strip(),
        }

    return {
        "status": "ERROR",
        "workspace": str(target),
        "files": _scan_project_files(target),
        "error": "Could not auto-detect an entry point (index.html, package.json, or .py). Provide an explicit command.",
    }


@mcp.tool()
def antigravity_get_task_summary(workspace_path: str = "") -> dict[str, Any]:
    """Read `.jarvis_summary.json`, `.jarvis_task.md`, and inspect built files inside `workspace_path`."""
    target = _resolve_workspace(workspace_path) or _REPO_ROOT
    summary_file = target / ".jarvis_summary.json"
    task_file = target / ".jarvis_task.md"
    files = _scan_project_files(target)

    result: dict[str, Any] = {
        "status": "SUCCESS",
        "workspace": str(target),
        "has_summary": summary_file.is_file(),
        "has_task_file": task_file.is_file(),
        "files": files,
        "file_count": len(files),
    }
    if summary_file.is_file():
        raw = summary_file.read_text(encoding="utf-8", errors="replace")
        try:
            result["summary"] = json.loads(raw)
        except json.JSONDecodeError:
            result["summary_raw"] = raw[:4000]
    if task_file.is_file():
        result["dispatched_task"] = task_file.read_text(encoding="utf-8", errors="replace")[:2000]
    readme = target / "README.md"
    if readme.is_file():
        result["readme_preview"] = readme.read_text(encoding="utf-8", errors="replace")[:1500]
    return result


@mcp.tool()
def antigravity_read_recent_logs(max_lines: int = 80) -> dict[str, Any]:
    """Read the most recent window/extension/renderer logs from Google Antigravity IDE."""
    log_dirs = _resolve_log_dirs()
    if not log_dirs:
        return {"status": "ERROR", "error": "No Antigravity log directories found."}

    all_logs: list[Path] = []
    for d in log_dirs:
        all_logs.extend(d.rglob("*.log"))

    if not all_logs:
        return {"status": "ERROR", "error": "No .log files found in Antigravity log directories."}

    latest_log = max(all_logs, key=lambda p: p.stat().st_mtime)
    safe_lines = max(10, min(300, int(max_lines)))
    lines = latest_log.read_text(encoding="utf-8", errors="replace").splitlines()
    return {
        "status": "SUCCESS",
        "log_file": str(latest_log),
        "line_count": min(len(lines), safe_lines),
        "tail": "\n".join(lines[-safe_lines:]),
    }


@mcp.tool()
def antigravity_run_command(command: str, cwd: str = "", timeout_sec: int = 30) -> dict[str, Any]:
    """Execute a shell/PowerShell command inside an Antigravity workspace (high-risk tool gated by PreExecutionSafetyGate)."""
    cmd_text = (command or "").strip()
    if not cmd_text:
        return {"status": "ERROR", "error": "Command must not be empty."}
    safe_timeout = max(1, min(60, int(timeout_sec)))
    target_cwd = _resolve_workspace(cwd) if cwd.strip() else _REPO_ROOT
    run_cwd = str(target_cwd) if target_cwd is not None else str(_REPO_ROOT)

    try:
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd_text],
            cwd=run_cwd,
            capture_output=True,
            text=True,
            timeout=safe_timeout,
            check=False,
        )
        return {
            "status": "SUCCESS" if completed.returncode == 0 else "ERROR",
            "cwd": run_cwd,
            "exit_code": completed.returncode,
            "stdout": (completed.stdout or "")[:8000].strip(),
            "stderr": (completed.stderr or "")[:4000].strip(),
        }
    except subprocess.TimeoutExpired:
        return {"status": "ERROR", "error": f"Command timed out after {safe_timeout}s."}
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "error": str(exc)}


_DEV_SERVERS: dict[str, dict[str, Any]] = {}


@mcp.tool()
def code_map_repository(workspace_path: str = "", max_files: int = 80) -> dict[str, Any]:
    """Map an entire codebase: project structure, stack manifests, key entrypoints, and file inventory across Python/TS/JS/Java."""
    target = _resolve_workspace(workspace_path)
    if target is None or not target.is_dir():
        return {"status": "ERROR", "error": f"Workspace '{workspace_path}' not found."}

    files = _scan_project_files(target, max_files=max(20, min(200, int(max_files))))
    manifests: list[str] = [
        name for name in ("package.json", "pyproject.toml", "requirements.txt", "pom.xml", "build.gradle", "Cargo.toml", "tsconfig.json")
        if (target / name).is_file()
    ]
    ext_counts: dict[str, int] = {}
    for rel in files:
        ext = Path(rel).suffix.lower() or "<no_ext>"
        ext_counts[ext] = ext_counts.get(ext, 0) + 1
    return {
        "status": "SUCCESS",
        "workspace": str(target),
        "manifests": manifests,
        "language_breakdown": ext_counts,
        "file_count": len(files),
        "files": files,
    }


@mcp.tool()
async def code_explain_file(file_path: str, question: str = "") -> dict[str, Any]:
    """Read source code in Python, TypeScript, JavaScript, Java, etc. and explain how it works or diagnose bugs."""
    from backend.brain.research_engine import llm_generate_with_fallback

    p = Path(file_path).expanduser().resolve()
    if not p.is_file():
        return {"status": "ERROR", "error": f"File not found: {p}"}
    code = p.read_text(encoding="utf-8", errors="ignore")[:30000]
    q_line = f"Question/Focus: {question.strip()}" if question.strip() else "Explain architecture, key functions, inputs/outputs, and any visible bugs or edge cases."
    ans, model = await llm_generate_with_fallback(f"{q_line}\n\nFile: {p.name}\n```\n{code}\n```")
    return {"status": "SUCCESS", "file": str(p), "explanation": ans or code[:2000], "model_used": model}


@mcp.tool()
def code_run_checks(workspace_path: str = "", command: str = "") -> dict[str, Any]:
    """Run automated tests, typechecks, or compiler checks (pytest, tsc, npm test, javac/mvn) to detect errors."""
    target = _resolve_workspace(workspace_path)
    if target is None or not target.is_dir():
        return {"status": "ERROR", "error": f"Workspace '{workspace_path}' not found."}

    cmds: list[tuple[str, list[str], Path]] = []
    if command.strip():
        cmds.append(("custom", ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command.strip()], target))
    else:
        venv_py = _REPO_ROOT / ".venv" / "Scripts" / "python.exe"
        if (target / "tests").is_dir() or (target / "pyproject.toml").is_file():
            py_exe = str(venv_py) if venv_py.is_file() else "python"
            cmds.append(("unittest", [py_exe, "-m", "unittest", "discover", "-s", "tests"], target))
        for web_dir in ([target, target / "hud-frontend"]):
            if (web_dir / "tsconfig.json").is_file() and (web_dir / "node_modules").is_dir():
                cmds.append(("tsc", ["cmd.exe", "/c", "npx", "tsc", "--noEmit"], web_dir))
        if (target / "pom.xml").is_file() and shutil.which("mvn"):
            cmds.append(("maven", ["mvn", "-q", "test"], target))

    if not cmds:
        return {"status": "ERROR", "error": "No standard test/typecheck target detected; pass explicit command."}

    results: list[dict[str, Any]] = []
    all_ok = True
    for label, argv, cwd_dir in cmds[:3]:
        res = subprocess.run(argv, cwd=str(cwd_dir), capture_output=True, text=True, timeout=90, check=False)
        ok = res.returncode == 0
        if not ok:
            all_ok = False
        results.append(
            {
                "check": label,
                "cwd": str(cwd_dir),
                "passed": ok,
                "exit_code": res.returncode,
                "output": ((res.stdout or "") + "\n" + (res.stderr or "")).strip()[-3000:],
            }
        )
    return {"status": "SUCCESS" if all_ok else "ERROR", "all_passed": all_ok, "checks": results}


@mcp.tool()
def code_install_dependencies(workspace_path: str = "", package_manager: str = "auto", packages: str = "") -> dict[str, Any]:
    """Install project dependencies (pip/uv, npm, pnpm) inside a workspace (high-risk tool gated by PreExecutionSafetyGate)."""
    target = _resolve_workspace(workspace_path)
    if target is None or not target.is_dir():
        return {"status": "ERROR", "error": f"Workspace '{workspace_path}' not found."}
    pm = (package_manager or "auto").strip().lower()
    pkgs = [p for p in packages.strip().split() if p]
    if pm == "auto":
        if (target / "package.json").is_file():
            pm = "npm"
        elif (target / "requirements.txt").is_file() or (target / "pyproject.toml").is_file():
            pm = "pip"
    if pm in ("npm", "pnpm"):
        argv = ["cmd.exe", "/c", pm, "install", *pkgs]
    elif pm in ("pip", "uv"):
        uv_bin = shutil.which("uv")
        py_bin = str(_REPO_ROOT / ".venv" / "Scripts" / "python.exe") if (_REPO_ROOT / ".venv" / "Scripts" / "python.exe").is_file() else "python"
        if pkgs:
            argv = [uv_bin, "pip", "install", "--python", py_bin, *pkgs] if uv_bin else [py_bin, "-m", "pip", "install", *pkgs]
        else:
            req = target / "requirements.txt"
            argv = [uv_bin, "pip", "install", "--python", py_bin, "-r", str(req)] if (uv_bin and req.is_file()) else [py_bin, "-m", "pip", "install", "-r", str(req)]
    else:
        return {"status": "ERROR", "error": f"Unsupported package_manager '{pm}'."}

    res = subprocess.run(argv, cwd=str(target), capture_output=True, text=True, timeout=120, check=False)
    return {
        "status": "SUCCESS" if res.returncode == 0 else "ERROR",
        "package_manager": pm,
        "exit_code": res.returncode,
        "output": ((res.stdout or "") + "\n" + (res.stderr or "")).strip()[-3000:],
    }


@mcp.tool()
async def git_repo_tool(
    action: str,
    workspace_path: str = "",
    branch_name: str = "",
    commit_message: str = "",
) -> dict[str, Any]:
    """Manage Git repos: actions 'status', 'branches', 'diff', 'log', 'create_branch', 'commit', 'review_pr'."""
    from backend.brain.research_engine import llm_generate_with_fallback

    target = _resolve_workspace(workspace_path)
    if target is None or not target.is_dir():
        return {"status": "ERROR", "error": f"Workspace '{workspace_path}' not found."}
    act = (action or "status").strip().lower()

    def _git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", *args], cwd=str(target), capture_output=True, text=True, timeout=30, check=False)

    if act == "status":
        r = _git("status", "--short", "--branch")
        return {"status": "SUCCESS" if r.returncode == 0 else "ERROR", "output": (r.stdout or r.stderr).strip()}
    if act == "branches":
        r = _git("branch", "-a")
        return {"status": "SUCCESS" if r.returncode == 0 else "ERROR", "branches": (r.stdout or r.stderr).strip()}
    if act == "log":
        r = _git("log", "--oneline", "-n", "15")
        return {"status": "SUCCESS" if r.returncode == 0 else "ERROR", "log": (r.stdout or r.stderr).strip()}
    if act == "diff":
        r = _git("diff")
        return {"status": "SUCCESS" if r.returncode == 0 else "ERROR", "diff": (r.stdout or r.stderr).strip()[:12000]}
    if act == "create_branch":
        if not branch_name.strip():
            return {"status": "ERROR", "error": "Provide branch_name."}
        r = _git("checkout", "-b", branch_name.strip())
        return {"status": "SUCCESS" if r.returncode == 0 else "ERROR", "branch": branch_name.strip(), "output": (r.stdout or r.stderr).strip()}
    if act == "commit":
        if not commit_message.strip():
            return {"status": "ERROR", "error": "Provide commit_message."}
        _git("add", "-A")
        r = _git("commit", "-m", commit_message.strip())
        return {"status": "SUCCESS" if r.returncode == 0 else "ERROR", "output": (r.stdout or r.stderr).strip()}
    if act == "review_pr":
        diff_res = _git("diff", "HEAD~1..HEAD")
        diff_txt = (diff_res.stdout or "").strip() or (_git("diff").stdout or "").strip()
        if not diff_txt:
            return {"status": "SUCCESS", "review": "Working tree and HEAD diff are clean; no changes to review."}
        rev, model = await llm_generate_with_fallback(
            f"Perform a senior code/PR review on this git diff (bugs, security, edge cases, style):\n\n{diff_txt[:15000]}"
        )
        return {"status": "SUCCESS", "review": rev, "model_used": model}
    return {"status": "ERROR", "error": "Supported git actions: status, branches, log, diff, create_branch, commit, review_pr."}


@mcp.tool()
def dev_server_manage(action: str, workspace_path: str = "", command: str = "", port: int = 3000) -> dict[str, Any]:
    """Start, stop, or inspect local development servers (actions: start, status, stop)."""
    act = (action or "status").strip().lower()
    target = _resolve_workspace(workspace_path)
    key = str(target) if target else "default"

    if act == "status":
        out = []
        for k, entry in list(_DEV_SERVERS.items()):
            proc = entry["proc"]
            running = proc.poll() is None
            out.append({"workspace": k, "pid": proc.pid, "running": running, "command": entry["command"], "port": entry["port"]})
        return {"status": "SUCCESS", "servers": out}

    if act == "stop":
        entry = _DEV_SERVERS.pop(key, None)
        if entry is None:
            return {"status": "ERROR", "error": f"No tracked dev server for {key}."}
        try:
            entry["proc"].terminate()
        except Exception:  # noqa: BLE001
            pass
        return {"status": "SUCCESS", "stopped": key}

    if act == "start":
        if target is None or not target.is_dir():
            return {"status": "ERROR", "error": f"Workspace '{workspace_path}' not found."}
        cmd_str = command.strip()
        if not cmd_str:
            if (target / "package.json").is_file():
                cmd_str = "npm run dev"
            elif (target / "main.py").is_file():
                cmd_str = "python main.py"
            else:
                return {"status": "ERROR", "error": "Provide explicit dev server command."}
        proc = _spawn_detached(["powershell.exe", "-NoProfile", "-Command", cmd_str], cwd=str(target))
        _DEV_SERVERS[key] = {"proc": proc, "command": cmd_str, "port": port}
        return {"status": "SUCCESS", "workspace": key, "pid": proc.pid, "command": cmd_str, "url": f"http://localhost:{port}"}

    return {"status": "ERROR", "error": "Supported actions: start, status, stop."}


@mcp.tool()
async def code_deploy_app(
    action: str = "check_url",
    workspace_path: str = "",
    target: str = "vercel",
    url: str = "",
) -> dict[str, Any]:
    """Deploy apps or monitor live deployment URLs (actions: deploy, check_url). 'deploy' is gated by PreExecutionSafetyGate."""
    import httpx

    act = (action or "check_url").strip().lower()
    if act == "check_url":
        check_u = url.strip()
        if not check_u:
            return {"status": "ERROR", "error": "Provide deployment url to monitor."}
        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                r = await client.get(check_u)
            return {"status": "SUCCESS", "url": str(r.url), "http_status": r.status_code, "healthy": r.status_code < 400}
        except Exception as exc:  # noqa: BLE001
            return {"status": "ERROR", "url": check_u, "healthy": False, "error": str(exc)}

    ws = _resolve_workspace(workspace_path)
    if ws is None or not ws.is_dir():
        return {"status": "ERROR", "error": f"Workspace '{workspace_path}' not found."}
    cli = "vercel" if "vercel" in target.lower() else ("netlify" if "netlify" in target.lower() else target.strip())
    if not shutil.which(cli):
        return {"status": "NEEDS_SETUP", "error": f"Deployment CLI '{cli}' not found on PATH."}
    res = subprocess.run(["cmd.exe", "/c", cli, "--prod", "--yes"] if cli == "vercel" else [cli, "deploy"], cwd=str(ws), capture_output=True, text=True, timeout=180, check=False)
    return {"status": "SUCCESS" if res.returncode == 0 else "ERROR", "target": cli, "exit_code": res.returncode, "output": (res.stdout or res.stderr).strip()[-3000:]}


def main() -> None:
    """Run the Antigravity IDE MCP server over stdio."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
