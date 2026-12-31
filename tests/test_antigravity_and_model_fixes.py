"""Regression tests for bugs 26-34 in BUG_REPORT.md: Antigravity tasks, agents and AI models."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from backend.brain.memory import ConversationMemory, PersistentMemoryStore
from backend.brain.prompts import JARVIS_SYSTEM_PROMPT
from backend.brain.router import HybridBrainRouter
from backend.config import Settings
from backend.mcp_client.custom_servers import antigravity_mcp as agy
from backend.mcp_client.custom_servers import dev_tools_helper
from backend.mcp_client.manager import _normalize_parameters_schema

# What `agy models` printed on 31 December 2026
_LIVE_MODELS = "Fetching available models...\n" + "".join(
    f"{slug}-{effort}\t{name} ({label})\n"
    for slug, name, efforts in (
        ("gemini-4-neon", "Gemini Neon", ("high", "xhigh", "medium", "low")),
        ("gemini-4-carbon", "Gemini Carbon", ("medium", "high", "low")),
        ("gemini-helium", "Gemini Helium", ("high", "xhigh", "medium", "low")),
        ("gemini-4-hydrogen", "Gemini Hydrogen", ("high", "xhigh", "medium", "low")),
        ("claude-opus-5-5", "Claude Opus 5.5", ("high",)),
    )
    for effort in efforts
    for label in ({"xhigh": "XHigh"}.get(effort, effort.title()),)
)


@pytest.fixture
def cfg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Settings:
    root = tmp_path / "Projects"
    for name in ("shop", "blog"):
        (root / name).mkdir(parents=True)
    settings = Settings(
        _env_file=None,
        JARVIS_PORT=1,  # nothing listens here
        ANTIGRAVITY_PROJECT_ROOTS=[root],
        ANTIGRAVITY_NEW_PROJECT_ROOT=root,
        ANTIGRAVITY_STATE_DB_PATH=tmp_path / "none" / "a" / "state.vscdb",
        ANTIGRAVITY_TASKS_PATH=tmp_path / "data" / "tasks.json",
        ANTIGRAVITY_KNOWN_MODELS_PATH=tmp_path / "data" / "models.json",
    )
    real_discover = agy.discover_gemini_models
    monkeypatch.setattr(agy, "_get_cfg", lambda: settings)
    monkeypatch.setattr(agy, "_post_session_update", lambda *_a: None)
    monkeypatch.setattr(agy, "_resolve_agy_cli", lambda _cfg: "fake-agy.exe")
    monkeypatch.setattr(agy, "discover_gemini_models", lambda c=None: real_discover(settings, raw_models_output=_LIVE_MODELS))
    monkeypatch.setattr(dev_tools_helper, "get_settings", lambda: settings)
    return settings


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Any, ...]]:
    calls: list[tuple[Any, ...]] = []
    monkeypatch.setattr(agy, "_run_agy_background_task", lambda *args: calls.append(args))
    return calls


# Bug 26: the task was forgotten when it came before the project


@pytest.mark.parametrize("new_project", [True, False])
def test_task_given_before_the_project_is_kept(cfg: Settings, sent: list[Any], new_project: bool) -> None:
    first = agy.antigravity_dispatch_task(prompt="Add a dark mode", model="Neon")
    assert first["status"] == "NEEDS_PROJECT"
    chosen = agy.antigravity_create_project("fresh") if new_project else agy.antigravity_open_workspace("shop")
    assert chosen["saved_prompt"] == "Add a dark mode"
    assert "do NOT ask" in chosen["next_step"]
    done = agy.antigravity_dispatch_task(effort="high")
    assert done["status"] == "DISPATCHED"
    assert (done["workspace"], done["model_id"]) == ("fresh" if new_project else "shop", "gemini-4-neon-high")
    assert sent[0][4] == "Add a dark mode"


def test_task_survives_a_misheard_project_name(cfg: Settings) -> None:
    assert agy.antigravity_dispatch_task(workspace_path="shap", prompt="Fix the cart")["status"] == "ERROR"
    assert agy.antigravity_open_workspace("shop")["saved_prompt"] == "Fix the cart"


def test_an_unrelated_or_old_task_is_not_carried_over(cfg: Settings) -> None:
    agy.antigravity_open_workspace("shop")
    agy.antigravity_dispatch_task(prompt="Fix the cart")
    assert "saved_prompt" not in agy.antigravity_open_workspace("blog")

    agy._clear_draft(cfg)
    agy.antigravity_dispatch_task(prompt="Old idea")
    agy._clear_session(cfg)
    agy.antigravity_dispatch_task(prompt="Old idea")
    stale = time.time() - 7200
    os.utime(agy._draft_path(cfg), (stale, stale))
    assert "saved_prompt" not in agy.antigravity_create_project("later")


# Bug 27: a missing effort silently became the lowest one


@pytest.mark.parametrize(
    ("model", "effort", "expected"),
    [
        ("Neon", "xhigh", "gemini-4-neon-xhigh"),
        ("neon", "extra high", "gemini-4-neon-xhigh"),
        ("Gemini Helium X-High", "", "gemini-helium-xhigh"),
        ("gemini-4-hydrogen-xhigh", "", "gemini-4-hydrogen-xhigh"),
        ("Gemini 4 Neon", "high effort", "gemini-4-neon-high"),
        ("Carbon high", "high", "gemini-4-carbon-high"),
        ("use the carbon model", "Medium", "gemini-4-carbon-medium"),
    ],
)
def test_model_and_effort_are_matched_exactly(cfg: Settings, model: str, effort: str, expected: str) -> None:
    resolved, err = agy.resolve_gemini_model_and_effort(model, effort, agy.discover_gemini_models())
    assert err is None and resolved is not None
    assert resolved["model_id"] == expected


@pytest.mark.parametrize("effort", ["xhigh", "max"])
def test_an_effort_the_model_lacks_is_asked_about(cfg: Settings, effort: str) -> None:
    resolved, err = agy.resolve_gemini_model_and_effort("Carbon", effort, agy.discover_gemini_models())
    assert resolved is None and err is not None
    assert err["missing"] == ["effort"]
    assert err["allowed_efforts"] == ["low", "medium", "high"]
    assert effort in err["reason"]


@pytest.mark.parametrize(("model", "missing"), [("Gemini", ["model"]), ("high", ["model"]), ("Argon", ["model"]), ("", ["model"])])
def test_a_model_is_never_guessed(cfg: Settings, model: str, missing: list[str]) -> None:
    resolved, err = agy.resolve_gemini_model_and_effort(model, "high", agy.discover_gemini_models())
    assert resolved is None and err is not None
    assert err["missing"] == missing
    assert err["available_gemini_models"] == ["Gemini Neon", "Gemini Carbon", "Gemini Helium", "Gemini Hydrogen"]


def test_the_plain_model_wins_over_a_longer_name() -> None:
    raw = "g-neon-lite-high\tGemini Neon Lite (High)\ng-neon-high\tGemini Neon (High)\ng-5-neon-high\tGemini 5 Neon (High)\n"
    families = agy._parse_agy_models_output(raw)
    catalog = {"gemini_models": families, "model_names": [f["family"] for f in families]}
    for said, expected in (("neon", "g-neon-high"), ("neon lite", "g-neon-lite-high"), ("gemini 5 neon", "g-5-neon-high")):
        resolved, _err = agy.resolve_gemini_model_and_effort(said, "high", catalog)
        assert resolved is not None and resolved["model_id"] == expected


# Bug 28: outdated model names


def test_jarvis_has_no_model_names_to_offer_from_memory() -> None:
    for name in ("Argon", "Hydrogen", "Neon", "3.8 Flash"):
        assert name not in JARVIS_SYSTEM_PROMPT
    assert "available_gemini_models" in JARVIS_SYSTEM_PROMPT


def test_last_seen_models_are_used_when_agy_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    known = tmp_path / "models.json"
    known.write_text(json.dumps({"known_families": ["Gemini 4 Neon", "Gemini 4 Argon", "Gemini 4 Hydrogen"]}), encoding="utf-8")
    settings = Settings(_env_file=None, ANTIGRAVITY_KNOWN_MODELS_PATH=known)
    monkeypatch.setattr(agy, "_resolve_agy_cli", lambda _cfg: None)

    before = known.read_text(encoding="utf-8")
    assert agy.discover_gemini_models(settings)["source"] == "fallback_defaults"
    assert known.read_text(encoding="utf-8") == before  # a guess is never saved as fact

    live = agy.discover_gemini_models(settings, raw_models_output=_LIVE_MODELS)
    assert live["new_models_detected"] == ["Gemini Carbon", "Gemini Helium"]  # renamed models aren't new
    assert live["allowed_efforts"] == ["low", "medium", "high", "xhigh"]
    offline = agy.discover_gemini_models(settings)
    assert offline["source"] == "last_known"
    assert offline["gemini_models"] == live["gemini_models"]
    assert offline["new_models_detected"] == []


# Bug 29: a task stuck on "Working" after a restart


def _add_task(cfg: Settings, task_id: str, *, status: str = "DISPATCHED", **extra: Any) -> None:
    agy._save_task(cfg, task_id, {"task_id": task_id, "status": status, "started_at": time.time(), "summary": "", **extra})
    session = agy._load_session(cfg)
    session["active"] = True
    session["tasks"].append({"task_id": task_id, "status": "RUNNING", "summary": ""})
    agy._save_session(cfg, session)


def test_tasks_cut_off_by_a_restart_are_closed(cfg: Settings) -> None:
    ended = subprocess.Popen([sys.executable, "-c", ""], stdin=subprocess.DEVNULL)
    ended.wait()
    _add_task(cfg, "old-format")
    _add_task(cfg, "process-gone", owner_pid=ended.pid)
    _add_task(cfg, "pid-reused", owner_pid=os.getppid(), started_at=1000.0)
    _add_task(cfg, "finished", status="COMPLETED", summary="All done")
    with subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE) as alive:
        time.sleep(0.3)
        _add_task(cfg, "still-running", owner_pid=alive.pid)
        assert agy.close_interrupted_tasks(cfg) is True
        assert agy.close_interrupted_tasks(cfg) is False
        alive.communicate(b"\n")

    expected = {
        "old-format": "ERROR", "process-gone": "ERROR", "pid-reused": "ERROR",
        "finished": "COMPLETED", "still-running": "DISPATCHED",
    }  # fmt: skip
    assert {k: v["status"] for k, v in agy._load_tasks(cfg).items()} == expected
    shown = {t["task_id"]: t for t in agy._load_session(cfg)["tasks"]}
    assert shown["still-running"]["status"] == "RUNNING"
    assert shown["finished"] == {"task_id": "finished", "status": "COMPLETED", "summary": "All done"}
    assert "restarted" in shown["process-gone"]["summary"]


def test_a_task_that_is_really_running_is_left_alone(cfg: Settings, sent: list[Any]) -> None:
    res = agy.antigravity_dispatch_task(workspace_path="shop", prompt="x", model="Neon", effort="low")
    assert agy.antigravity_get_task_summary(task_id=res["task_id"])["task"]["status"] == "DISPATCHED"


# Bug 30: the coding agent fell back to JARVIS's own code


@pytest.mark.asyncio
async def test_coding_tools_never_pick_another_project(cfg: Settings) -> None:
    for name in ("no-such-project", ""):
        for res in (
            dev_tools_helper.code_map_repository(name),
            dev_tools_helper.code_run_checks(name),
            await dev_tools_helper.git_repo_tool("status", name),
            dev_tools_helper.dev_server_manage("start", name, "npm run dev"),
        ):
            assert res["status"] == "ERROR"
            assert sorted(res["available_projects"]) == ["blog", "shop"]
    assert dev_tools_helper.dev_server_manage("status")["status"] == "SUCCESS"

    assert dev_tools_helper.code_map_repository("shop")["workspace"].endswith("shop")
    agy.antigravity_open_workspace("blog")  # with a project open, that is the one meant
    assert dev_tools_helper.code_map_repository()["workspace"].endswith("blog")


# Bug 31: optional arguments described as plain text


def test_optional_arguments_keep_their_type() -> None:
    schema = _normalize_parameters_schema(
        {
            "type": "object",
            "$defs": {"Point": {"type": "object", "properties": {"x": {"type": "integer"}}}},
            "properties": {
                "tools": {"anyOf": [{"type": "array", "items": {"type": "string"}}, {"type": "null"}], "description": "Names"},
                "level": {"type": ["integer", "null"]},
                "either": {"anyOf": [{"type": "string"}, {"type": "integer"}, {"type": "null"}]},
                "points": {"type": "array", "items": {"$ref": "#/$defs/Point"}},
                "anything": {},
                "mode": {"type": "string", "enum": ["a", "b"]},
            },
            "required": ["points"],
        }
    )
    assert schema == {
        "type": "object",
        "properties": {
            "tools": {"type": "array", "items": {"type": "string"}, "description": "Names"},
            "level": {"type": "integer"},
            "either": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
            "points": {"type": "array", "items": {"type": "object", "properties": {"x": {"type": "integer"}}}},
            "anything": {"type": "string"},
            "mode": {"type": "string", "enum": ["a", "b"]},
        },
        "required": ["points"],
    }


# Bug 32: a tool name that doesn't exist


@pytest.mark.asyncio
async def test_every_tool_named_in_the_prompt_exists() -> None:
    from backend.mcp_client.custom_servers import agents_research_mcp, intelligence_mcp, system_mcp, workspace_mcp

    real = {"write_file", "edit_file"}  # from the filesystem server
    for module in (agy, agents_research_mcp, intelligence_mcp, system_mcp, workspace_mcp):
        real |= {tool.name for tool in await module.mcp.list_tools()}
    prefixes = ("antigravity", "agent", "research", "web", "fact", "monitor", "doc", "system", "knowledge", "memory", "code")
    not_tools = {"memory_updates", "code_diff"}  # fields of the answer
    named = set(re.findall(rf"\b(?:{'|'.join(prefixes)})_[a-z_]+\b", JARVIS_SYSTEM_PROMPT)) - not_tools
    assert len(named) > 20
    assert named <= real, named - real


# Bugs 33 and 34: choosing tools and models


def _llm(replies: list[str], seen: list[dict[str, Any]]) -> Any:
    async def _create(**kwargs: Any) -> SimpleNamespace:
        seen.append(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=replies.pop(0), tool_calls=None))])

    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_create)))


def _make_router(settings: Settings | None = None, **kwargs: Any) -> HybridBrainRouter:
    store = PersistentMemoryStore()
    return HybridBrainRouter(
        settings or Settings(_env_file=None), fact_store=store, memory=ConversationMemory(store=store), **kwargs
    )


@pytest.mark.parametrize(
    ("said", "wanted"),
    [
        ("Search my notes for the wifi password", True),
        ("Find my lease agreement", True),
        ("Do you remember what I said about Omar?", True),
        ("What time is it?", False),
    ],
)
def test_personal_questions_get_the_file_search(tmp_path: Path, said: str, wanted: bool) -> None:
    servers = {f"system_extra_{i}": "laptop-system" for i in range(50)}
    servers |= {"system_get_stats": "laptop-system", "knowledge_search": "laptop-system", "memory_search": "intelligence-docs-memory"}
    tools = [{"type": "function", "function": {"name": name}} for name in servers]
    router = _make_router(
        Settings(_env_file=None, ANTIGRAVITY_TASKS_PATH=tmp_path / "tasks.json"),
        mcp_manager=SimpleNamespace(tool_to_server=servers),
    )
    names = {t["function"]["name"] for t in router._select_tools_for_turn(tools, said) or []}
    assert ("knowledge_search" in names, "memory_search" in names) == (wanted, wanted)
    assert "system_get_stats" in names and "system_extra_1" not in names


@pytest.mark.asyncio
async def test_a_gemini_key_alone_is_enough() -> None:
    seen: list[dict[str, Any]] = []
    router = _make_router(gemini_client=_llm(["What time is it?", '{"spoken_response": "Noon, Sir."}'], seen))
    assert router.last_model_status["primary_backend"] == "GEMINI"
    res = await router.process_turn("الساعة كام دلوقتي")
    assert res["spoken_response"] == "Noon, Sir."
    assert res["english_user_text"] == "What time is it?"
    assert res["backend_used"] == "GEMINI" and router.last_model_status["is_fallback"] is False
    assert seen[-1]["max_tokens"] >= 4096


def test_provider_order() -> None:
    groq, openrouter, gemini = object(), object(), object()
    both = {"groq_client": groq, "openrouter_client": openrouter, "gemini_client": gemini}
    assert _make_router(**both).select_backend(None, "hi") == "GROQ"
    for name in ("openrouter", "gemini"):
        router = _make_router(Settings(_env_file=None, LLM_PRIMARY_PROVIDER=name), **both)
        assert router.select_backend(None, "hi") == name.upper()
    assert _make_router(openrouter_client=openrouter, gemini_client=gemini).select_backend(None, "hi") == "OPENROUTER"
    with pytest.raises(RuntimeError, match="API_KEY"):
        _make_router().select_backend(None, "hi")


