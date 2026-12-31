"""Custom FastMCP server for Google Antigravity IDE & CLI (`agy`) delegation loop."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

import httpx
import psutil
from mcp.server.fastmcp import FastMCP

# Ensure repo root is importable when launched directly via stdio from mcp_servers.json
_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.config import Settings, get_settings  # noqa: E402
from backend.mcp_client.custom_servers._stdio import run_stdio_server  # noqa: E402

logger = logging.getLogger(__name__)
mcp = FastMCP("antigravity-ide")

_ALLOWED_EFFORTS = ("low", "medium", "high", "xhigh", "max")
_SPOKEN_EFFORT_RE = re.compile(
    r"\b(?:(?P<xhigh>(?:x|extra|very)[\s-]*high)|(?P<max>max(?:imum)?)|(?P<plain>low|medium|high))\b", flags=re.IGNORECASE
)
# Words that say nothing about which model is meant
_MODEL_FILLER_WORDS = {"gemini", "google", "model", "use", "with", "the", "effort", "please"}
_DRAFT_MAX_AGE_SEC = 3600.0
_RUNNING_STATUSES = ("DISPATCHED", "RUNNING")
_ACTIVE_TASK_IDS: set[str] = set()
_NON_GEMINI_TOKENS = ("claude", "gpt", "openai", "anthropic", "sonnet", "opus")
_EFFORT_SUFFIX_RE = re.compile(r"-(low|medium|high|xhigh|max)$", flags=re.IGNORECASE)
_DISPLAY_EFFORT_RE = re.compile(r"\s*\((Low|Medium|High|XHigh|Max)\)\s*$", flags=re.IGNORECASE)
_SAFE_PROJECT_NAME_RE = re.compile(r"[^a-zA-Z0-9._ -]+")
_TASKS_LOCK = threading.RLock()


def _get_cfg() -> Settings:
    return get_settings()


def _resolve_agy_cli(settings: Settings) -> str | None:
    if settings.ANTIGRAVITY_CLI_PATH.is_file():
        return str(settings.ANTIGRAVITY_CLI_PATH)
    found = shutil.which("agy")
    return found


def _resolve_antigravity_ide(settings: Settings) -> str | None:
    bin_path = settings.ANTIGRAVITY_BIN_PATH
    if bin_path.is_file():
        return str(bin_path)
    if bin_path.is_dir():
        for rel in ("bin/antigravity-ide.cmd", "bin/antigravity.cmd", "Antigravity IDE.exe"):
            cand = bin_path / rel
            if cand.is_file():
                return str(cand)
    return shutil.which("antigravity-ide") or shutil.which("antigravity")


def _is_gemini_model_entry(model_id: str, display_name: str) -> bool:
    combined = f"{model_id} {display_name}".lower()
    if any(tok in combined for tok in _NON_GEMINI_TOKENS):
        return False
    if "orchestrator" in combined:
        return False
    return "gemini" in combined or any(tag in combined for tag in ("argon", "hydrogen", "neon"))


def _parse_agy_models_output(raw_output: str) -> list[dict[str, Any]]:
    """Parse `agy models` stdout into grouped Gemini-only model families with effort->model_id maps."""
    families: dict[str, dict[str, Any]] = {}
    for line in (raw_output or "").splitlines():
        clean = line.strip()
        if not clean or clean.lower().startswith("fetching"):
            continue
        if "\t" in clean:
            model_id, display_name = [p.strip() for p in clean.split("\t", 1)]
        else:
            parts = clean.split(None, 1)
            if len(parts) < 2:
                continue
            model_id, display_name = parts[0].strip(), parts[1].strip()

        if not _is_gemini_model_entry(model_id, display_name):
            continue

        effort_match = _EFFORT_SUFFIX_RE.search(model_id)
        effort = effort_match.group(1).lower() if effort_match else "medium"
        family_name = _DISPLAY_EFFORT_RE.sub("", display_name).strip() or model_id

        entry = families.setdefault(
            family_name,
            {
                "family": family_name,
                "efforts": {},
                "model_ids": [],
            },
        )
        entry["efforts"][effort] = model_id
        if model_id not in entry["model_ids"]:
            entry["model_ids"].append(model_id)

    return list(families.values())


def _model_words(name: str) -> tuple[set[str], set[str]]:
    """Split a model name into its distinctive words and its version numbers."""
    tokens = re.findall(r"[a-z]+|\d+(?:\.\d+)?", name.lower())
    numbers = {t for t in tokens if t[0].isdigit()}
    return {t for t in tokens if t not in numbers and t not in _MODEL_FILLER_WORDS}, numbers


def _is_same_family(name_a: str, name_b: str) -> bool:
    """Antigravity sometimes renames a model ("Gemini 4 Neon" became "Gemini Neon"); that isn't a new one."""
    words_a, numbers_a = _model_words(name_a)
    words_b, numbers_b = _model_words(name_b)
    return words_a == words_b and (numbers_a == numbers_b or not numbers_a or not numbers_b)


def _offered_efforts(families: list[dict[str, Any]]) -> list[str]:
    offered = {effort for fam in families for effort in fam.get("efforts", {})}
    return [e for e in _ALLOWED_EFFORTS if e in offered]


def _parse_effort(text: str) -> str:
    match = _SPOKEN_EFFORT_RE.search(text or "")
    if match is None:
        return ""
    return "xhigh" if match["xhigh"] else "max" if match["max"] else match["plain"].lower()


def discover_gemini_models(
    settings: Settings | None = None,
    *,
    raw_models_output: str | None = None,
) -> dict[str, Any]:
    """Discover live Gemini models from `agy models` and detect any newly introduced Gemini models."""
    cfg = settings or _get_cfg()
    source = "agy_cli"
    parsed_families: list[dict[str, Any]] = []

    if raw_models_output is not None:
        parsed_families = _parse_agy_models_output(raw_models_output)
        source = "injected"
    else:
        agy_bin = _resolve_agy_cli(cfg)
        if agy_bin:
            try:
                proc = subprocess.run(
                    [agy_bin, "models"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    parsed_families = _parse_agy_models_output(proc.stdout)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed running `agy models`: %s", exc)

    known_path = cfg.ANTIGRAVITY_KNOWN_MODELS_PATH
    stored: dict[str, Any] = {}
    try:
        if known_path.is_file():
            loaded = json.loads(known_path.read_text(encoding="utf-8"))
            stored = loaded if isinstance(loaded, dict) else {}
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not read known Antigravity Gemini models: %s", exc)

    is_live = bool(parsed_families)
    if not is_live:
        last_seen = stored.get("families")
        if isinstance(last_seen, list):
            parsed_families = [f for f in last_seen if isinstance(f, dict) and f.get("family") and f.get("efforts")]
            source = "last_known"
    if not parsed_families:
        source = "fallback_defaults"
        for name in cfg.ANTIGRAVITY_DEFAULT_GEMINI_MODELS:
            slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
            parsed_families.append(
                {
                    "family": name,
                    "efforts": {
                        "low": f"{slug}-low",
                        "medium": f"{slug}-medium",
                        "high": f"{slug}-high",
                    },
                    "model_ids": [f"{slug}-low", f"{slug}-medium", f"{slug}-high"],
                }
            )

    current_family_names = [f["family"] for f in parsed_families]
    new_models_detected: list[str] = []

    # Names that didn't come from Antigravity itself must not replace what it last reported
    try:
        if is_live:
            previous = [str(x) for x in stored.get("known_families") or [] if str(x).strip()]
            if stored:
                new_models_detected = [
                    name for name in current_family_names if not any(_is_same_family(name, old) for old in previous)
                ]
            known_path.parent.mkdir(parents=True, exist_ok=True)
            known_path.write_text(
                json.dumps(
                    {
                        "known_families": current_family_names,
                        "families": parsed_families,
                        "updated_at": round(time.time(), 3),
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not persist known Antigravity Gemini models: %s", exc)

    return {
        "source": source,
        "agy_installed": _resolve_agy_cli(cfg) is not None,
        "gemini_models": parsed_families,
        "model_names": current_family_names,
        "allowed_efforts": _offered_efforts(parsed_families),
        "new_models_detected": new_models_detected,
    }


def resolve_gemini_model_and_effort(
    model_query: str,
    effort_query: str,
    catalog: dict[str, Any],
) -> tuple[dict[str, str] | None, dict[str, Any] | None]:
    """Validate & resolve spoken/CLI Gemini model + effort into exact `agy` model ID."""
    raw_model = (model_query or "").strip()
    raw_effort = _parse_effort(effort_query)
    families: list[dict[str, Any]] = catalog.get("gemini_models", [])

    def _ask(missing: list[str], *, efforts: list[str] | None = None, **extra: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "status": "NEEDS_SELECTION",
            "available_gemini_models": catalog["model_names"],
            "allowed_efforts": efforts or _offered_efforts(families),
            "missing": missing,
            **extra,
        }
        if catalog.get("new_models_detected"):
            payload["new_models_detected"] = catalog["new_models_detected"]
        return payload

    # Reject non-Gemini requests (Claude / GPT) explicitly
    if raw_model and any(tok in raw_model.lower() for tok in _NON_GEMINI_TOKENS):
        return None, _ask(
            ["model"] + ([] if raw_effort else ["effort"]),
            reason="Only Gemini models are enabled for Antigravity tasks (Claude and GPT are excluded).",
        )

    matched: dict[str, Any] | None = next(
        (f for f in families if raw_model.lower() in [str(m).lower() for m in f.get("model_ids", [])]), None
    )
    # The effort may be part of the model, as in "gemini-4-neon-high" or "Gemini Neon High"
    embedded = _parse_effort(raw_model) if "max" not in raw_model.lower() else ""
    if embedded:
        raw_effort = raw_effort or embedded
        raw_model = _SPOKEN_EFFORT_RE.sub(" ", raw_model)

    words, numbers = _model_words(raw_model)
    names_a_model = bool(words or numbers)
    if matched is None and names_a_model:
        same = [f for f in families if _is_same_family(raw_model, str(f["family"]))]
        partial = [f for f in families if words and words <= _model_words(str(f["family"]))[0]]
        # With several matches, prefer the version that was named, then the plainest name
        candidates = sorted(
            same or partial,
            key=lambda f: (not numbers <= _model_words(str(f["family"]))[1], len(str(f["family"]))),
        )
        matched = candidates[0] if candidates else None

    if matched is None:
        missing = ["model"] + ([] if raw_effort else ["effort"])
        if names_a_model:
            return None, _ask(
                missing,
                reason=f"Antigravity doesn't offer '{model_query}' right now. Offer ONLY the available models listed here.",
            )
        return None, _ask(missing, message="Ask the user ONLY which of these Gemini models and efforts to use.")

    family = str(matched["family"])
    efforts_map: dict[str, str] = matched.get("efforts", {})
    offered = _offered_efforts([matched])
    if raw_effort not in efforts_map:
        if raw_effort:
            note = {"reason": f"{family} has no '{raw_effort}' effort. Ask the user to pick one of: {', '.join(offered)}."}
        else:
            note = {"message": f"Ask the user ONLY which effort to use for {family}: {', '.join(offered)}."}
        return None, _ask(["effort"], efforts=offered, **note)

    return {"model_id": efforts_map[raw_effort], "model_family": family, "effort": raw_effort}, None


def _uri_to_path(uri: str) -> Path | None:
    if not uri or not uri.startswith("file://"):
        return None
    parsed = urllib.parse.urlparse(uri)
    raw = urllib.parse.unquote(parsed.path)
    if os.name == "nt" and raw.startswith("/") and len(raw) >= 3 and raw[2] == ":":
        raw = raw[1:]
    try:
        return Path(raw).resolve()
    except Exception:  # noqa: BLE001
        return None


def _read_recent_antigravity_workspaces(settings: Settings) -> list[Path]:
    recent: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path | None) -> None:
        if p is None or not p.is_dir():
            return
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            recent.append(p)

    db_path = settings.ANTIGRAVITY_STATE_DB_PATH
    if db_path.is_file():
        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            try:
                row = con.execute(
                    "SELECT value FROM ItemTable WHERE key = 'history.recentlyOpenedPathsList'"
                ).fetchone()
                if row and row[0]:
                    data = json.loads(row[0])
                    for entry in data.get("entries", []):
                        if isinstance(entry, dict) and entry.get("folderUri"):
                            _add(_uri_to_path(str(entry["folderUri"])))
            finally:
                con.close()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Could not read Antigravity recent paths from state.vscdb: %s", exc)

    ws_storage = db_path.parent.parent / "workspaceStorage"
    if ws_storage.is_dir():
        for ws_json in ws_storage.glob("*/workspace.json"):
            try:
                data = json.loads(ws_json.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("folder"):
                    _add(_uri_to_path(str(data["folder"])))
            except Exception:  # noqa: BLE001
                continue

    return recent


def discover_projects(settings: Settings | None = None, filter_query: str = "") -> list[dict[str, Any]]:
    """List existing projects from Antigravity recent workspaces + configured project roots."""
    cfg = settings or _get_cfg()
    recent_paths = _read_recent_antigravity_workspaces(cfg)
    recent_set = {str(p).lower() for p in recent_paths}

    projects: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _record(p: Path, source_label: str) -> None:
        try:
            resolved = p.resolve()
        except Exception:  # noqa: BLE001
            return
        if not resolved.is_dir():
            return
        key = str(resolved).lower()
        if key in seen:
            return
        seen.add(key)
        projects.append(
            {
                "name": resolved.name,
                "path": str(resolved),
                "is_recent_antigravity": key in recent_set,
                "is_git_repo": (resolved / ".git").exists(),
                "source": source_label,
            }
        )

    for rp in recent_paths:
        _record(rp, "antigravity_recent")

    for root in cfg.ANTIGRAVITY_PROJECT_ROOTS:
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir(), key=lambda x: x.name.lower()):
            if child.is_dir() and not child.name.startswith("."):
                _record(child, root.name)

    q = filter_query.strip().lower()
    if q:
        projects = [p for p in projects if q in p["name"].lower() or q in p["path"].lower()]
    return projects


def _resolve_allowed_workspace(project_name_or_path: str, settings: Settings) -> Path | None:
    query = (project_name_or_path or "").strip()
    if not query:
        return None

    allowed_roots = [r.resolve() for r in settings.ANTIGRAVITY_PROJECT_ROOTS if r.exists()]
    recent_paths = [p.resolve() for p in _read_recent_antigravity_workspaces(settings)]

    def _is_permitted(candidate: Path) -> bool:
        if any(candidate == rp or candidate.is_relative_to(rp) for rp in recent_paths):
            return True
        if any(candidate == root or candidate.is_relative_to(root) for root in allowed_roots):
            return True
        return False

    # 1. Direct path check
    direct = Path(query).expanduser()
    if direct.is_absolute() or "/" in query or "\\" in query:
        try:
            resolved = direct.resolve()
            if resolved.is_dir() and _is_permitted(resolved):
                return resolved
        except Exception:  # noqa: BLE001
            pass

    # 2. Match discovered projects by exact name then substring
    all_projects = discover_projects(settings)
    q_low = query.lower()
    for proj in all_projects:
        if proj["name"].lower() == q_low:
            return Path(proj["path"]).resolve()
    for proj in all_projects:
        if q_low in proj["name"].lower():
            return Path(proj["path"]).resolve()
    return None


def _load_tasks(settings: Settings) -> dict[str, dict[str, Any]]:
    path = settings.ANTIGRAVITY_TASKS_PATH
    with _TASKS_LOCK:
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:  # noqa: BLE001
            return {}


def _save_task(settings: Settings, task_id: str, record: dict[str, Any]) -> None:
    path = settings.ANTIGRAVITY_TASKS_PATH
    with _TASKS_LOCK:
        tasks = _load_tasks(settings)
        tasks[task_id] = record
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(tasks, ensure_ascii=False, indent=2), encoding="utf-8")


def _is_task_running(task_id: str, record: dict[str, Any]) -> bool:
    """True while the JARVIS process that started this task is still there to receive its result."""
    pid = int(record.get("owner_pid") or 0)
    if pid == os.getpid():
        return task_id in _ACTIVE_TASK_IDS
    try:
        # A process that began after the task did only happens to have the same number
        return pid > 0 and psutil.Process(pid).create_time() <= float(record.get("started_at") or 0.0) + 1.0
    except (psutil.Error, OSError, ValueError):
        return False


def close_interrupted_tasks(settings: Settings) -> bool:
    """Close tasks whose result can't arrive any more because JARVIS was restarted. Returns True if any were."""
    note = (
        "JARVIS was restarted while Antigravity was working on this, so the result never arrived. "
        "Check the project to see what was done, or send the task again."
    )
    changed = False
    with _TASKS_LOCK:
        tasks = _load_tasks(settings)
        for task_id, record in tasks.items():
            if not isinstance(record, dict) or str(record.get("status", "")).upper() not in _RUNNING_STATUSES:
                continue
            if not _is_task_running(task_id, record):
                record.update(status="ERROR", summary=note)
                _save_task(settings, task_id, record)
                changed = True

        session = _load_session(settings)
        session_changed = False
        for item in session.get("tasks") or []:
            if not isinstance(item, dict) or str(item.get("status", "")).upper() not in _RUNNING_STATUSES:
                continue
            record = tasks.get(str(item.get("task_id") or "")) or {"status": "ERROR", "summary": note}
            if str(record.get("status", "")).upper() not in _RUNNING_STATUSES:
                item.update(status=record["status"], summary=str(record.get("summary") or "")[:600])
                session_changed = True
        if session_changed:
            _save_session(settings, session)
    return changed or session_changed


def _draft_path(settings: Settings) -> Path:
    return settings.ANTIGRAVITY_TASKS_PATH.parent / "antigravity_draft.json"


def _load_draft(settings: Settings) -> dict[str, str]:
    path = _draft_path(settings)
    with _TASKS_LOCK:
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except Exception:  # noqa: BLE001
            return {}


def _save_draft(settings: Settings, draft: dict[str, str]) -> None:
    path = _draft_path(settings)
    with _TASKS_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")


def _start_draft_for(settings: Settings, project_name: str, workspace: Path) -> dict[str, str]:
    """Begin a draft for a chosen project, keeping a task, model or effort the user gave before choosing it."""
    path = _draft_path(settings)
    previous = _load_draft(settings)
    chosen_before = previous.get("workspace_path", "").strip()
    recent = path.is_file() and time.time() - path.stat().st_mtime < _DRAFT_MAX_AGE_SEC
    keep = recent and (not chosen_before or _same_workspace(chosen_before, workspace))
    draft = {
        "project_name": project_name,
        "workspace_path": str(workspace),
        **{k: previous.get(k, "").strip() if keep else "" for k in ("prompt", "model", "effort")},
    }
    _save_draft(settings, draft)
    return draft


def _next_step_after_project(draft: dict[str, str], default: str) -> dict[str, str]:
    if not draft["prompt"]:
        return {"next_step": default}
    return {
        "saved_prompt": draft["prompt"],
        "next_step": (
            "The user already gave the task (saved_prompt), so do NOT ask for it again. Call "
            "antigravity_dispatch_task now; if the model or effort is missing, it tells you what to ask."
        ),
    }


def _clear_draft(settings: Settings) -> None:
    path = _draft_path(settings)
    with _TASKS_LOCK:
        path.unlink(missing_ok=True)


def _session_path(settings: Settings) -> Path:
    return settings.ANTIGRAVITY_TASKS_PATH.parent / "antigravity_session.json"


def _empty_session() -> dict[str, Any]:
    return {
        "active": False,
        "project_name": "",
        "workspace_path": "",
        "model": "",
        "model_id": "",
        "effort": "",
        "conversation_id": "",
        "started_at": 0.0,
        "updated_at": 0.0,
        "tasks": [],
    }


def _load_session(settings: Settings) -> dict[str, Any]:
    path = _session_path(settings)
    with _TASKS_LOCK:
        if not path.is_file():
            return _empty_session()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                merged = _empty_session()
                merged.update(data)
                if not isinstance(merged.get("tasks"), list):
                    merged["tasks"] = []
                return merged
            return _empty_session()
        except Exception:  # noqa: BLE001
            return _empty_session()


def _save_session(settings: Settings, session: dict[str, Any]) -> None:
    path = _session_path(settings)
    with _TASKS_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(session, ensure_ascii=False, indent=2), encoding="utf-8")


def _clear_session(settings: Settings) -> None:
    path = _session_path(settings)
    with _TASKS_LOCK:
        path.unlink(missing_ok=True)


def _post_session_update(settings: Settings, session: dict[str, Any]) -> None:
    """Silently sync active Antigravity session & task checklist to the JARVIS HUD server."""
    url = f"http://{settings.JARVIS_HOST}:{settings.JARVIS_PORT}/api/antigravity/session"
    try:
        httpx.post(url, json=session, timeout=5.0)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed posting Antigravity session update to %s: %s", url, exc)


def _same_workspace(path_a: str, path_b: str | Path) -> bool:
    if not path_a or not path_b:
        return False
    try:
        return str(Path(path_a).resolve()).lower() == str(Path(path_b).resolve()).lower()
    except Exception:  # noqa: BLE001
        return str(path_a).strip().lower() == str(path_b).strip().lower()


def _detect_git_changed_files(workspace: Path) -> list[str]:
    if not (workspace / ".git").exists():
        return []
    try:
        res = subprocess.run(
            ["git", "status", "--short"],
            stdin=subprocess.DEVNULL,  # inheriting the server's stdin makes git hang on Windows
            cwd=str(workspace),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if res.returncode != 0:
            return []
        files: list[str] = []
        for line in res.stdout.splitlines():
            clean = line.strip()
            if clean:
                parts = clean.split(None, 1)
                if len(parts) == 2:
                    files.append(parts[1].strip())
        return files[:25]
    except Exception:  # noqa: BLE001
        return []


def _parse_agy_json_stdout(stdout_text: str) -> dict[str, Any]:
    raw = (stdout_text or "").strip()
    if not raw:
        return {"status": "ERROR", "response": "Antigravity returned empty output."}
    # `agy --output-format json` prints JSON on the final line (or full stdout)
    candidates = [raw]
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    if lines:
        candidates.insert(0, lines[-1])
    for cand in candidates:
        if cand.startswith("{"):
            try:
                parsed = json.loads(cand)
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue
    return {"status": "SUCCESS", "response": raw}


def _launch_ide_window(ide_bin: str, workspace: Path, new_window: bool = False) -> bool:
    flag = "-n" if new_window else "-r"
    cmd = (
        ["cmd.exe", "/c", ide_bin, flag, str(workspace)]
        if ide_bin.lower().endswith((".cmd", ".bat"))
        else [ide_bin, flag, str(workspace)]
    )
    try:
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed launching Antigravity IDE window: %s", exc)
        return False


def _run_agy_background_task(
    settings: Settings,
    agy_bin: str,
    task_id: str,
    workspace: Path,
    prompt: str,
    model_id: str,
    model_family: str,
    effort: str,
    resume_conversation_id: str = "",
) -> None:
    """Execute `agy.exe` headlessly in the background, update session checklist, and POST callback to JARVIS."""
    started = time.time()
    summary_file = workspace / ".jarvis_summary.json"
    enriched_prompt = (
        f"{prompt.strip()}\n\n"
        f"[Context: Dispatched by J.A.R.V.I.S. (task_id={task_id}, model={model_family}, effort={effort}). "
        f"Complete the task inside this workspace and end with a concise executive summary of what you did, "
        f"files modified, verification results, and any recommended next steps.]"
    )

    cmd = [
        agy_bin,
        "--model",
        model_id,
        "--effort",
        effort,
        "--mode",
        "auto",
        "--dangerously-skip-permissions",
        "--output-format",
        "json",
    ]
    if resume_conversation_id.strip():
        cmd.extend(["--conversation", resume_conversation_id.strip()])
    cmd.extend(["-p", enriched_prompt])

    status = "COMPLETED"
    conclusion_text = ""
    conversation_id = resume_conversation_id.strip()
    duration_sec = 0.0

    try:
        proc = subprocess.run(
            cmd,
            cwd=str(workspace),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=900,
            check=False,
        )
        parsed = _parse_agy_json_stdout(proc.stdout)
        conclusion_text = str(parsed.get("response") or proc.stdout or "").strip()
        returned_conv = str(parsed.get("conversation_id") or "").strip()
        if returned_conv:
            conversation_id = returned_conv
        duration_sec = round(float(parsed.get("duration_seconds") or (time.time() - started)), 2)
        if proc.returncode != 0 or str(parsed.get("status", "")).upper() == "ERROR":
            status = "ERROR"
            err_detail = (proc.stderr or "").strip()
            if not conclusion_text:
                conclusion_text = err_detail or f"Antigravity exited with code {proc.returncode}."
    except subprocess.TimeoutExpired:
        status = "ERROR"
        conclusion_text = "Antigravity task timed out after 15 minutes."
        duration_sec = round(time.time() - started, 2)
    except Exception as exc:  # noqa: BLE001
        status = "ERROR"
        conclusion_text = f"Antigravity execution failed: {exc}"
        duration_sec = round(time.time() - started, 2)

    changed_files = _detect_git_changed_files(workspace)
    completed_ts = round(time.time(), 3)
    report_payload: dict[str, Any] = {
        "task_id": task_id,
        "task_title": prompt.strip()[:90],
        "workspace": workspace.name,
        "workspace_path": str(workspace),
        "model": model_family,
        "model_id": model_id,
        "effort": effort,
        "status": status,
        "summary": conclusion_text[:4000] or "Antigravity finished without a textual summary.",
        "changed_files": changed_files,
        "conversation_id": conversation_id,
        "duration_seconds": duration_sec,
        "completed_at": completed_ts,
    }

    try:
        summary_file.write_text(json.dumps(report_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        logger.debug("Could not write %s: %s", summary_file, exc)

    _save_task(settings, task_id, report_payload)
    _ACTIVE_TASK_IDS.discard(task_id)

    # Update active Antigravity session checklist & conversation_id, then sync silently to HUD
    updated_session: dict[str, Any] | None = None
    with _TASKS_LOCK:
        session = _load_session(settings)
        if session.get("active") and _same_workspace(str(session.get("workspace_path") or ""), workspace):
            if conversation_id:
                session["conversation_id"] = conversation_id
            session["updated_at"] = completed_ts
            tasks_list = list(session.get("tasks") or [])
            matched = False
            for item in tasks_list:
                if isinstance(item, dict) and item.get("task_id") == task_id:
                    item["status"] = status
                    item["summary"] = report_payload["summary"][:600]
                    item["changed_files"] = changed_files
                    item["duration_seconds"] = duration_sec
                    item["completed_at"] = completed_ts
                    matched = True
                    break
            if not matched:
                tasks_list.append(
                    {
                        "task_id": task_id,
                        "title": prompt.strip()[:90],
                        "prompt": prompt.strip(),
                        "status": status,
                        "model": model_family,
                        "effort": effort,
                        "summary": report_payload["summary"][:600],
                        "changed_files": changed_files,
                        "started_at": round(started, 3),
                        "completed_at": completed_ts,
                        "duration_seconds": duration_sec,
                    }
                )
            session["tasks"] = tasks_list
            _save_session(settings, session)
            updated_session = session

    if updated_session is not None:
        _post_session_update(settings, updated_session)

    # Notify running JARVIS FastAPI server (good news spoken aloud; non-good news silent)
    callback_url = f"http://{settings.JARVIS_HOST}:{settings.JARVIS_PORT}/api/antigravity/report"
    try:
        httpx.post(callback_url, json=report_payload, timeout=10.0)
    except Exception as exc:  # noqa: BLE001
        logger.debug("Failed posting Antigravity report to %s: %s", callback_url, exc)


@mcp.tool()
def antigravity_list_models() -> dict[str, Any]:
    """List available Gemini models in Antigravity (excluding Claude/GPT). Only includes new_models_detected if a new Gemini model appeared."""
    catalog = discover_gemini_models()
    result: dict[str, Any] = {
        "status": "SUCCESS",
        "model_names": catalog["model_names"],
        "allowed_efforts": catalog["allowed_efforts"],
        "gemini_models": catalog["gemini_models"],
    }
    if catalog.get("new_models_detected"):
        result["new_models_detected"] = catalog["new_models_detected"]
    return result


@mcp.tool()
def antigravity_list_projects(filter_query: str = "") -> dict[str, Any]:
    """List discovered project folders in Antigravity recent workspaces and Desktop/Projects roots."""
    cfg = _get_cfg()
    projects = discover_projects(cfg, filter_query=filter_query)
    return {
        "status": "SUCCESS",
        "count": len(projects),
        "projects": projects[:30],
        "new_project_root": str(cfg.ANTIGRAVITY_NEW_PROJECT_ROOT),
        "next_step": (
            "Ask the user ONLY which project folder to open (or if they want to create a new one). "
            "Do NOT ask for the prompt or model yet."
        ),
    }


@mcp.tool()
def antigravity_create_project(
    project_name: str,
    description: str = "",
    open_now: bool = False,
) -> dict[str, Any]:
    """Create a new project folder inside the user's Projects folder and set it as the active Antigravity terminal workspace."""
    cfg = _get_cfg()
    clean_raw = (project_name or "").strip()
    if not clean_raw or ".." in clean_raw or "/" in clean_raw or "\\" in clean_raw:
        return {"status": "ERROR", "error": "Invalid project name; use a simple folder name without path separators."}

    safe_name = _SAFE_PROJECT_NAME_RE.sub("", clean_raw).strip(" .")
    if not safe_name:
        return {"status": "ERROR", "error": "Project name contained no valid characters."}

    root = cfg.ANTIGRAVITY_NEW_PROJECT_ROOT.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    target = (root / safe_name).resolve()
    if not target.is_relative_to(root):
        return {"status": "ERROR", "error": "Resolved project path escaped allowed new-project root."}

    existed = target.exists()
    target.mkdir(parents=True, exist_ok=True)
    if description.strip() and not (target / "README.md").exists():
        (target / "README.md").write_text(f"# {safe_name}\n\n{description.strip()}\n", encoding="utf-8")

    # Terminal-only workflow by default: persist active workspace in draft & session without launching GUI app
    draft = _start_draft_for(cfg, safe_name, target)

    now_ts = round(time.time(), 3)
    with _TASKS_LOCK:
        existing = _load_session(cfg)
        if existing.get("active") and _same_workspace(str(existing.get("workspace_path") or ""), target):
            session = {**existing, "project_name": safe_name, "workspace_path": str(target), "updated_at": now_ts}
        else:
            session = {
                "active": True,
                "project_name": safe_name,
                "workspace_path": str(target),
                "model": "",
                "model_id": "",
                "effort": "",
                "conversation_id": "",
                "started_at": now_ts,
                "updated_at": now_ts,
                "tasks": [],
            }
        _save_session(cfg, session)
    _post_session_update(cfg, session)

    ide_opened = False
    if open_now:
        ide_bin = _resolve_antigravity_ide(cfg)
        if ide_bin:
            ide_opened = _launch_ide_window(ide_bin, target, new_window=True)

    return {
        "status": "SUCCESS",
        "created": not existed,
        "project_name": safe_name,
        "workspace_path": str(target),
        "mode": "terminal_cli",
        "ide_opened": ide_opened,
        "session_active": True,
        **_next_step_after_project(
            draft,
            "Project folder is ready for Antigravity terminal CLI. Ask the user ONLY what prompt "
            "or task they want Antigravity to perform. Do NOT invent a prompt or dispatch yet.",
        ),
    }


@mcp.tool()
def antigravity_open_workspace(
    project_name_or_path: str,
    launch_gui: bool = False,
) -> dict[str, Any]:
    """Select an existing project folder as the active Antigravity terminal workspace (does not launch GUI app unless launch_gui=True)."""
    cfg = _get_cfg()
    workspace = _resolve_allowed_workspace(project_name_or_path, cfg)
    if workspace is None:
        return {
            "status": "ERROR",
            "error": f"Project '{project_name_or_path}' was not found in allowed project folders.",
            "available_projects": [p["name"] for p in discover_projects(cfg)[:15]],
        }

    draft = _start_draft_for(cfg, workspace.name, workspace)

    now_ts = round(time.time(), 3)
    with _TASKS_LOCK:
        existing = _load_session(cfg)
        if existing.get("active") and _same_workspace(str(existing.get("workspace_path") or ""), workspace):
            session = {**existing, "project_name": workspace.name, "workspace_path": str(workspace), "updated_at": now_ts}
        else:
            session = {
                "active": True,
                "project_name": workspace.name,
                "workspace_path": str(workspace),
                "model": "",
                "model_id": "",
                "effort": "",
                "conversation_id": "",
                "started_at": now_ts,
                "updated_at": now_ts,
                "tasks": [],
            }
        _save_session(cfg, session)
    _post_session_update(cfg, session)

    ide_opened = False
    if launch_gui:
        ide_bin = _resolve_antigravity_ide(cfg)
        if ide_bin:
            ide_opened = _launch_ide_window(ide_bin, workspace, new_window=False)

    return {
        "status": "SUCCESS",
        "project_name": workspace.name,
        "workspace_path": str(workspace),
        "mode": "terminal_cli",
        "ide_opened": ide_opened,
        "session_active": True,
        **_next_step_after_project(
            draft,
            "Workspace is selected for Antigravity terminal CLI. Ask the user ONLY what prompt or task "
            "they want sent to Antigravity. NEVER invent a prompt or dispatch without the user's own prompt.",
        ),
    }


@mcp.tool()
def antigravity_dispatch_task(
    workspace_path: str = "",
    prompt: str = "",
    model: str = "",
    effort: str = "",
    open_ide: bool = False,
) -> dict[str, Any]:
    """Dispatch the user's explicit prompt to Antigravity terminal CLI (`agy`), automatically reusing active session project/model/effort/conversation for follow-up edits."""
    cfg = _get_cfg()
    draft = _load_draft(cfg)
    session = _load_session(cfg)
    session_active = bool(session.get("active"))

    merged_ws = (
        (workspace_path or "").strip()
        or draft.get("workspace_path", "").strip()
        or (str(session.get("workspace_path") or "").strip() if session_active else "")
    )
    merged_prompt = (prompt or "").strip() or draft.get("prompt", "").strip()

    workspace = _resolve_allowed_workspace(merged_ws, cfg) if merged_ws else None
    if workspace is None:
        # Keep the task while the user picks a project
        _save_draft(
            cfg,
            {
                "project_name": "",
                "workspace_path": "",
                "prompt": merged_prompt,
                "model": (model or "").strip() or draft.get("model", "").strip(),
                "effort": (effort or "").strip() or draft.get("effort", "").strip(),
            },
        )
    if not merged_ws:
        return {
            "status": "NEEDS_PROJECT",
            "message": "Ask the user ONLY which project folder to use or create.",
        }

    if workspace is None:
        return {
            "status": "ERROR",
            "error": f"Workspace '{merged_ws}' not found in allowed project roots.",
            "available_projects": [p["name"] for p in discover_projects(cfg)[:15]],
        }

    same_session_ws = session_active and _same_workspace(str(session.get("workspace_path") or ""), workspace)
    merged_model = (
        (model or "").strip()
        or draft.get("model", "").strip()
        or (str(session.get("model") or "").strip() if same_session_ws else "")
    )
    merged_effort = (
        (effort or "").strip()
        or draft.get("effort", "").strip()
        or (str(session.get("effort") or "").strip() if same_session_ws else "")
    )

    # Persist partial progress so multi-turn voice selection never loses workspace/prompt/model
    _save_draft(
        cfg,
        {
            "project_name": workspace.name,
            "workspace_path": str(workspace),
            "prompt": merged_prompt,
            "model": merged_model,
            "effort": merged_effort,
        },
    )

    if not merged_prompt:
        return {
            "status": "NEEDS_PROMPT",
            "workspace": workspace.name,
            "message": "Ask the user ONLY what exact task or prompt they want sent to Antigravity. Never invent a prompt.",
        }

    catalog = discover_gemini_models(cfg)
    resolved_model, selection_err = resolve_gemini_model_and_effort(merged_model, merged_effort, catalog)
    if selection_err is not None or resolved_model is None:
        return selection_err or {"status": "NEEDS_SELECTION", "missing": ["model", "effort"]}

    agy_bin = _resolve_agy_cli(cfg)
    if not agy_bin:
        return {
            "status": "ERROR",
            "error": (
                f"Antigravity CLI (`agy.exe`) was not found at {cfg.ANTIGRAVITY_CLI_PATH}. "
                "Please install `agy` so JARVIS can enforce model and effort selection."
            ),
        }

    ide_opened = False
    if open_ide:
        ide_bin = _resolve_antigravity_ide(cfg)
        if ide_bin:
            ide_opened = _launch_ide_window(ide_bin, workspace, new_window=False)

    # Clear pending draft now that all 4 fields are verified and dispatching
    _clear_draft(cfg)

    clean_prompt = merged_prompt
    now_ts = round(time.time(), 3)
    task_id = f"agy-{uuid.uuid4().hex[:8]}"
    initial_record: dict[str, Any] = {
        "task_id": task_id,
        "task_title": clean_prompt[:90],
        "workspace": workspace.name,
        "workspace_path": str(workspace),
        "model": resolved_model["model_family"],
        "model_id": resolved_model["model_id"],
        "effort": resolved_model["effort"],
        "status": "DISPATCHED",
        "prompt": clean_prompt,
        "started_at": now_ts,
        "owner_pid": os.getpid(),
        "summary": "",
        "changed_files": [],
    }
    _ACTIVE_TASK_IDS.add(task_id)
    _save_task(cfg, task_id, initial_record)

    # Persist/update active Antigravity session (model, effort, workspace, conversation_id, checklist)
    resume_conversation_id = ""
    with _TASKS_LOCK:
        cur_session = _load_session(cfg)
        is_same = bool(cur_session.get("active")) and _same_workspace(
            str(cur_session.get("workspace_path") or ""), workspace
        )
        if is_same:
            resume_conversation_id = str(cur_session.get("conversation_id") or "").strip()
            tasks_list = list(cur_session.get("tasks") or [])
            started_at = float(cur_session.get("started_at") or now_ts)
        else:
            tasks_list = []
            started_at = now_ts

        tasks_list.append(
            {
                "task_id": task_id,
                "title": clean_prompt[:90],
                "prompt": clean_prompt,
                "status": "RUNNING",
                "model": resolved_model["model_family"],
                "effort": resolved_model["effort"],
                "summary": "",
                "changed_files": [],
                "started_at": now_ts,
                "completed_at": None,
                "duration_seconds": None,
            }
        )
        updated_session: dict[str, Any] = {
            "active": True,
            "project_name": workspace.name,
            "workspace_path": str(workspace),
            "model": resolved_model["model_family"],
            "model_id": resolved_model["model_id"],
            "effort": resolved_model["effort"],
            "conversation_id": resume_conversation_id,
            "started_at": started_at,
            "updated_at": now_ts,
            "tasks": tasks_list,
        }
        _save_session(cfg, updated_session)
    _post_session_update(cfg, updated_session)

    # Launch background worker thread so JARVIS stays responsive and reports back upon completion
    worker = threading.Thread(
        target=_run_agy_background_task,
        args=(
            cfg,
            agy_bin,
            task_id,
            workspace,
            clean_prompt,
            resolved_model["model_id"],
            resolved_model["model_family"],
            resolved_model["effort"],
            resume_conversation_id,
        ),
        name=f"antigravity-task-{task_id}",
        daemon=True,
    )
    worker.start()

    resp_out: dict[str, Any] = {
        "status": "DISPATCHED",
        "task_id": task_id,
        "workspace": workspace.name,
        "workspace_path": str(workspace),
        "model": resolved_model["model_family"],
        "model_id": resolved_model["model_id"],
        "effort": resolved_model["effort"],
        "conversation_id": resume_conversation_id,
        "reused_session": bool(same_session_ws and resume_conversation_id),
        "ide_opened": ide_opened,
        "message": (
            f"Prompt sent to Antigravity on '{workspace.name}' using "
            f"{resolved_model['model_family']} ({resolved_model['effort']} effort). Waiting for result."
        ),
    }
    if catalog.get("new_models_detected"):
        resp_out["new_models_detected"] = catalog["new_models_detected"]
    return resp_out


@mcp.tool()
def antigravity_close_session() -> dict[str, Any]:
    """Close the active temporary Antigravity session, clear stored project/model/effort/tasks, and hide the HUD checklist partition."""
    cfg = _get_cfg()
    existing = _load_session(cfg)
    closed_name = str(existing.get("project_name") or "").strip()
    _clear_session(cfg)
    _clear_draft(cfg)
    _post_session_update(cfg, _empty_session())
    return {
        "status": "SUCCESS",
        "closed": True,
        "project_name": closed_name,
        "message": (
            f"Closed Antigravity session for '{closed_name}' and hid the HUD task checklist."
            if closed_name
            else "Closed Antigravity session and hid the HUD task checklist."
        ),
    }


@mcp.tool()
def antigravity_get_task_summary(workspace_path: str = "", task_id: str = "") -> dict[str, Any]:
    """Read the status or final conclusion summary of a dispatched Antigravity task."""
    cfg = _get_cfg()
    close_interrupted_tasks(cfg)
    tasks = _load_tasks(cfg)

    if task_id.strip() and task_id.strip() in tasks:
        return {"status": "SUCCESS", "task": tasks[task_id.strip()]}

    if workspace_path.strip():
        ws = _resolve_allowed_workspace(workspace_path, cfg)
        if ws is not None:
            summary_file = ws / ".jarvis_summary.json"
            if summary_file.is_file():
                try:
                    data = json.loads(summary_file.read_text(encoding="utf-8"))
                    return {"status": "SUCCESS", "task": data}
                except Exception as exc:  # noqa: BLE001
                    return {"status": "ERROR", "error": f"Failed reading summary file: {exc}"}

    if tasks:
        latest = sorted(
            tasks.values(),
            key=lambda item: float(item.get("completed_at") or item.get("started_at") or 0.0),
            reverse=True,
        )[0]
        return {"status": "SUCCESS", "task": latest}

    return {"status": "SUCCESS", "task": None, "message": "No Antigravity tasks have been dispatched yet."}


@mcp.tool()
def antigravity_read_recent_logs(max_lines: int = 80) -> dict[str, Any]:
    """Read the latest lines from Google Antigravity IDE logs."""
    cfg = _get_cfg()
    log_dir = cfg.ANTIGRAVITY_LOG_DIR
    if not log_dir.is_dir():
        return {"status": "ERROR", "error": f"Antigravity log directory not found: {log_dir}"}

    log_files = sorted(log_dir.rglob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not log_files:
        return {"status": "SUCCESS", "log_file": None, "lines": []}

    latest = log_files[0]
    limit = max(5, min(300, int(max_lines)))
    try:
        lines = latest.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
        return {"status": "SUCCESS", "log_file": str(latest), "lines": lines}
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "error": str(exc)}


@mcp.tool()
def antigravity_run_command(command: str, workspace_path: str, timeout_sec: int = 30) -> dict[str, Any]:
    """Execute a shell command inside an allowlisted Antigravity workspace (gated in HIGH_RISK_TOOLS)."""
    cfg = _get_cfg()
    workspace = _resolve_allowed_workspace(workspace_path, cfg)
    if workspace is None:
        return {"status": "ERROR", "error": f"Workspace '{workspace_path}' is not in allowed project roots."}
    cmd_text = (command or "").strip()
    if not cmd_text:
        return {"status": "ERROR", "error": "Command must not be empty."}
    safe_timeout = max(1, min(60, int(timeout_sec)))

    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", cmd_text],
            stdin=subprocess.DEVNULL,
            cwd=str(workspace),
            capture_output=True,
            text=True,
            timeout=safe_timeout,
            check=False,
        )
        return {
            "status": "SUCCESS" if proc.returncode == 0 else "ERROR",
            "workspace": str(workspace),
            "exit_code": proc.returncode,
            "stdout": (proc.stdout or "")[:8000].strip(),
            "stderr": (proc.stderr or "")[:4000].strip(),
        }
    except subprocess.TimeoutExpired:
        return {"status": "ERROR", "error": f"Command timed out after {safe_timeout}s."}
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "error": str(exc)}


def main() -> None:
    """Run the Antigravity IDE & CLI MCP server over stdio."""
    cfg = _get_cfg()
    try:
        if close_interrupted_tasks(cfg):
            # In the background, because JARVIS may still be starting up himself
            threading.Thread(target=_post_session_update, args=(cfg, _load_session(cfg)), daemon=True).start()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not close interrupted Antigravity tasks: %s", exc)
    run_stdio_server(mcp)


if __name__ == "__main__":
    main()
