"""Unit and integration tests for Phase 4.1: Google Antigravity IDE/CLI bridge, Gemini model gate, and narration."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from backend.brain.memory import ConversationMemory, PersistentMemoryStore
from backend.brain.router import HybridBrainRouter
from backend.config import Settings
from backend.main import (
    AntigravityReportRequest,
    AntigravitySessionUpdateRequest,
    JarvisOrchestrator,
)
from backend.mcp_client.custom_servers import antigravity_mcp
from backend.mcp_client.manager import MCPClientPool
from backend.state_machine import AssistantState

_SAMPLE_AGY_MODELS_V1 = """Fetching available models...
gemini-4-argon-low\tGemini 4 Argon (Low)
gemini-4-argon-medium\tGemini 4 Argon (Medium)
gemini-4-argon-high\tGemini 4 Argon (High)
gemini-4-hydrogen-low\tGemini 4 Hydrogen (Low)
gemini-4-hydrogen-high\tGemini 4 Hydrogen (High)
gemini-4-neon-medium\tGemini 4 Neon (Medium)
gemini-4-neon-high\tGemini 4 Neon (High)
claude-opus-5-5-high\tClaude Opus 5.5 (High)
claude-sonnet-5-5-medium\tClaude Sonnet 5.5 (Medium)
gpt-oss-120b-medium\tGPT-OSS 120B (Medium)
"""

_SAMPLE_AGY_MODELS_V2 = (
    _SAMPLE_AGY_MODELS_V1
    + "gemini-5-nova-low\tGemini 5 Nova (Low)\ngemini-5-nova-high\tGemini 5 Nova (High)\n"
)


def test_gemini_model_discovery_filters_non_gemini_and_detects_new_models(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        ANTIGRAVITY_KNOWN_MODELS_PATH=tmp_path / "known_models.json",
    )

    cat1 = antigravity_mcp.discover_gemini_models(settings, raw_models_output=_SAMPLE_AGY_MODELS_V1)
    names1 = cat1["model_names"]
    assert "Gemini 4 Argon" in names1
    assert "Gemini 4 Hydrogen" in names1
    assert "Gemini 4 Neon" in names1
    assert all("claude" not in n.lower() and "gpt" not in n.lower() for n in names1)
    assert cat1["new_models_detected"] == []

    # When Antigravity introduces a new Gemini model, JARVIS detects & surfaces it
    cat2 = antigravity_mcp.discover_gemini_models(settings, raw_models_output=_SAMPLE_AGY_MODELS_V2)
    assert cat2["new_models_detected"] == ["Gemini 5 Nova"]


def test_model_and_effort_gate_enforces_gemini_and_effort(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None,
        ANTIGRAVITY_KNOWN_MODELS_PATH=tmp_path / "known_models.json",
    )
    catalog = antigravity_mcp.discover_gemini_models(settings, raw_models_output=_SAMPLE_AGY_MODELS_V1)

    # Missing both model & effort
    resolved, err = antigravity_mcp.resolve_gemini_model_and_effort("", "", catalog)
    assert resolved is None and err is not None
    assert err["status"] == "NEEDS_SELECTION"
    assert set(err["missing"]) == {"model", "effort"}

    # Missing effort
    resolved, err = antigravity_mcp.resolve_gemini_model_and_effort("Argon", "", catalog)
    assert resolved is None and err is not None
    assert err["missing"] == ["effort"]

    # Non-Gemini rejected
    resolved, err = antigravity_mcp.resolve_gemini_model_and_effort("Claude Opus", "high", catalog)
    assert resolved is None and err is not None
    assert err["status"] == "NEEDS_SELECTION"

    # Spoken family + effort resolves to exact agy model_id
    resolved, err = antigravity_mcp.resolve_gemini_model_and_effort("Argon", "high", catalog)
    assert err is None and resolved is not None
    assert resolved == {
        "model_id": "gemini-4-argon-high",
        "model_family": "Gemini 4 Argon",
        "effort": "high",
    }

    # Embedded effort in spoken model string
    resolved2, err2 = antigravity_mcp.resolve_gemini_model_and_effort("Gemini 4 Neon Medium", "", catalog)
    assert err2 is None and resolved2 is not None
    assert resolved2["model_id"] == "gemini-4-neon-medium"
    assert resolved2["effort"] == "medium"


def test_project_discovery_and_safe_creation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    proj_root = tmp_path / "Projects"
    proj_root.mkdir()
    existing_proj = proj_root / "my-web-app"
    existing_proj.mkdir()
    (existing_proj / ".git").mkdir()

    recent_proj = tmp_path / "recent-ai-app"
    recent_proj.mkdir()
    state_db = tmp_path / "state.vscdb"
    con = sqlite3.connect(state_db)
    con.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value TEXT)")
    con.execute(
        "INSERT INTO ItemTable VALUES (?, ?)",
        (
            "history.recentlyOpenedPathsList",
            json.dumps({"entries": [{"folderUri": recent_proj.as_uri()}]}),
        ),
    )
    con.commit()
    con.close()

    settings = Settings(
        _env_file=None,
        ANTIGRAVITY_PROJECT_ROOTS=[proj_root],
        ANTIGRAVITY_NEW_PROJECT_ROOT=proj_root,
        ANTIGRAVITY_STATE_DB_PATH=state_db,
        ANTIGRAVITY_KNOWN_MODELS_PATH=tmp_path / "known_models.json",
    )
    monkeypatch.setattr(antigravity_mcp, "_get_cfg", lambda: settings)

    discovered = antigravity_mcp.discover_projects(settings)
    names = [p["name"] for p in discovered]
    assert "recent-ai-app" in names
    assert "my-web-app" in names

    # Reject path traversal
    bad = antigravity_mcp.antigravity_create_project("../escape", open_now=False)
    assert bad["status"] == "ERROR"

    # Safe creation inside Projects root
    created = antigravity_mcp.antigravity_create_project(
        "jarvis-demo-app",
        description="Created via test",
        open_now=False,
    )
    assert created["status"] == "SUCCESS"
    assert created["created"] is True
    assert (proj_root / "jarvis-demo-app" / "README.md").is_file()


@pytest.mark.asyncio
async def test_mcp_pool_connects_antigravity_ide_and_enforces_selection_gate() -> None:
    """Live stdio verification: MCPClientPool connects antigravity-ide and enforces NEEDS_SELECTION."""
    settings = Settings()
    pool = MCPClientPool(settings=settings)
    await pool.initialize()
    try:
        assert "antigravity-ide" in pool.active_servers
        tool_names = {t["function"]["name"] for t in pool.openai_tools}
        expected = {
            "antigravity_list_models",
            "antigravity_list_projects",
            "antigravity_create_project",
            "antigravity_open_workspace",
            "antigravity_dispatch_task",
            "antigravity_close_session",
            "antigravity_get_task_summary",
            "antigravity_read_recent_logs",
            "antigravity_run_command",
        }
        assert expected.issubset(tool_names)

        # Listing projects stays focused strictly on project selection (Step 1)
        proj_res = await pool.call_tool("antigravity_list_projects", {})
        assert proj_res["status"] == "SUCCESS"
        assert "available_gemini_models" not in proj_res["result"]
        assert "next_step" in proj_res["result"]

        # Listing models returns live Gemini models only (and omits new_models_detected when none)
        models_res = await pool.call_tool("antigravity_list_models", {})
        assert models_res["status"] == "SUCCESS"
        model_names = models_res["result"]["model_names"]
        assert len(model_names) >= 3
        assert all("claude" not in n.lower() and "gpt" not in n.lower() for n in model_names)

        # Dispatch without prompt returns NEEDS_PROMPT (never fabricates a prompt)
        antigravity_mcp._clear_draft(settings)
        antigravity_mcp._clear_session(settings)
        prompt_gate = await pool.call_tool(
            "antigravity_dispatch_task",
            {"workspace_path": "jarvis-assistant", "prompt": ""},
        )
        assert prompt_gate["status"] == "SUCCESS"
        assert prompt_gate["result"]["status"] == "NEEDS_PROMPT"

        # Dispatch without model/effort returns NEEDS_SELECTION (refuses to launch)
        gate_res = await pool.call_tool(
            "antigravity_dispatch_task",
            {"workspace_path": "jarvis-assistant", "prompt": "Audit README"},
        )
        assert gate_res["status"] == "SUCCESS"
        assert gate_res["result"]["status"] == "NEEDS_SELECTION"
        assert set(gate_res["result"]["missing"]) == {"model", "effort"}
    finally:
        antigravity_mcp._clear_draft(settings)
        antigravity_mcp._clear_session(settings)
        await pool.close()


def test_multi_turn_draft_merges_project_prompt_model_and_effort(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify multi-turn voice sequence (project -> prompt -> model -> effort) never loses state."""
    proj_root = tmp_path / "Projects"
    proj_root.mkdir()
    settings = Settings(
        _env_file=None,
        ANTIGRAVITY_PROJECT_ROOTS=[proj_root],
        ANTIGRAVITY_NEW_PROJECT_ROOT=proj_root,
        ANTIGRAVITY_TASKS_PATH=tmp_path / "tasks.json",
        ANTIGRAVITY_KNOWN_MODELS_PATH=tmp_path / "known_models.json",
    )
    orig_discover = antigravity_mcp.discover_gemini_models
    monkeypatch.setattr(antigravity_mcp, "_get_cfg", lambda: settings)
    monkeypatch.setattr(
        antigravity_mcp,
        "discover_gemini_models",
        lambda _cfg=None: orig_discover(
            settings,
            raw_models_output=_SAMPLE_AGY_MODELS_V1 + "gemini-3.8-flash-low\tGemini 3.8 Flash (Low)\n",
        ),
    )
    monkeypatch.setattr(antigravity_mcp, "_resolve_agy_cli", lambda _cfg: "fake-agy.exe")

    dispatched_calls: list[tuple] = []
    monkeypatch.setattr(
        antigravity_mcp,
        "_run_agy_background_task",
        lambda *args: dispatched_calls.append(args),
    )

    # Turn 1: Create project (terminal-only, no GUI app launched)
    c = antigravity_mcp.antigravity_create_project("iOS Calculator")
    assert c["status"] == "SUCCESS"
    assert c["ide_opened"] is False

    # Turn 2: User supplies prompt only
    r2 = antigravity_mcp.antigravity_dispatch_task(
        prompt="Build an iOS calculator with light and dark mode."
    )
    assert r2["status"] == "NEEDS_SELECTION"
    assert set(r2["missing"]) == {"model", "effort"}

    # Turn 3: User supplies model only
    r3 = antigravity_mcp.antigravity_dispatch_task(model="3.8 Flash")
    assert r3["status"] == "NEEDS_SELECTION"
    assert r3["missing"] == ["effort"]

    # Turn 4: User supplies effort only -> merges project + prompt + model + effort and dispatches!
    r4 = antigravity_mcp.antigravity_dispatch_task(effort="low")
    assert r4["status"] == "DISPATCHED"
    assert r4["workspace"] == "iOS Calculator"
    assert r4["model_id"] == "gemini-3.8-flash-low"
    assert r4["effort"] == "low"
    assert r4["ide_opened"] is False
    assert antigravity_mcp._load_draft(settings) == {}


@pytest.mark.asyncio
async def test_progress_narration_and_queued_antigravity_summary() -> None:
    """Verify live progress cues during dispatch and polite queueing when JARVIS is busy."""
    settings = Settings()

    tc = SimpleNamespace(
        id="call_agy_1",
        function=SimpleNamespace(
            name="antigravity_dispatch_task",
            arguments=json.dumps(
                {
                    "workspace_path": "jarvis-assistant",
                    "prompt": "Add tests",
                    "model": "Gemini 4 Argon",
                    "effort": "high",
                }
            ),
        ),
    )

    class _FakeCompletions:
        def __init__(self, responses: list[Any]) -> None:
            self._responses = list(responses)

        async def create(self, **_kwargs):
            return self._responses.pop(0)

    def _resp(content: str = "", tool_calls: list | None = None):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=tool_calls))])

    fake_groq = SimpleNamespace(
        chat=SimpleNamespace(
            completions=_FakeCompletions(
                [
                    _resp("", tool_calls=[tc]),
                    _resp(
                        json.dumps(
                            {
                                "spoken_response": "I have sent your prompt to Antigravity using Gemini 4 Argon at high effort, Sir.",
                                "hud_canvas": {"mode": "NONE"},
                            }
                        )
                    ),
                    _resp("Sir, Antigravity completed your task cleanly with two updated files."),
                ]
            )
        )
    )

    class _StubMCP:
        openai_tools = [
            {
                "type": "function",
                "function": {"name": "antigravity_dispatch_task", "parameters": {"type": "object"}},
            }
        ]

        async def call_tool(self, _name: str, _args: dict, _ws, _tg) -> dict:
            return {
                "status": "SUCCESS",
                "result": {
                    "status": "DISPATCHED",
                    "task_id": "agy-1234",
                    "workspace": "jarvis-assistant",
                    "model": "Gemini 4 Argon",
                    "effort": "high",
                },
            }

    narrated_cues: list[str] = []
    ws_events: list[tuple[str, dict]] = []
    router = HybridBrainRouter(
        settings=settings,
        mcp_manager=_StubMCP(),
        groq_client=fake_groq,
        openrouter_client=SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions([]))),
    )

    res = await router.process_turn(
        "Use Gemini 4 Argon high effort to add tests in jarvis-assistant",
        ws_broadcast_fn=lambda e, p: ws_events.append((e, p)),
        progress_narrate_fn=lambda cue: narrated_cues.append(cue),
    )
    assert len(narrated_cues) == 1
    assert "Gemini 4 Argon" in narrated_cues[0] and "high" in narrated_cues[0]
    assert any(ev == "ANTIGRAVITY_REPORT" and p.get("status") == "DISPATCHED" for ev, p in ws_events)
    assert "Gemini 4 Argon" in res["spoken_response"]

    # Test orchestrator queueing completion summary while busy (e.g. during THINKING) then draining on IDLE
    spoken_lines: list[str] = []

    class _RecordingTTS:
        def cancel(self) -> None:
            pass

        async def stream_to_hud(self, text: str, _ws, *, play_locally: bool = False) -> dict:
            spoken_lines.append(text)
            return {"provider": "stub", "cancelled": False, "audio_bytes": 4, "word_count": 1}

    fact_store = PersistentMemoryStore()
    orch = JarvisOrchestrator(
        settings=settings,
        memory=ConversationMemory(store=fact_store),
        fact_store=fact_store,
        tts=_RecordingTTS(),  # type: ignore[arg-type]
        router=router,
        mcp_pool=_StubMCP(),
        enable_audio=False,
        enable_gpu_stt=False,
        enable_vram_monitor=False,
    )
    await orch.state_machine.transition_to(AssistantState.THINKING)

    report = AntigravityReportRequest(
        task_id="agy-1234",
        workspace="jarvis-assistant",
        model="Gemini 4 Argon",
        effort="high",
        status="COMPLETED",
        summary="Added unit tests and verified pytest passes.",
        changed_files=["tests/test_antigravity_bridge.py"],
    )
    ack = await orch.handle_antigravity_report(report)
    assert ack["queued"] is True
    assert ack["spoken"] is False

    # Return to IDLE via _speak_response -> automatically drains and speaks the queued Antigravity summary!
    await orch._speak_response("Sure thing, Sir.")
    await asyncio.sleep(0.05)
    assert len(spoken_lines) == 2
    assert "Antigravity completed" in spoken_lines[1]
    fact_store.close()


def test_antigravity_session_persistence_followup_reuse_and_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify session stores project/model/effort/conversation_id, reuses them on follow-up edits, and clears on close."""
    proj_root = tmp_path / "Projects"
    proj_root.mkdir()
    settings = Settings(
        _env_file=None,
        ANTIGRAVITY_PROJECT_ROOTS=[proj_root],
        ANTIGRAVITY_NEW_PROJECT_ROOT=proj_root,
        ANTIGRAVITY_TASKS_PATH=tmp_path / "tasks.json",
        ANTIGRAVITY_KNOWN_MODELS_PATH=tmp_path / "known_models.json",
    )
    orig_discover = antigravity_mcp.discover_gemini_models
    monkeypatch.setattr(antigravity_mcp, "_get_cfg", lambda: settings)
    monkeypatch.setattr(
        antigravity_mcp,
        "discover_gemini_models",
        lambda _cfg=None: orig_discover(
            settings,
            raw_models_output=_SAMPLE_AGY_MODELS_V1 + "gemini-3.8-flash-low\tGemini 3.8 Flash (Low)\n",
        ),
    )
    monkeypatch.setattr(antigravity_mcp, "_resolve_agy_cli", lambda _cfg: "fake-agy.exe")

    posted_sessions: list[dict[str, Any]] = []
    monkeypatch.setattr(
        antigravity_mcp,
        "_post_session_update",
        lambda _cfg, sess: posted_sessions.append(json.loads(json.dumps(sess))),
    )

    recorded_cmds: list[list[str]] = []

    def _fake_subprocess_run(cmd: list[str], **_kwargs):
        recorded_cmds.append(list(cmd))
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "conversation_id": "conv-abc-999",
                    "status": "SUCCESS",
                    "response": "Implemented requested changes cleanly.",
                    "duration_seconds": 2.4,
                }
            ),
            stderr="",
        )

    monkeypatch.setattr(antigravity_mcp.subprocess, "run", _fake_subprocess_run)
    monkeypatch.setattr(antigravity_mcp.httpx, "post", lambda *_a, **_kw: SimpleNamespace(status_code=200))

    # Run background task synchronously inside Thread.start for deterministic testing
    class _SyncThread:
        def __init__(self, target, args=(), **_kw) -> None:
            self._target = target
            self._args = args

        def start(self) -> None:
            self._target(*self._args)

    monkeypatch.setattr(antigravity_mcp.threading, "Thread", _SyncThread)

    # 1. Create project -> session activates and posts to HUD
    created = antigravity_mcp.antigravity_create_project("Calc App")
    assert created["status"] == "SUCCESS"
    assert created["session_active"] is True
    assert posted_sessions[-1]["active"] is True
    assert posted_sessions[-1]["project_name"] == "Calc App"

    # 2. Dispatch first prompt with model + effort -> captures conversation_id & marks task COMPLETED
    r1 = antigravity_mcp.antigravity_dispatch_task(
        prompt="Build calculator UI",
        model="3.8 Flash",
        effort="low",
    )
    assert r1["status"] == "DISPATCHED"
    sess_after_1 = antigravity_mcp._load_session(settings)
    assert sess_after_1["active"] is True
    assert sess_after_1["model"] == "Gemini 3.8 Flash"
    assert sess_after_1["effort"] == "low"
    assert sess_after_1["conversation_id"] == "conv-abc-999"
    assert len(sess_after_1["tasks"]) == 1
    assert sess_after_1["tasks"][0]["status"] == "COMPLETED"

    # 3. Follow-up edit with ONLY a prompt -> automatically reuses project, model, effort, and --conversation!
    r2 = antigravity_mcp.antigravity_dispatch_task(prompt="Add a clear history button")
    assert r2["status"] == "DISPATCHED"
    assert r2["workspace"] == "Calc App"
    assert r2["model"] == "Gemini 3.8 Flash"
    assert r2["effort"] == "low"
    assert r2["reused_session"] is True
    assert "--conversation" in recorded_cmds[-1]
    assert "conv-abc-999" in recorded_cmds[-1]

    sess_after_2 = antigravity_mcp._load_session(settings)
    assert len(sess_after_2["tasks"]) == 2
    assert all(t["status"] == "COMPLETED" for t in sess_after_2["tasks"])

    # 4. Close session -> clears temp files and broadcasts active=False so HUD hides partition
    closed = antigravity_mcp.antigravity_close_session()
    assert closed["status"] == "SUCCESS"
    assert closed["closed"] is True
    assert antigravity_mcp._load_session(settings)["active"] is False
    assert posted_sessions[-1]["active"] is False


@pytest.mark.asyncio
async def test_silent_session_updates_vs_good_news_aloud_and_hud_close(tmp_path: Path) -> None:
    """Checklist updates stay silent; good news speaks aloud; errors stay silent; HUD close clears session."""
    settings = Settings(
        _env_file=None,
        ANTIGRAVITY_TASKS_PATH=tmp_path / "tasks.json",
    )
    spoken_lines: list[str] = []
    ws_events: list[tuple[str, dict[str, Any]]] = []

    class _RecordingTTS:
        def cancel(self) -> None:
            pass

        async def stream_to_hud(self, text: str, _ws, *, play_locally: bool = False) -> dict:
            spoken_lines.append(text)
            return {"provider": "stub", "cancelled": False, "audio_bytes": 4, "word_count": 1}

    fact_store = PersistentMemoryStore(db_path=tmp_path / "mem.db")
    orch = JarvisOrchestrator(
        settings=settings,
        memory=ConversationMemory(store=fact_store),
        fact_store=fact_store,
        tts=_RecordingTTS(),  # type: ignore[arg-type]
        enable_audio=False,
        enable_gpu_stt=False,
        enable_vram_monitor=False,
    )
    orch.state_machine.subscribe(lambda env: ws_events.append((env.event.value, env.payload)))

    # 1. Silent session checklist update -> broadcasts ANTIGRAVITY_SESSION with zero speech
    ack_sess = await orch.handle_antigravity_session_update(
        AntigravitySessionUpdateRequest(
            active=True,
            project_name="Calc App",
            workspace_path=str(tmp_path / "Calc App"),
            model="Gemini 3.8 Flash",
            effort="low",
            tasks=[{"task_id": "agy-1", "title": "Build UI", "status": "RUNNING"}],
        )
    )
    assert ack_sess["status"] == "UPDATED"
    assert ack_sess["active"] is True
    assert any(ev == "ANTIGRAVITY_SESSION" and p.get("active") is True for ev, p in ws_events)
    assert spoken_lines == []

    # 2. Non-good-news (ERROR) report -> updates HUD silently without speaking aloud
    err_ack = await orch.handle_antigravity_report(
        AntigravityReportRequest(
            task_id="agy-1",
            workspace="Calc App",
            status="ERROR",
            summary="Build failed on missing dependency.",
        )
    )
    assert err_ack["good_news"] is False
    assert err_ack["spoken"] is False
    assert err_ack["queued"] is False
    await asyncio.sleep(0.03)
    assert spoken_lines == []

    # 3. Good-news (COMPLETED) report -> speaks aloud!
    ok_ack = await orch.handle_antigravity_report(
        AntigravityReportRequest(
            task_id="agy-1",
            workspace="Calc App",
            status="COMPLETED",
            summary="All components compiled and tests pass.",
        )
    )
    assert ok_ack["good_news"] is True
    assert ok_ack["spoken"] is True
    await asyncio.sleep(0.05)
    assert len(spoken_lines) == 1
    assert "compiled" in spoken_lines[0]

    # 4. HUD CLOSE_ANTIGRAVITY_SESSION action -> deletes temp session file & emits active=False
    (tmp_path / "antigravity_session.json").write_text('{"active": true}', encoding="utf-8")
    await orch.handle_hud_message(json.dumps({"action": "CLOSE_ANTIGRAVITY_SESSION"}))
    assert not (tmp_path / "antigravity_session.json").exists()
    assert ws_events[-1][0] == "ANTIGRAVITY_SESSION"
    assert ws_events[-1][1]["active"] is False
    fact_store.close()
