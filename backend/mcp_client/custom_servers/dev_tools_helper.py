"""Standalone read-only & dev helpers imported by multi-agent workflows without touching antigravity_mcp.py."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from backend.config import REPO_ROOT, Settings, get_settings
from backend.mcp_client.custom_servers.antigravity_mcp import (
    _load_session,
    _resolve_allowed_workspace,
    discover_projects,
)

_IGNORED_SCAN_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".next", "dist", "build", "target"}
_DEV_SERVERS: dict[str, dict[str, Any]] = {}

# Agents work in the background, where nobody can approve a command, so they only get a project's own scripts.
_PACKAGE_SCRIPT_RE = re.compile(r"(npm|pnpm|yarn)\s+(?:(run)\s+(\w[\w:.-]*)|(test|start))", flags=re.IGNORECASE)
_NEEDS_APPROVAL_MSG = (
    "Agents can only run a project's own scripts (such as 'npm run build' or 'npm test'). "
    "Any other command needs the user's approval: ask JARVIS to use system_run_command."
)
_SECRET_SUFFIXES = {".env", ".key", ".kdbx", ".p12", ".pem", ".pfx", ".ppk"}
_SECRET_NAME_RE = re.compile(
    r"\.env(\..+)?|id_(rsa|dsa|ecdsa|ed25519)|\.npmrc|\.pypirc|\.netrc|.*(token|secret|credential|oauth).*\.json"
)


def _package_script_argv(command: str) -> list[str] | None:
    """Turn 'npm run dev' into arguments no shell has to interpret, or None if it is any other command."""
    match = _PACKAGE_SCRIPT_RE.fullmatch(command.strip())
    if match is None:
        return None
    manager, run, script, shortcut = match.groups()
    return ["cmd.exe", "/c", manager.lower(), *(["run", script] if run else [shortcut.lower()])]


def _is_secret_file(path: Path) -> bool:
    name = path.name.lower()
    if name == ".env.example":
        return False
    return path.suffix.lower() in _SECRET_SUFFIXES or _SECRET_NAME_RE.fullmatch(name) is not None


def _find_project(workspace_path: str, cfg: Settings) -> Path | None:
    """The named project, or the one open in Antigravity when none is named. Never guesses another one."""
    wanted = (workspace_path or "").strip()
    if not wanted:
        session = _load_session(cfg)
        wanted = str(session.get("workspace_path") or "").strip() if session.get("active") else ""
    return _resolve_allowed_workspace(wanted, cfg)


def _project_not_found(workspace_path: str, cfg: Settings) -> dict[str, Any]:
    wanted = (workspace_path or "").strip()
    return {
        "status": "ERROR",
        "error": f"There is no project called '{wanted}'." if wanted else "Say which project: pass workspace_path.",
        "available_projects": [p["name"] for p in discover_projects(cfg)[:30]],
    }


def _scan_files(target: Path, max_files: int = 80) -> list[str]:
    files: list[str] = []
    for root, dirs, names in os.walk(target):
        dirs[:] = [d for d in sorted(dirs) if d not in _IGNORED_SCAN_DIRS and not d.startswith(".")]
        for fname in sorted(names):
            if fname.startswith("."):
                continue
            rel = (Path(root) / fname).relative_to(target).as_posix()
            files.append(rel)
            if len(files) >= max_files:
                return files
    return files


def code_map_repository(workspace_path: str = "", max_files: int = 80) -> dict[str, Any]:
    """Map an entire codebase: project structure, stack manifests, and file inventory."""
    cfg = get_settings()
    target = _find_project(workspace_path, cfg)
    if target is None:
        return _project_not_found(workspace_path, cfg)

    files = _scan_files(target, max_files=max(20, min(200, int(max_files))))
    manifests: list[str] = [
        name
        for name in (
            "package.json",
            "pyproject.toml",
            "requirements.txt",
            "pom.xml",
            "build.gradle",
            "Cargo.toml",
            "tsconfig.json",
        )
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


async def code_explain_file(file_path: str, question: str = "") -> dict[str, Any]:
    """Read source code inside an allowlisted workspace and explain architecture or diagnose bugs."""
    from backend.brain.research_engine import llm_generate_with_fallback

    p = Path(file_path).expanduser().resolve()
    if _resolve_allowed_workspace(str(p.parent), get_settings()) != p.parent:
        return {"status": "DENIED", "error": f"'{p}' is outside your project folders."}
    if _is_secret_file(p):
        return {"status": "DENIED", "error": f"'{p.name}' may hold passwords or keys, so it is never sent to the AI model."}
    if not p.is_file():
        return {"status": "ERROR", "error": f"File not found: {p}"}
    code = p.read_text(encoding="utf-8", errors="ignore")[:30000]
    q_line = (
        f"Question/Focus: {question.strip()}"
        if question.strip()
        else "Explain architecture, key functions, inputs/outputs, and any visible bugs or edge cases."
    )
    ans, model = await llm_generate_with_fallback(f"{q_line}\n\nFile: {p.name}\n```\n{code}\n```")
    return {"status": "SUCCESS", "file": str(p), "explanation": ans or code[:2000], "model_used": model}


def code_run_checks(workspace_path: str = "", command: str = "") -> dict[str, Any]:
    """Run a project's tests or typechecks. Leave command empty to detect them, or pass a package script like 'npm test'."""
    cfg = get_settings()
    target = _find_project(workspace_path, cfg)
    if target is None:
        return _project_not_found(workspace_path, cfg)

    cmds: list[tuple[str, list[str], Path]] = []
    if command.strip():
        argv = _package_script_argv(command)
        if argv is None:
            return {"status": "DENIED", "error": _NEEDS_APPROVAL_MSG}
        cmds.append((command.strip(), argv, target))
    else:
        venv_py = REPO_ROOT / ".venv" / "Scripts" / "python.exe"
        if (target / "tests").is_dir() or (target / "pyproject.toml").is_file():
            py_exe = str(venv_py) if venv_py.is_file() else "python"
            cmds.append(("pytest", [py_exe, "-m", "pytest", "-q"], target))
        for web_dir in (target, target / "hud-frontend"):
            if (web_dir / "tsconfig.json").is_file() and (web_dir / "node_modules").is_dir():
                cmds.append(("tsc", ["cmd.exe", "/c", "npx", "tsc", "--noEmit"], web_dir))

    if not cmds:
        return {"status": "ERROR", "error": "No standard test/typecheck target detected; pass explicit command."}

    results: list[dict[str, Any]] = []
    all_ok = True
    for label, argv, cwd_dir in cmds[:3]:
        res = subprocess.run(
            argv,
            cwd=str(cwd_dir),
            stdin=subprocess.DEVNULL,  # inheriting the server's stdin makes Python and git hang on Windows
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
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


async def git_repo_tool(
    action: str,
    workspace_path: str = "",
    branch_name: str = "",
    commit_message: str = "",
) -> dict[str, Any]:
    """Inspect git repositories or perform read/review actions (status, branches, diff, log, review_pr)."""
    from backend.brain.research_engine import llm_generate_with_fallback

    cfg = get_settings()
    target = _find_project(workspace_path, cfg)
    if target is None:
        return _project_not_found(workspace_path, cfg)
    act = (action or "status").strip().lower()

    def _git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args],
            cwd=str(target),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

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
    if act == "review_pr":
        diff_res = _git("diff", "HEAD~1..HEAD")
        diff_txt = (diff_res.stdout or "").strip() or (_git("diff").stdout or "").strip()
        if not diff_txt:
            return {"status": "SUCCESS", "review": "Working tree and HEAD diff are clean; no changes to review."}
        rev, model = await llm_generate_with_fallback(
            f"Perform a senior code/PR review on this git diff (bugs, security, edge cases, style):\n\n{diff_txt[:15000]}"
        )
        return {"status": "SUCCESS", "review": rev, "model_used": model}
    return {"status": "ERROR", "error": f"Unsupported git action '{action}' (use status, branches, log, diff, review_pr)."}


def dev_server_manage(action: str, workspace_path: str = "", command: str = "", port: int = 3000) -> dict[str, Any]:
    """Start, stop, or inspect local dev servers (actions: status, start, stop). command must be a package script like 'npm run dev'."""
    act = (action or "status").strip().lower()
    cfg = get_settings()
    if act == "status":
        out = []
        for k, entry in list(_DEV_SERVERS.items()):
            proc = entry["proc"]
            out.append({"workspace": k, "running": proc.poll() is None, "pid": proc.pid, "port": entry["port"]})
        return {"status": "SUCCESS", "servers": out}

    target = _find_project(workspace_path, cfg)
    if target is None:
        return _project_not_found(workspace_path, cfg)
    key = str(target)

    if act == "stop":
        entry = _DEV_SERVERS.pop(key, None)
        if entry is None:
            return {"status": "SUCCESS", "stopped": False, "message": "No tracked server running."}
        entry["proc"].terminate()
        return {"status": "SUCCESS", "stopped": True, "pid": entry["proc"].pid}

    if act == "start":
        cmd = (command or "").strip() or ("npm run dev" if (target / "package.json").is_file() else "")
        if not cmd:
            return {"status": "ERROR", "error": "No package.json found, so there is no dev server script to start."}
        argv = _package_script_argv(cmd)
        if argv is None:
            return {"status": "DENIED", "error": _NEEDS_APPROVAL_MSG}
        proc = subprocess.Popen(
            argv,
            cwd=str(target),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        _DEV_SERVERS[key] = {"proc": proc, "port": port, "command": cmd}
        return {"status": "SUCCESS", "started": True, "pid": proc.pid, "url": f"http://localhost:{port}"}

    return {"status": "ERROR", "error": "Supported actions: status, start, stop."}
